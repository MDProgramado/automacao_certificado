"""
Testes do envio pelo Gmail (Fase 6) — SEM rede: o serviço do Gmail é falso.

Cobre: MIME com anexo e acentos, retomada pelo send_log.csv, novas
tentativas só quando o Gmail certamente recusou, envios "incertos" (5xx,
tempo esgotado) que não se repetem sozinhos, erro permanente,
cancelamento, limite em 24 horas corridas e o limite do próprio Gmail,
token guardado em arquivo e escopo único.
"""

from __future__ import annotations

import email
import json
import shutil
import threading
import unittest
from datetime import datetime, timedelta
from email import policy

from tests import _ambiente  # noqa: F401  (antes de src)

import httplib2
from googleapiclient.errors import HttpError

from src import envio
from src.dados import Participante
from src.envio import ItemEnvio
from src.gerador import CertificadoGerado

PDF_FALSO = b"%PDF-1.4\n% certificado ficticio \xe2\x9c\x93\n%%EOF\n"


def _http_erro(status: int, motivo: str = "", mensagem: str = "falso", cabecalhos: dict | None = None) -> HttpError:
    erro = {"code": status, "message": mensagem}
    if motivo:
        erro["errors"] = [{"reason": motivo, "message": mensagem}]
    resposta = httplib2.Response({"status": status, **(cabecalhos or {})})
    return HttpError(resposta, json.dumps({"error": erro}).encode("utf-8"))


class ServicoFalso:
    """Imita `servico.users().messages().send(userId, body).execute()`."""

    def __init__(self, falhas: dict[int, int | Exception] | None = None) -> None:
        self.enviadas: list[dict] = []
        self.chamadas = 0
        self._falhas = falhas or {}  # índice da chamada -> status HTTP ou exceção

    def users(self) -> "ServicoFalso":
        return self

    def messages(self) -> "ServicoFalso":
        return self

    def send(self, userId: str, body: dict) -> "ServicoFalso":  # noqa: N803 - nome da API
        assert userId == "me"
        self._corpo = body
        return self

    def execute(self) -> dict:
        self.chamadas += 1
        status = self._falhas.get(self.chamadas)
        if isinstance(status, BaseException):
            raise status
        if status:
            raise _http_erro(status)
        self.enviadas.append(self._corpo)
        return {"id": f"msg{self.chamadas}", "labelIds": ["SENT"]}

    def destinatarios(self) -> list[str]:
        return [_decodificar(corpo)["To"] for corpo in self.enviadas]


def _decodificar(corpo: dict) -> email.message.EmailMessage:
    bruto = envio.base64.urlsafe_b64decode(corpo["raw"].encode("ascii"))
    return email.message_from_bytes(bruto, policy=policy.default)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.pasta = _ambiente.PASTA_DADOS / "saida" / f"execucao_{self._testMethodName}"
        shutil.rmtree(self.pasta, ignore_errors=True)
        self.pasta.mkdir(parents=True)
        nomes = [("João Ávila", "joao@exemplo.com"), ("Ana Souza", "ana@exemplo.com"),
                 ("Beto Lima", "beto@exemplo.com"), ("Carla Nunes", "")]
        self.itens = []
        for nome, endereco in nomes:
            arquivo = self.pasta / f"certificado_{nome.split()[0].lower()}.pdf"
            arquivo.write_bytes(PDF_FALSO)
            self.itens.append(ItemEnvio(nome, endereco, "Química & Arte", arquivo))
        self.esperas: list[float] = []

    def esperar(self, segundos: float) -> bool:
        self.esperas.append(segundos)
        return False

    def lote(self, servico, **extra) -> envio.ResumoEnvio:
        extra.setdefault("agora", lambda: datetime(2030, 1, 1 + len(self._testMethodName) % 27, 10, 0))
        return envio.enviar_lote(
            servico, self.itens, self.pasta, "Certificado — {palestra}", "Olá, {nome}!",
            pausa=0.5, esperar=self.esperar, **extra,
        )


