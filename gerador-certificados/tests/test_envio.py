"""
Testes do envio pelo Gmail (Fase 6) — SEM rede: o serviço do Gmail é falso.

Cobre: MIME com anexo e acentos, retomada pelo send_log.csv, novas
tentativas em 429/5xx, erro permanente, cancelamento, limite diário,
token guardado em arquivo e escopo único.
"""

from __future__ import annotations

import email
import json
import shutil
import threading
import unittest
from datetime import datetime
from email import policy

from tests import _ambiente  # noqa: F401  (antes de src)

import httplib2
from googleapiclient.errors import HttpError

from src import envio
from src.dados import Participante
from src.envio import ItemEnvio
from src.gerador import CertificadoGerado

PDF_FALSO = b"%PDF-1.4\n% certificado ficticio \xe2\x9c\x93\n%%EOF\n"


def _http_erro(status: int) -> HttpError:
    return HttpError(httplib2.Response({"status": status}), b'{"error": {"message": "falso"}}')


class ServicoFalso:
    """Imita `servico.users().messages().send(userId, body).execute()`."""

    def __init__(self, falhas: dict[int, list[int]] | None = None) -> None:
        self.enviadas: list[dict] = []
        self.chamadas = 0
        self._falhas = falhas or {}  # índice da chamada -> status HTTP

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

    def test_429_e_5xx_tentam_de_novo_com_espera_crescente(self) -> None:
        servico = ServicoFalso(falhas={1: 429, 2: 503})
        resumo = self.lote(servico)
        self.assertEqual(resumo.enviados, 3)
        self.assertEqual(servico.chamadas, 5)
        recuos = [s for s in self.esperas if s != 0.5]
        self.assertEqual(len(recuos), 2)
        self.assertTrue(2 <= recuos[0] < 3 and 4 <= recuos[1] < 5, recuos)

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

    def test_limite_diario(self) -> None:
        dia = datetime(2030, 3, 5, 9, 0)
        servico = ServicoFalso()
        resumo = self.lote(servico, limite_diario=2, agora=lambda: dia)
        self.assertTrue(resumo.limite_atingido)
        self.assertEqual((resumo.enviados, resumo.restantes), (2, 1))
        self.assertEqual(envio.envios_hoje(dia.date()), 2)
        # No dia seguinte, continua de onde parou.
        amanha = datetime(2030, 3, 6, 9, 0)
        servico = ServicoFalso()
        resumo = self.lote(servico, limite_diario=2, agora=lambda: amanha)
        self.assertEqual(servico.destinatarios(), ["beto@exemplo.com"])
        self.assertFalse(resumo.limite_atingido)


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
