"""
Testes da importação por marcadores (Fase 3).

Gera um PDF modelo SINTÉTICO com fundo colorido (vetorial), uma imagem por
trás do texto, um parágrafo com negrito inline e um marcador quebrado em duas
linhas; importa, gera para um nome curto e um longo e confere:

- o texto final, sem nenhum "[" sobrando;
- que o fundo não foi coberto (pixel de fundo igual antes/depois);
- a redução automática da fonte e a falha clara abaixo do piso.
"""

from __future__ import annotations

import shutil
import unittest
from pathlib import Path

from tests import _ambiente  # noqa: F401  (antes de src)

import pymupdf

from src import armazenamento, gerador, marcadores, templates
from src.dados import Participante

COR_FUNDO = (0.80, 0.90, 1.00)
COR_IMAGEM = (255, 230, 200)
RET_IMAGEM = pymupdf.Rect(60, 150, 260, 250)
NOME_CURTO = "Ana Souza"
NOME_LONGO = "Maria Clara Fernandes de Albuquerque Nascimento Santos"


def _criar_modelo(caminho: Path) -> None:
    """Modelo A4 paisagem com fundo, imagem, negrito inline e marcador quebrado."""
    doc = pymupdf.open()
    pg = doc.new_page(width=842, height=595)
    pg.draw_rect(pg.rect, color=None, fill=COR_FUNDO)
    imagem = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
    imagem.set_rect(imagem.irect, COR_IMAGEM)
    pg.insert_image(RET_IMAGEM, pixmap=imagem)

    cor = (0.15, 0.15, 0.30)
    pg.insert_text((330, 90), "CERTIFICADO", fontname="hebo", fontsize=30, color=cor)
    # Parágrafo de 3 linhas, alinhado à esquerda, passo de 24 pt.
    pg.insert_text((80, 180), "Certificamos que [Nome do", fontname="helv", fontsize=18, color=cor)
    x = 80 + pymupdf.get_text_length("Participante] participou da palestra ", "helv", 18)
    pg.insert_text((80, 204), "Participante] participou da palestra ", fontname="helv", fontsize=18, color=cor)
    pg.insert_text((x, 204), "[Palestra]", fontname="hebo", fontsize=18, color=cor)
    pg.insert_text(
        (80, 228), "realizada em [Data do evento], carga de [Carga horária].",
        fontname="helv", fontsize=18, color=cor,
    )
    # Linhas soltas, centralizadas na página.
    for y, texto in ((330, "[Cidade], [Data de emissão]"), (400, "[Nome e Cargo do Coordenador]")):
        largura = pymupdf.get_text_length(texto, "helv", 14)
        pg.insert_text(((842 - largura) / 2, y), texto, fontname="helv", fontsize=14, color=cor)
    doc.save(str(caminho))
    doc.close()


def _criar_modelo_nome_sozinho(caminho: Path) -> None:
    """Modelo com o nome numa linha sozinha, centralizado, corpo 30."""
    doc = pymupdf.open()
    pg = doc.new_page(width=842, height=595)
    pg.draw_rect(pg.rect, color=None, fill=COR_FUNDO)
    texto = "[Nome do Participante]"
    largura = pymupdf.get_text_length(texto, "helv", 30)
    pg.insert_text(((842 - largura) / 2, 300), texto, fontname="helv", fontsize=30)
    doc.save(str(caminho))
    doc.close()


def _texto(caminho: str | Path) -> str:
    with pymupdf.open(str(caminho)) as doc:
        bruto = doc[0].get_text("text", flags=pymupdf.TEXTFLAGS_TEXT & ~pymupdf.TEXT_PRESERVE_LIGATURES)
    return " ".join(bruto.replace("\xa0", " ").split())


def _caixas_de_caracteres(pagina: pymupdf.Page) -> list[pymupdf.Rect]:
    caixas = []
    for bloco in pagina.get_text("rawdict").get("blocks", []):
        for linha in bloco.get("lines", []):
            for span in linha.get("spans", []):
                for ch in span.get("chars", []):
                    if ch["c"].strip():
                        caixas.append(pymupdf.Rect(ch["bbox"]))
    return caixas