class TestMensagem(Base):
    def test_mime_com_anexo_e_acentos(self) -> None:
        mensagem = envio.montar_mensagem(
            self.itens[0], "Seu certificado — {palestra}", "Olá, {nome}!\nAté logo. {outro}"
        )
        lido = _decodificar(envio.corpo_da_api(mensagem))
        self.assertEqual(lido["To"], "joao@exemplo.com")
        self.assertIsNone(lido["From"], "o Gmail define o remetente pela conta autorizada")
        self.assertEqual(lido["Subject"], "Seu certificado — Química & Arte")
        texto = lido.get_body(preferencelist=("plain",))
        self.assertEqual(texto.get_content_charset(), "utf-8")
        self.assertEqual(texto.get_content(), "Olá, João Ávila!\nAté logo. {outro}\n")
        anexos = list(lido.iter_attachments())
        self.assertEqual(len(anexos), 1)
        self.assertEqual(anexos[0].get_content_type(), "application/pdf")
        self.assertEqual(anexos[0].get_filename(), "certificado_joão.pdf")
        self.assertEqual(anexos[0].get_content(), PDF_FALSO)

    def test_escopo_unico(self) -> None:
        self.assertEqual(envio.ESCOPOS, ["https://www.googleapis.com/auth/gmail.send"])

    def test_itens_da_geracao_e_lista(self) -> None:
        certificados = [
            CertificadoGerado(Participante("Ana Souza", "ANA@exemplo.com", {"_palestra": "IA"}), self.itens[1].arquivo),
        ]
        itens = envio.itens_de_resultado(certificados, palestra_evento="Química & Arte")
        self.assertEqual((itens[0].email, itens[0].palestra), ("ana@exemplo.com", "Química & Arte"))
        envio.salvar_lista(self.pasta, self.itens)
        relidos = envio.carregar_lista(self.pasta)
        self.assertEqual([(i.nome, i.email, i.arquivo) for i in relidos],
                         [(i.nome, i.email, i.arquivo) for i in self.itens])


