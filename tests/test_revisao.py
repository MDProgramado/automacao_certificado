"""
Testes da conferência antes de gerar (Fase 4), com dados fictícios.

- `dados`: e-mail válido, padronização opcional, linhas sem e-mail mantidas
  sob pedido e deduplicação que não descarta pessoas diferentes.
- `revisao`: status, edição, inclusão e recálculo da padronização.
- `gui_revisao.renderizar_exemplo`: recorte da frase com o nome (sem janela).
- `templates.otimizar_modelo`: reduz, guarda o original e não repete.
"""

from __future__ import annotations

import shutil
import unittest

from tests import _ambiente  # noqa: F401  (antes de src)

import pymupdf

from src import armazenamento, dados, gerador, revisao, templates
from src.dados import Participante
from src.gui_revisao import area_da_frase, renderizar_exemplo
from tests.test_marcadores import _criar_modelo

CABECALHO = "Nome completo,E-mail,Palestra"
LINHAS = [
    "ANA SOUZA,ana@exemplo.com,IA",
    "Bruno Costa,bruno@exemplo.com,IA",
    "Bruno Costa Sobrinho,bruno@exemplo.com,IA",  # outra pessoa, mesmo e-mail
    "Ana Souza,ANA@exemplo.com,IA",                # a mesma pessoa repetida
    "Carla Nunes,,IA",                             # sem e-mail
    "Davi Lima,davi@exemplo,IA",                   # e-mail inválido
]


def _participantes(padronizar: bool = True) -> list[Participante]:
    caminho = _ambiente.escrever_csv("revisao.csv", CABECALHO, LINHAS)
    tratado = dados.tratar_dados(
        dados.carregar_csv(caminho), padronizar_nomes=padronizar, manter_sem_email=True
    )
    return [Participante.from_row(linha) for _, linha in tratado.iterrows()]


class TestDados(unittest.TestCase):
    def test_email_valido(self) -> None:
        for email in ("ana@exemplo.com", "a.b+c@sub.exemplo.com.br"):
            self.assertTrue(dados.email_valido(email), email)
        for email in ("", "ana", "ana@", "ana@exemplo", "ana @exemplo.com", "a@b.c", "a@@b.com"):
            self.assertFalse(dados.email_valido(email), email)

    def test_sem_email_so_e_mantido_sob_pedido(self) -> None:
        caminho = _ambiente.escrever_csv("revisao.csv", CABECALHO, LINHAS)
        bruto = dados.carregar_csv(caminho)
        padrao = dados.tratar_dados(bruto)
        mantido = dados.tratar_dados(bruto, manter_sem_email=True)
        self.assertNotIn("Carla Nunes", list(padrao["Nome completo"]))
        self.assertIn("Carla Nunes", list(mantido["Nome completo"]))

    def test_duplicata_so_da_mesma_pessoa(self) -> None:
        caminho = _ambiente.escrever_csv("revisao.csv", CABECALHO, LINHAS)
        tratado = dados.tratar_dados(dados.carregar_csv(caminho), manter_sem_email=True)
        nomes = list(tratado["Nome completo"])
        self.assertEqual(nomes.count("Ana Souza"), 1)
        self.assertIn("Bruno Costa", nomes)
        self.assertIn("Bruno Costa Sobrinho", nomes)
        self.assertEqual(tratado.attrs["duplicatas_removidas"], 1)

    def test_padronizacao_opcional_guarda_o_original(self) -> None:
        sem = _participantes(padronizar=False)
        com = _participantes(padronizar=True)
        self.assertEqual(sem[0].nome, "ANA SOUZA")
        self.assertEqual(com[0].nome, "Ana Souza")
        self.assertEqual(com[0].dados_brutos[dados.COLUNA_NOME_ORIGINAL], "ANA SOUZA")
        self.assertEqual(dados.nome_proprio("JOÃO DA SILVA"), "João da Silva")