class TestDeteccao(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.pasta = _ambiente.PASTA_DADOS / "marcadores"
        cls.pasta.mkdir(parents=True, exist_ok=True)
        cls.pdf = cls.pasta / "sintetico.pdf"
        _criar_modelo(cls.pdf)

    def test_marcadores_e_sugestoes(self) -> None:
        achados = templates.detectar_marcadores(self.pdf)
        self.assertEqual(
            [(m.bruto, m.sugestao) for m in achados],
            [
                ("[Nome do Participante]", "nome"),
                ("[Palestra]", "palestra"),
                ("[Data do evento]", "data_evento"),
                ("[Carga horária]", "carga_horaria"),
                ("[Cidade]", "cidade"),
                ("[Data de emissão]", "data_emissao"),
                ("[Nome e Cargo do Coordenador]", "coordenador_e_cargo"),
            ],
        )
        quebrado = achados[0]
        self.assertEqual(len(quebrado.retangulos), 2, "marcador quebrado deve ter 2 caixas")
        self.assertEqual(quebrado.linhas, [0, 1])
        self.assertEqual(quebrado.fonte, "Helvetica")
        self.assertAlmostEqual(quebrado.tamanho, 18, places=1)
        self.assertTrue(achados[1].negrito)
        self.assertEqual(achados[0].paragrafo, achados[3].paragrafo)

    def test_paragrafo_e_estilos(self) -> None:
        analise = marcadores.analisar_pdf(self.pdf)
        corpo = analise.paragrafos[analise.marcadores[0].paragrafo]
        self.assertEqual(len(corpo.linhas), 3)
        self.assertEqual(corpo.alinhamento, "left")
        self.assertAlmostEqual(corpo.passo, 24, places=1)
        self.assertEqual(corpo.fonte_negrito, "Helvetica-Bold")
        config = marcadores.criar_config_por_marcadores(self.pdf, analise=analise)
        texto = config["blocos"]["paragrafo"]["texto"]
        self.assertIn("<b>{palestra}</b>", texto)
        self.assertIn("{nome}", texto)
        self.assertNotIn("[", texto)

    def test_ignorar_mantem_o_texto(self) -> None:
        config = marcadores.criar_config_por_marcadores(self.pdf, mapeamento={4: "ignorar"})
        self.assertIn("[Cidade]", config["blocos"]["data_emissao"]["texto"])

    def test_sem_marcadores(self) -> None:
        pdf = self.pasta / "sem_marcadores.pdf"
        doc = pymupdf.open()
        doc.new_page().insert_text((72, 72), "Certificado sem campos", fontsize=12)
        doc.save(str(pdf))
        doc.close()
        self.assertEqual(templates.detectar_marcadores(pdf), [])

    def test_sugestoes_avulsas(self) -> None:
        casos = {
            "Nome do Participante": "nome",
            "NOME COMPLETO": "nome",
            "Data de emissão": "data_emissao",
            "Data da palestra": "data_evento",
            "Título da Palestra": "palestra",
            "Carga Horária": "carga_horaria",
            "Cidade": "cidade",
            "Nome do Projeto": "projeto",
            "Cargo": "cargo_coordenador",
            "Coordenadora": "coordenador",
            "Logotipo": "ignorar",
        }
        for texto, esperado in casos.items():
            self.assertEqual(marcadores.sugerir_campo(texto), esperado, texto)


class TestGeracaoPorMarcadores(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        pasta = armazenamento.obter_pasta_modelos()
        cls.pdf = pasta / "_sintetico_marcadores.pdf"
        _criar_modelo(cls.pdf)
        templates.salvar_config_por_marcadores(cls.pdf)
        cls.modelo = templates.carregar_modelo(cls.pdf)
        cls.config = gerador.ConfiguracaoGeracao(
            nome_execucao="marcadores",
            dados_evento={
                "palestra": "Química & Arte",
                "data_evento": "12 de agosto de 2026",
                "carga_horaria": "2 horas",
                "cidade": "Salvador - BA",
                "data_emissao": "13 de agosto de 2026",
                "coordenador": "Profa. Fictícia",
                "cargo_coordenador": "Coordenadora",
            },
        )
        resultado = gerador.gerar_certificados(
            [Participante(NOME_CURTO, "a@exemplo.com"), Participante(NOME_LONGO, "m@exemplo.com")],
            cls.modelo,
            cls.config,
        )
        assert not resultado.erros, resultado.erros
        cls.gerados = resultado.caminhos

    def test_texto_final_sem_colchetes(self) -> None:
        for caminho, nome in zip(self.gerados, (NOME_CURTO, NOME_LONGO)):
            texto = _texto(caminho)
            self.assertNotIn("[", texto)
            self.assertIn(nome, texto)
            self.assertIn("Química & Arte", texto)
            self.assertIn("Salvador - BA, 13 de agosto de 2026", texto)
            self.assertIn("Profa. Fictícia - Coordenadora", texto)

    def test_negrito_preservado(self) -> None:
        with pymupdf.open(self.gerados[0]) as doc:
            fontes = {
                span["font"]: span["text"]
                for bloco in doc[0].get_text("dict")["blocks"]
                for linha in bloco.get("lines", [])
                for span in linha["spans"]
                if "Arte" in span["text"]
            }
        self.assertTrue(any("bold" in nome.lower() for nome in fontes), fontes)

    def test_fundo_e_imagem_preservados(self) -> None:
        with pymupdf.open(str(self.pdf)) as original, pymupdf.open(self.gerados[0]) as gerado:
            antes, depois = original[0], gerado[0]
            self.assertEqual(len(antes.get_images()), len(depois.get_images()))
            pix_antes, pix_depois = antes.get_pixmap(), depois.get_pixmap()
            ocupadas = _caixas_de_caracteres(antes) + _caixas_de_caracteres(depois)
            areas = self.modelo.blocos["paragrafo"]["areas_remocao"]
            conferidos = {"fundo": False, "imagem": False}
            for area in areas:
                rect = pymupdf.Rect(area)
                y = (rect.y0 + rect.y1) / 2
                for x in range(int(rect.x0) + 1, int(rect.x1) - 1):
                    ponto = pymupdf.Point(x + 0.5, y)
                    if any(ponto in caixa for caixa in ocupadas):
                        continue
                    tipo = "imagem" if ponto in RET_IMAGEM else "fundo"
                    if conferidos[tipo]:
                        continue
                    cor_antes = pix_antes.pixel(x, int(y))
                    self.assertEqual(cor_antes, pix_depois.pixel(x, int(y)), (tipo, x, y))
                    self.assertNotEqual(cor_antes, (255, 255, 255), "o pixel de fundo não pode ser branco")
                    conferidos[tipo] = True
            self.assertTrue(all(conferidos.values()), conferidos)


class TestNomeLongo(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        pasta = armazenamento.obter_pasta_modelos()
        cls.pdf = pasta / "_nome_sozinho.pdf"
        _criar_modelo_nome_sozinho(cls.pdf)
        templates.salvar_config_por_marcadores(cls.pdf)
        cls.modelo = templates.carregar_modelo(cls.pdf)

    def _gerar(self, nome: str, piso: float) -> str:
        config = gerador.ConfiguracaoGeracao(escala_minima_fonte=piso)
        config.pasta_saida = str(_ambiente.PASTA_DADOS / "saida" / "nome_longo")
        return gerador.gerar_certificado(Participante(nome, "n@exemplo.com"), self.modelo, config)

    def _tamanho_do_nome(self, caminho: str) -> float:
        with pymupdf.open(caminho) as doc:
            return max(
                span["size"]
                for bloco in doc[0].get_text("dict")["blocks"]
                for linha in bloco.get("lines", [])
                for span in linha["spans"]
            )

    def test_nome_que_cabe_nao_encolhe(self) -> None:
        caminho = self._gerar(NOME_CURTO, 0.7)
        self.assertAlmostEqual(self._tamanho_do_nome(caminho), 30, delta=0.2)

    def test_nome_longo_encolhe_ate_caber(self) -> None:
        nome = "Maria Clara Fernandes de Albuquerque"
        caminho = self._gerar(nome, 0.7)
        tamanho = self._tamanho_do_nome(caminho)
        self.assertLess(tamanho, 30)
        self.assertGreaterEqual(tamanho, 30 * 0.7 - 0.2)
        self.assertIn(nome, _texto(caminho))

    def test_abaixo_do_piso_falha_com_mensagem_clara(self) -> None:
        with self.assertRaises(ValueError) as contexto:
            self._gerar(NOME_LONGO, 0.7)
        self.assertIn("não coube", str(contexto.exception))
        self.assertIn("70%", str(contexto.exception))
        # Com um piso menor, o mesmo nome passa.
        self.assertIn(NOME_LONGO, _texto(self._gerar(NOME_LONGO, 0.4)))


class TestLinhaVizinha(unittest.TestCase):
    """A redação do marcador não pode apagar uma linha fixa colada a ele."""

    def test_linha_fixa_colada_ao_nome_continua(self) -> None:
        pdf = armazenamento.obter_pasta_modelos() / "_linha_vizinha.pdf"
        doc = pymupdf.open()
        pg = doc.new_page(width=842, height=595)
        pg.insert_text((80, 200), "[Nome do Participante]", fontname="helv", fontsize=18)
        # Outro corpo (outro parágrafo), com a caixa invadindo a do nome.
        pg.insert_text((80, 216), "Texto fixo vizinho", fontname="helv", fontsize=12)
        pg.insert_text((80, 180), "Linha fixa de cima", fontname="helv", fontsize=12)
        doc.save(str(pdf))
        doc.close()

        analise = marcadores.analisar_pdf(pdf)
        self.assertEqual(len(analise.paragrafos), 3)
        templates.salvar_config_por_marcadores(pdf, analise=analise)
        modelo = templates.carregar_modelo(pdf)
        config = gerador.ConfiguracaoGeracao()
        config.pasta_saida = str(_ambiente.PASTA_DADOS / "saida" / "linha_vizinha")
        caminho = gerador.gerar_certificado(Participante(NOME_CURTO, "a@exemplo.com"), modelo, config)
        texto = _texto(caminho)
        self.assertNotIn("[", texto)
        self.assertIn(NOME_CURTO, texto)
        self.assertIn("Texto fixo vizinho", texto)
        self.assertIn("Linha fixa de cima", texto)

    def test_miolo_da_linha(self) -> None:
        self.assertEqual(marcadores.miolo_da_linha([0, 10, 50, 20]), [0.0, 13.0, 50.0, 17.0])
        self.assertIsNone(marcadores.miolo_da_linha([1, 2]))


class TestFontes(unittest.TestCase):
    def test_fonte_ausente_gera_aviso_e_substituta(self) -> None:
        resolvidas = marcadores.resolver_fontes("ABCDEF+FonteInexistente-Regular", "FonteInexistente-Bold")
        self.assertIsNone(resolvidas.arquivo_regular)
        self.assertEqual(resolvidas.substituta, "Helvetica")
        self.assertTrue(resolvidas.avisos and "não encontrada" in resolvidas.avisos[0])
        self.assertEqual(marcadores.resolver_fontes("TimesNewRomanPSMT").familia.split(",")[-1].strip(), "serif")

    def test_fonte_da_pasta_do_usuario(self) -> None:
        origem = None
        for pasta in templates._pastas_fontes_sistema():
            origem = next(iter(sorted(pasta.glob("*.ttf"))), None)
            if origem:
                break
        if origem is None:
            self.skipTest("nenhuma fonte .ttf no sistema para copiar")
        destino = marcadores.pasta_fontes_usuario() / "FonteTeste-Regular.ttf"
        shutil.copy2(origem, destino)
        try:
            self.assertEqual(marcadores.localizar_arquivo_fonte("ABCDEF+FonteTeste-Regular"), destino)
            resolvidas = marcadores.resolver_fontes("FonteTeste-Regular")
            self.assertEqual(resolvidas.arquivo_regular, destino)
            self.assertEqual(resolvidas.avisos, [])
        finally:
            destino.unlink(missing_ok=True)


class TestModeloEqd(unittest.TestCase):
    def test_modelo_real_por_marcadores(self) -> None:
        origem = _ambiente.RAIZ_PROJETO / "templates" / "Certificado eqd.pdf"
        if not origem.is_file():
            self.skipTest("templates/Certificado eqd.pdf ausente")
        pdf = armazenamento.obter_pasta_modelos() / "_eqd_marcadores.pdf"
        shutil.copy2(origem, pdf)
        templates.salvar_config_por_marcadores(pdf)
        modelo = templates.carregar_modelo(pdf)
        self.assertEqual(set(modelo.blocos), {"nome", "data_emissao", "coordenador_e_cargo"})
        config = gerador.ConfiguracaoGeracao(
            nome_execucao="eqd",
            dados_evento={"coordenador": "Profa. Fictícia", "cargo_coordenador": "Coordenadora"},
        )
        resultado = gerador.gerar_certificados(
            [Participante(NOME_CURTO, "a@exemplo.com"), Participante(NOME_LONGO, "m@exemplo.com")],
            modelo,
            config,
        )
        self.assertEqual(resultado.erros, [])
        for caminho, nome in zip(resultado.caminhos, (NOME_CURTO, NOME_LONGO)):
            texto = _texto(caminho)
            self.assertIn(nome, texto)
            self.assertNotIn("[", texto)


if __name__ == "__main__":
    unittest.main()