class TestLote(Base):
    def test_envia_um_por_pessoa_e_anota_o_log(self) -> None:
        servico = ServicoFalso()
        resumo = self.lote(servico)
        self.assertEqual(resumo.enviados, 3)
        self.assertEqual(resumo.sem_email, 1)
        self.assertEqual(servico.destinatarios(), ["joao@exemplo.com", "ana@exemplo.com", "beto@exemplo.com"])
        self.assertEqual(self.esperas, [0.5, 0.5], "pausa entre envios, não antes do primeiro")
        log = envio.ler_log(self.pasta)
        self.assertEqual(list(log[0]), list(envio.COLUNAS_LOG))
        self.assertEqual([(l["email"], l["status"], l["id_mensagem"]) for l in log],
                         [("joao@exemplo.com", "enviado", "msg1"), ("ana@exemplo.com", "enviado", "msg2"),
                          ("beto@exemplo.com", "enviado", "msg3")])
        self.assertEqual(log[0]["arquivo"], "certificado_joão.pdf")

    def test_retomar_pelo_log_pula_quem_ja_recebeu(self) -> None:
        cancelar = threading.Event()

        def progresso(feitos, total, item, status):
            if feitos == 2:
                cancelar.set()

        primeiro = ServicoFalso()
        resumo = self.lote(primeiro, cancelar=cancelar, progresso=progresso)
        self.assertTrue(resumo.cancelado)
        self.assertEqual((resumo.enviados, resumo.restantes), (2, 1))

        segundo = ServicoFalso()
        resumo = self.lote(segundo)
        self.assertEqual(segundo.destinatarios(), ["beto@exemplo.com"])
        self.assertEqual((resumo.enviados, resumo.pulados), (1, 2))

        terceiro = ServicoFalso()
        resumo = self.lote(terceiro)
        self.assertEqual((terceiro.chamadas, resumo.pulados), (0, 3))

    def test_recusas_certas_tentam_de_novo_com_espera_crescente(self) -> None:
        # 429 e 403 de ritmo: o Gmail recusou, repetir não duplica.
        servico = ServicoFalso(falhas={1: 429, 2: _http_erro(403, "userRateLimitExceeded")})
        resumo = self.lote(servico)
        self.assertEqual(resumo.enviados, 3)
        self.assertEqual(servico.chamadas, 5)
        recuos = [s for s in self.esperas if s != 0.5]
        self.assertEqual(len(recuos), 2)
        self.assertTrue(2 <= recuos[0] < 3 and 4 <= recuos[1] < 5, recuos)

    def test_5xx_e_tempo_esgotado_ficam_incertos_e_nao_repetem(self) -> None:
        servico = ServicoFalso(falhas={1: 503, 3: TimeoutError("timed out")})
        resumo = self.lote(servico)
        self.assertEqual(servico.chamadas, 3, "nenhuma nova tentativa automática")
        self.assertEqual(resumo.enviados, 1)
        self.assertEqual([item.email for item, _ in resumo.incertos], ["joao@exemplo.com", "beto@exemplo.com"])
        status = {linha["email"]: linha["status"] for linha in envio.ler_log(self.pasta)}
        self.assertTrue(status["joao@exemplo.com"].startswith("incerto: Sem confirmação"))
        self.assertEqual(envio.envios_24h(datetime(2030, 1, 1 + len(self._testMethodName) % 27, 10, 0)), 3,
                         "incerto conta no limite: pode ter saído")

        # Retomada comum: os incertos ficam de fora.
        de_novo = ServicoFalso()
        resumo = self.lote(de_novo)
        self.assertEqual(de_novo.chamadas, 0)
        self.assertEqual(resumo.incertos_de_fora, 2)
        self.assertEqual([i.email for i in envio.incertos(self.itens, self.pasta)],
                         ["joao@exemplo.com", "beto@exemplo.com"])

        # O operador conferiu e pediu para reenviar.
        confirmado = ServicoFalso()
        resumo = self.lote(confirmado, reenviar_incertos=True)
        self.assertEqual(confirmado.destinatarios(), ["joao@exemplo.com", "beto@exemplo.com"])
        self.assertEqual(envio.incertos(self.itens, self.pasta), [])
        self.assertEqual(envio.pendentes(self.itens, self.pasta), [])

    def test_limite_do_proprio_gmail_para_o_lote_sem_erro(self) -> None:
        recusa = _http_erro(429, "rateLimitExceeded",
                            "User-rate limit exceeded.  Retry after 2030-01-02T15:00:00.000Z")
        servico = ServicoFalso(falhas={2: recusa})
        resumo = self.lote(servico)
        self.assertEqual(servico.chamadas, 2, "não fica insistindo até o dia seguinte")
        self.assertTrue(resumo.limite_atingido and resumo.limite_gmail)
        self.assertEqual((resumo.enviados, resumo.restantes, resumo.erros), (1, 2, []))
        self.assertIsNotNone(resumo.libera_em)
        self.assertEqual(len(envio.ler_log(self.pasta)), 1, "quem foi recusado não ganha linha de erro")
        self.assertEqual([i.email for i in envio.pendentes(self.itens, self.pasta)],
                         ["ana@exemplo.com", "beto@exemplo.com"])

    def test_erro_permanente_anota_e_segue(self) -> None:
        servico = ServicoFalso(falhas={1: 400})
        resumo = self.lote(servico)
        self.assertEqual(resumo.enviados, 2)
        self.assertEqual(len(resumo.erros), 1)
        self.assertIn("HTTP 400", resumo.erros[0][1])
        log = envio.ler_log(self.pasta)
        self.assertTrue(log[0]["status"].startswith("erro: HTTP 400"))
        # Rodar de novo tenta só quem falhou.
        de_novo = ServicoFalso()
        self.lote(de_novo)
        self.assertEqual(de_novo.destinatarios(), ["joao@exemplo.com"])

    def test_cancelar_durante_a_espera(self) -> None:
        servico = ServicoFalso(falhas={1: 429})
        resumo = envio.enviar_lote(
            servico, self.itens, self.pasta, "a", "b", esperar=lambda s: True,
            agora=lambda: datetime(2030, 2, 1, 10, 0),
        )
        self.assertTrue(resumo.cancelado)
        self.assertEqual(resumo.enviados, 0)
        self.assertEqual(envio.ler_log(self.pasta), [], "cancelado não vira erro no log")

    def test_limite_em_24_horas_corridas(self) -> None:
        noite = datetime(2030, 3, 5, 23, 0)
        servico = ServicoFalso()
        resumo = self.lote(servico, limite_diario=2, agora=lambda: noite)
        self.assertTrue(resumo.limite_atingido)
        self.assertFalse(resumo.limite_gmail)
        self.assertEqual((resumo.enviados, resumo.restantes), (2, 1))
        self.assertEqual(envio.envios_24h(noite), 2)
        self.assertEqual(resumo.libera_em, noite + timedelta(hours=24))
        # Virou o dia, mas o Gmail conta 24 h corridas: ainda não cabe.
        madrugada = datetime(2030, 3, 6, 0, 30)
        servico = ServicoFalso()
        resumo = self.lote(servico, limite_diario=2, agora=lambda: madrugada)
        self.assertEqual(servico.chamadas, 0)
        self.assertTrue(resumo.limite_atingido)
        self.assertEqual(envio.libera_em(2, madrugada), noite + timedelta(hours=24))
        # 24 h depois, continua de onde parou.
        depois = noite + timedelta(hours=24, seconds=1)
        servico = ServicoFalso()
        resumo = self.lote(servico, limite_diario=2, agora=lambda: depois)
        self.assertEqual(servico.destinatarios(), ["beto@exemplo.com"])
        self.assertFalse(resumo.limite_atingido)
        self.assertIsNone(envio.libera_em(2, depois))