class TestRevisao(unittest.TestCase):
    def setUp(self) -> None:
        self.linhas = revisao.montar_revisao(_participantes(), padronizar=True)
        self.por_nome = {linha.nome_final: linha for linha in self.linhas}

    def test_status_iniciais(self) -> None:
        status = {nome: linha.status for nome, linha in self.por_nome.items()}
        self.assertEqual(
            status,
            {
                "Ana Souza": revisao.STATUS_OK,
                "Bruno Costa": revisao.STATUS_DUPLICADO,
                "Bruno Costa Sobrinho": revisao.STATUS_DUPLICADO,
                "Carla Nunes": revisao.STATUS_SEM_EMAIL,
                "Davi Lima": revisao.STATUS_EMAIL_INVALIDO,
            },
        )
        self.assertEqual(self.por_nome["Ana Souza"].nome_original, "ANA SOUZA")
        self.assertFalse(self.por_nome["Carla Nunes"].incluir)
        self.assertTrue(self.por_nome["Davi Lima"].incluir)
        self.assertEqual(
            revisao.resumo(self.linhas),
            {"total": 5, "incluidos": 4, "sem_email": 1, "invalidos": 1, "duplicados": 2},
        )

    def test_corrigir_email_resolve_duplicado_e_inclui(self) -> None:
        revisao.editar(self.por_nome["Bruno Costa Sobrinho"], email=" Sobrinho@Exemplo.com ")
        revisao.editar(self.por_nome["Carla Nunes"], email="carla@exemplo.com")
        revisao.editar(self.por_nome["Davi Lima"], email="davi@exemplo.com")
        revisao.recalcular(self.linhas)
        self.assertTrue(all(linha.status == revisao.STATUS_OK for linha in self.linhas))
        self.assertTrue(all(linha.incluir for linha in self.linhas))
        self.assertEqual(self.por_nome["Bruno Costa Sobrinho"].email, "sobrinho@exemplo.com")

    def test_excluir_um_tira_o_duplicado_do_outro(self) -> None:
        self.por_nome["Bruno Costa Sobrinho"].incluir = False
        revisao.recalcular(self.linhas)
        self.assertEqual(self.por_nome["Bruno Costa"].status, revisao.STATUS_OK)
        confirmados = revisao.participantes_confirmados(self.linhas)
        self.assertEqual(
            [p.nome for p in confirmados], ["Ana Souza", "Bruno Costa", "Davi Lima"]
        )

    def test_mesma_pessoa_em_outra_palestra_nao_e_duplicada(self) -> None:
        def pessoa(nome: str, palestra: str) -> Participante:
            return Participante(nome, "ana@exemplo.com", {"Nome": nome, "Palestra": palestra})

        linhas = revisao.montar_revisao(
            [pessoa("Ana Souza", "IA"), pessoa("ANA SOUZA", "Web")], padronizar=False
        )
        self.assertEqual([linha.status for linha in linhas], [revisao.STATUS_OK] * 2)
        # Na mesma palestra, é repetição de verdade.
        linhas = revisao.montar_revisao(
            [pessoa("Ana Souza", "IA"), pessoa("Ana Souza", "IA")], padronizar=False
        )
        self.assertEqual([linha.status for linha in linhas], [revisao.STATUS_DUPLICADO] * 2)

    def test_padronizacao_recalculada_respeita_edicao_manual(self) -> None:
        revisao.editar(self.por_nome["Bruno Costa"], nome="  Bruno  da Costa ")
        revisao.recalcular(self.linhas, padronizar=False)
        self.assertEqual(self.por_nome["Ana Souza"].nome_final, "ANA SOUZA")
        self.assertEqual(self.por_nome["Bruno Costa"].nome_final, "Bruno da Costa")
        participante = self.por_nome["Bruno Costa"].para_participante()
        self.assertEqual(participante.nome, "Bruno da Costa")
        self.assertEqual(participante.email, "bruno@exemplo.com")
        self.assertEqual(revisao.nome_mais_longo(self.linhas), "Bruno Costa Sobrinho")


