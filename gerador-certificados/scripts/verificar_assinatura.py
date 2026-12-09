"""Verificação do posicionamento da assinatura no rodapé do EQD.

Carrega o modelo real de %APPDATA%, aplica a correção de posicionamento da
GUI, gera um certificado com a data "07 de outubro de 2026" e mede com
PyMuPDF o retângulo da imagem, o bbox da palavra "07" e o da linha da data.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pymupdf

from src import gerador, gui, templates
from src.dados import Participante

PASTA_DADOS = Path(os.path.expandvars(r"%APPDATA%\GeradorCertificados"))
CAMINHO_MODELO = PASTA_DADOS / "modelos" / "Certificado eqd.pdf"
CAMINHO_JSON = PASTA_DADOS / "modelos" / "Certificado eqd.json"

# bbox da tinta no PNG (alfa > 30): (395, 244, 1485, 1140) num canvas 1600x1448
TINTA_PX = (395, 244, 1485, 1140)
CANVAS_PX = (1600, 1448)


class _ContextoAssinatura:
    """Objeto mínimo que satisfaz o que a GUI usa em _posicionar_…."""

    _controles_campos: dict = {}

    def _log(self, *_a, **_k) -> None:
        pass


def _aplicar_correcao(modelo) -> None:
    bloco = modelo.blocos.get(gui.NOME_BLOCO_ASSINATURA)
    if not isinstance(bloco, dict):
        return
    ctx = _ContextoAssinatura()
    alterou = gui.Aplicacao._posicionar_assinatura_acima_da_data(
        ctx, modelo, bloco, somente_se_cobrir=False
    )
    print(f"correcao_aplicada={alterou}")
    print(f"bloco_assinatura_final y={bloco.get('y')} largura={bloco.get('largura')}")


def _tinta_em_pontos(rect) -> tuple[float, float]:
    x0, y0, x1, y1 = rect
    sx = (x1 - x0) / CANVAS_PX[0]
    sy = (y1 - y0) / CANVAS_PX[1]
    topo = y0 + TINTA_PX[1] * sy
    pe = y0 + TINTA_PX[3] * sy
    return topo, pe


def main() -> None:
    modelo = templates.carregar_modelo(CAMINHO_MODELO)

    dados = {
        "cidade": "Salvador - BA",
        "data_emissao": "07 de outubro de 2026",
        "coordenador": "Prof. Teste",
        "cargo_coordenador": "Coordenador(a) do Evento",
        "projeto": "Educacao Quimica em Debate",
        "palestra": "Mesa Redonda de Exemplo",
        "data_evento": "01/10/2026",
        "carga_horaria": "2 horas",
    }
    pasta_local = Path(__file__).resolve().parent.parent / "saida"
    pasta_local.mkdir(exist_ok=True)
    config = gerador.ConfiguracaoGeracao(
        pasta_saida=str(pasta_local),
        sobrescrever=True,
        dados_evento=dados,
    )

    participante = Participante(nome="Teste Verificacao")

    _aplicar_correcao(modelo)
    pdf = gerador.gerar_certificado(participante, modelo, config)
    print("pdf=", pdf)

    doc = pymupdf.open(pdf)
    pag = doc.load_page(0)
    print("pagina=", pag.rect)

    infos = pag.get_image_info()
    info_assinatura = next(
        i for i in infos if i["width"] == CANVAS_PX[0] and i["height"] == CANVAS_PX[1]
    )
    print("image_assinatura=", info_assinatura)
    rect = pymupdf.Rect(info_assinatura["bbox"])
    topo, pe = _tinta_em_pontos(rect)
    print(f"tinta_topo={topo:.2f} tinta_pe={pe:.2f} tinta_altura={pe - topo:.2f}")

    words = pag.get_text("words")
    bbox_07 = None
    bbox_data = None
    bbox_coord = None
    for w in words:
        texto = w[4]
        r = pymupdf.Rect(w[:4])
        if texto == "07":
            bbox_07 = r if bbox_07 is None else bbox_07 | r
        if 580 < w[1] < 630:
            bbox_data = r if bbox_data is None else bbox_data | r
        if 690 < w[1] < 780:
            bbox_coord = r if bbox_coord is None else bbox_coord | r
    print("bbox_07=", bbox_07)
    print("bbox_data=", bbox_data)
    print("bbox_coord=", bbox_coord)

    tinta_rect = pymupdf.Rect(rect.x0, topo, rect.x1, pe)

    check_i = topo >= 618.0
    check_ii = pe <= 666.0
    check_iii = bbox_data is None or not tinta_rect.intersects(bbox_data)
    check_iv = bbox_coord is None or not tinta_rect.intersects(bbox_coord)
    print(f"(i) topo >= 618 : {check_i}")
    print(f"(ii) pe <= 666 : {check_ii}")
    print(f"(iii) sem intersecao com a data : {check_iii}")
    print(f"(iv) sem intersecao com o coordenador : {check_iv}")

    escala = 150 / 72
    clip = pymupdf.Rect(380, 560, 810, 780)
    pix = pag.get_pixmap(matrix=pymupdf.Matrix(escala, escala), clip=clip)
    destino = pasta_local / "assinatura_rodape_150dpi.png"
    pix.save(str(destino))
    print("recorte=", destino.resolve())

    doc.close()


if __name__ == "__main__":
    main()