class TestRobustez(Base):
    def test_log_vazio_ganha_cabecalho(self) -> None:
        # O programa caiu logo depois de criar o arquivo: sem cabeçalho, a
        # primeira linha viraria cabeçalho e todos receberiam de novo.
        (self.pasta / envio.ARQUIVO_LOG).write_bytes(b"")
        self.lote(ServicoFalso())
        self.assertEqual(len(envio.ja_enviados(self.pasta)), 3)
        de_novo = ServicoFalso()
        self.lote(de_novo)
        self.assertEqual(de_novo.chamadas, 0)

    def test_linha_cortada_nao_gruda_na_proxima(self) -> None:
        caminho = self.pasta / envio.ARQUIVO_LOG
        caminho.write_bytes(
            "﻿email,arquivo,status,id_mensagem,horario\r\n"
            "joao@exemplo.com,certificado_joão.pdf,enviado,msg0,2030-01-01T10:00:00\r\n"
            "ana@exemplo.com,certificado_ana.pdf,envi".encode("utf-8")
        )
        servico = ServicoFalso()
        self.lote(servico)
        self.assertEqual(servico.destinatarios(), ["ana@exemplo.com", "beto@exemplo.com"])
        self.assertEqual(
            envio.ja_enviados(self.pasta),
            {("joao@exemplo.com", "certificado_joão.pdf"), ("ana@exemplo.com", "certificado_ana.pdf"),
             ("beto@exemplo.com", "certificado_beto.pdf")},
        )

    def test_log_salvo_pelo_excel(self) -> None:
        # Excel em português: separador ";" e codificação ANSI (cp1252).
        (self.pasta / envio.ARQUIVO_LOG).write_bytes(
            "email;arquivo;status;id_mensagem;horario\r\n"
            "joao@exemplo.com;certificado_joão.pdf;enviado;msg0;01/01/2030 10:00\r\n".encode("cp1252")
        )
        servico = ServicoFalso()
        resumo = self.lote(servico)
        self.assertEqual(servico.destinatarios(), ["ana@exemplo.com", "beto@exemplo.com"])
        self.assertEqual(resumo.pulados, 1)
        self.assertEqual(len(envio.ja_enviados(self.pasta)), 3, "as linhas novas seguem o ';'")
        envio.salvar_lista(self.pasta, self.itens)
        lista = self.pasta / envio.ARQUIVO_LISTA
        lista.write_bytes(lista.read_text(encoding="utf-8-sig").replace(",", ";").encode("cp1252"))
        self.assertEqual([i.nome for i in envio.carregar_lista(self.pasta)], [i.nome for i in self.itens])

    def test_log_preso_no_excel(self) -> None:
        original, espera = envio._anotar_log, envio.ESPERA_LOG
        falhas = {"restantes": 2}

        def preso(*args, **kwargs):
            if falhas["restantes"] > 0:
                falhas["restantes"] -= 1
                raise PermissionError(13, "arquivo em uso")
            return original(*args, **kwargs)

        envio._anotar_log, envio.ESPERA_LOG = preso, 0.0
        try:
            # Preso por pouco tempo: espera e anota (ninguém fica sem registro).
            servico = ServicoFalso()
            self.lote(servico)
            self.assertEqual(len(servico.enviadas), 3)
            self.assertEqual(len(envio.ja_enviados(self.pasta)), 3)

            # Preso de vez: para no primeiro e-mail e diz quem ficou sem registro.
            (self.pasta / envio.ARQUIVO_LOG).unlink()
            falhas["restantes"] = 10**6
            servico = ServicoFalso()
            with self.assertRaises(envio.ErroEnvio) as contexto:
                self.lote(servico)
            self.assertEqual(len(servico.enviadas), 1)
            self.assertIn("joao@exemplo.com", str(contexto.exception))
            self.assertIn("joao@exemplo.com", envio.descrever_erro(contexto.exception))
        finally:
            envio._anotar_log, envio.ESPERA_LOG = original, espera

    def test_palestra_com_quebra_de_linha_no_assunto(self) -> None:
        item = ItemEnvio("Ana", "ana@exemplo.com", "Química\nArte", self.itens[1].arquivo)
        lido = _decodificar(envio.corpo_da_api(envio.montar_mensagem(item, "Certificado — {palestra}", "x")))
        self.assertEqual(lido["Subject"], "Certificado — Química Arte")

    def test_arquivos_locais_corrompidos_nao_quebram(self) -> None:
        (envio.pasta_envio() / envio.ARQUIVO_PREFERENCIAS).write_text(
            json.dumps({"pausa": "abc", "assunto": 3, "corpo": "Oi {nome}"}), encoding="utf-8"
        )
        preferencias = envio.carregar_preferencias()
        self.assertEqual(preferencias["pausa"], envio.PAUSA_PADRAO)
        self.assertEqual(preferencias["assunto"], envio.ASSUNTO_PADRAO)
        self.assertEqual(preferencias["corpo"], "Oi {nome}")
        (envio.pasta_envio() / envio.ARQUIVO_PREFERENCIAS).unlink()

        caminho = envio.pasta_envio() / envio.ARQUIVO_CONTAGEM
        anterior = caminho.read_bytes() if caminho.exists() else None
        try:
            # Formato antigo (por dia) ou lixo: não quebra.
            caminho.write_text(json.dumps({"2031-05-06": 7}), encoding="utf-8")
            self.assertEqual(envio.envios_24h(datetime(2031, 5, 6, 12)), 0)
            caminho.write_text(json.dumps(["x", 5, {"a": 1}, "2031-05-06T10:00:00", "2031-05-04T10:00:00",
                                           "2031-05-06T09:00:00+00:00", "2099-01-01T00:00:00"]),
                               encoding="utf-8")
            self.assertEqual(envio.envios_24h(datetime(2031, 5, 6, 12)), 2)
        finally:
            if anterior is None:
                caminho.unlink(missing_ok=True)
            else:
                caminho.write_bytes(anterior)

    def test_teste_para_mim_cancelavel_na_espera(self) -> None:
        cancelar = threading.Event()
        cancelar.set()
        with self.assertRaises(InterruptedError):
            envio.enviar_teste(
                ServicoFalso(falhas={1: 429}), self.itens[0], "eu@exemplo.com", "a", "b", cancelar=cancelar
            )