class TestExemploRenderizado(unittest.TestCase):
    def test_recorte_da_frase(self) -> None:
        pdf = armazenamento.obter_pasta_modelos() / "_sintetico_revisao.pdf"
        _criar_modelo(pdf)
        templates.salvar_config_por_marcadores(pdf)
        modelo = templates.carregar_modelo(pdf)
        config = gerador.ConfiguracaoGeracao(dados_evento={"palestra": "IA"})
        pasta_previa = _ambiente.PASTA_DADOS / "previa_revisao"
        pastas: list = []

        def criar():
            pasta_previa.mkdir(parents=True, exist_ok=True)
            pastas.append(pasta_previa)
            return pasta_previa

        imagem = renderizar_exemplo(
            modelo,
            config,
            Participante("Maria Clara Fernandes", "m@exemplo.com"),
            criar,
            lambda pasta: shutil.rmtree(pasta, ignore_errors=True),
        )
        self.assertEqual(pastas, [pasta_previa])
        self.assertFalse(pasta_previa.exists(), "a pasta de prévia deve ser descartada")
        self.assertGreater(imagem.width, imagem.height)

        with pymupdf.open(str(pdf)) as documento:
            pagina = documento[0]
            area = area_da_frase(modelo, pagina)
            self.assertLess(area.height, pagina.rect.height / 2, "deve recortar só a frase")
            self.assertTrue(area.intersects(pymupdf.Rect(80, 160, 500, 230)))


def _pdf_com_imagem_grande(pdf, cor=(40, 60, 120)) -> bytes:
    """Grava um PDF com uma imagem de ~500 dpi e devolve os bytes dele."""
    documento = pymupdf.open()
    pagina = documento.new_page(width=842, height=595)
    # Imagem de 2000x1400 px num retângulo de 4 x 3 polegadas: ~500 dpi.
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 2000, 1400), False)
    pixmap.set_rect(pixmap.irect, (200, 220, 240))
    pixmap.set_rect(pymupdf.IRect(0, 0, 1000, 700), cor)
    pagina.insert_image(pymupdf.Rect(100, 100, 388, 316), pixmap=pixmap)
    pagina.insert_text((100, 400), "Certificado", fontsize=24)
    documento.save(str(pdf))
    documento.close()
    return pdf.read_bytes()


class TestOtimizarModelo(unittest.TestCase):
    def test_reduz_guarda_original_e_nao_repete(self) -> None:
        pasta = armazenamento.obter_pasta_modelos()
        pdf = pasta / "Otimizavel.pdf"
        _pdf_com_imagem_grande(pdf)
        try:
            resultado = templates.otimizar_modelo(pdf.name)
            self.assertLess(resultado.depois, resultado.antes)
            self.assertGreater(resultado.reducao, 0.0)
            self.assertEqual(resultado.imagens_reamostradas, 1)
            self.assertLess(resultado.diferenca_media, 2.0)
            self.assertIsNotNone(resultado.backup)
            self.assertTrue(resultado.backup.exists())
            self.assertEqual(resultado.backup.stat().st_size, resultado.antes)
            self.assertNotIn(resultado.backup.name, templates.listar_modelos())
            self.assertFalse(list(pasta.glob("_otimizando_*")))

            segunda = templates.otimizar_modelo(pdf.name)
            self.assertIsNone(segunda.backup, "a segunda vez não deve mudar nada")
            self.assertEqual(segunda.depois, segunda.antes)

            # O modelo é importado de novo com o mesmo nome (outro PDF): a
            # nova otimização guarda o novo original sem apagar o antigo.
            primeiro_backup = resultado.backup.read_bytes()
            novo_original = _pdf_com_imagem_grande(pdf, cor=(250, 120, 30))
            terceira = templates.otimizar_modelo(pdf.name)
            self.assertIsNotNone(terceira.backup)
            self.assertNotEqual(terceira.backup, resultado.backup)
            self.assertEqual(terceira.backup.read_bytes(), novo_original)
            self.assertEqual(resultado.backup.read_bytes(), primeiro_backup)
        finally:
            for arquivo in pasta.glob("*Otimizavel*.pdf"):
                arquivo.unlink()


if __name__ == "__main__":
    unittest.main()