class TestClassificacao(unittest.TestCase):
    """Repetir só o que o Gmail certamente recusou; o resto não duplica."""

    def test_classificar(self) -> None:
        agora = datetime(2030, 1, 1, 12, 0)
        casos = [
            (_http_erro(429), envio.REPETIR),
            (_http_erro(403, "rateLimitExceeded"), envio.REPETIR),
            (_http_erro(403, "userRateLimitExceeded"), envio.REPETIR),
            (_http_erro(403, "dailyLimitExceeded"), envio.LIMITE),
            (_http_erro(400, "invalidArgument", "Daily user sending limit exceeded"), envio.LIMITE),
            (_http_erro(429, cabecalhos={"retry-after": "3600"}), envio.LIMITE),
            (_http_erro(429, cabecalhos={"retry-after": "5"}), envio.REPETIR),
            (_http_erro(403, "insufficientPermissions"), envio.FALHA),
            (_http_erro(400), envio.FALHA),
            (_http_erro(500), envio.INCERTO),
            (_http_erro(503, "backendError"), envio.INCERTO),
            (TimeoutError("timed out"), envio.INCERTO),
            (ConnectionResetError(), envio.INCERTO),
            (ConnectionRefusedError(), envio.REPETIR),
            (httplib2.ServerNotFoundError("sem DNS"), envio.REPETIR),
            (ValueError("anexo"), envio.FALHA),
        ]
        for erro, esperado in casos:
            with self.subTest(erro=repr(erro)):
                self.assertEqual(envio.classificar_erro(erro, agora), esperado)

    def test_retry_after_na_mensagem(self) -> None:
        erro = _http_erro(429, "rateLimitExceeded", "Retry after 2030-01-01T15:00:00.000Z")
        liberado = envio._liberado_em(erro)
        esperado = datetime.fromisoformat("2030-01-01T15:00:00+00:00").astimezone().replace(tzinfo=None)
        self.assertEqual(liberado, esperado)


class TestFechamentoDaJanela(unittest.TestCase):
    """Sair durante um trabalho: a fila continua sendo lida até o fim dele."""

    def test_fila_continua_com_fechamento_pendente(self) -> None:
        import queue
        from types import SimpleNamespace

        from src.gui import Aplicacao

        reagendado: list[bool] = []
        janela = SimpleNamespace(
            fila_eventos=queue.Queue(),
            _destruida=False,
            _fechar_ao_terminar=True,
            _tratar_evento=lambda evento: None,
            _log=lambda *a, **k: None,
            _iniciar_loop_eventos=lambda: reagendado.append(True),
        )
        Aplicacao._processar_eventos(janela)
        self.assertEqual(reagendado, [True], "o evento que fecha a janela nunca seria lido")
        janela._destruida = True
        Aplicacao._processar_eventos(janela)
        self.assertEqual(reagendado, [True])

    def test_geracao_cancelada_entrega_o_lote_parcial(self) -> None:
        from pathlib import Path
        from types import SimpleNamespace

        from src.gerador import ResultadoGeracao
        from src.gui import Aplicacao

        entregues: list[ResultadoGeracao] = []
        janela = SimpleNamespace(
            _gerando=True,
            _ultima_pasta_execucao=None,
            _atualizar_estado_da_interface=lambda: None,
            _var_status=SimpleNamespace(set=lambda valor: None),
            _log=lambda *a, **k: None,
            _preparar_envio=entregues.append,
            _encerrar_se_pendente=lambda: None,
        )
        parcial = ResultadoGeracao(pasta=str(_ambiente.PASTA_DADOS / "saida" / "parcial"))
        Aplicacao._ao_cancelar_geracao(janela, 2, parcial)
        self.assertEqual(entregues, [parcial], "sem isso a pasta cancelada fica sem lista_envio.csv")
        self.assertEqual(janela._ultima_pasta_execucao, Path(parcial.pasta))
        Aplicacao._ao_cancelar_geracao(janela, 0, None)
        self.assertEqual(len(entregues), 1)


class TestCredenciais(unittest.TestCase):
    def setUp(self) -> None:
        self.pasta = _ambiente.PASTA_DADOS / "cofre_teste"
        shutil.rmtree(self.pasta, ignore_errors=True)
        self.pasta.mkdir(parents=True)
        self.cofre = envio.CofreToken(usar_keyring=False, pasta=self.pasta)

    def test_cofre_em_arquivo(self) -> None:
        self.assertIsNone(self.cofre.carregar())
        self.assertEqual(self.cofre.salvar('{"token": "x"}'), str(self.pasta / envio.ARQUIVO_TOKEN))
        self.assertEqual(self.cofre.carregar(), '{"token": "x"}')
        self.cofre.apagar()
        self.assertIsNone(self.cofre.carregar())

    def test_token_valido_nao_abre_navegador(self) -> None:
        self.cofre.salvar(json.dumps({
            "token": "acesso-falso", "refresh_token": "renovacao-falsa",
            "client_id": "cliente.apps.googleusercontent.com", "client_secret": "segredo-falso",
            "scopes": envio.ESCOPOS, "expiry": "2099-01-01T00:00:00Z",
        }))
        credenciais = envio.obter_credenciais(self.cofre, autorizar=False)
        self.assertEqual(list(credenciais.scopes), envio.ESCOPOS)

    def test_sem_token_e_sem_autorizar(self) -> None:
        with self.assertRaises(envio.ErroEnvio):
            envio.obter_credenciais(self.cofre, autorizar=False)

    def test_importar_credenciais(self) -> None:
        web = self.pasta / "web.json"
        web.write_text(json.dumps({"web": {"client_id": "x"}}), encoding="utf-8")
        with self.assertRaises(envio.ErroEnvio):
            envio.importar_credenciais(web)
        desktop = self.pasta / "desktop.json"
        desktop.write_text(json.dumps({"installed": {"client_id": "x"}}), encoding="utf-8")
        destino = envio.importar_credenciais(desktop)
        self.assertEqual(destino, envio.caminho_credenciais())
        self.assertTrue(str(destino).startswith(str(_ambiente.PASTA_DADOS)))
        destino.unlink()


if __name__ == "__main__":
    unittest.main()
