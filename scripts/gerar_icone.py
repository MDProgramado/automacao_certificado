"""
gerar_icone.py
Gera o ícone do executável em assets/icone.ico, de forma programática.

O desenho é feito com Pillow — não existe arquivo de imagem binário no
repositório. Quem clona o projeto roda este script uma vez antes do build:

    python scripts/gerar_icone.py

O arquivo gerado (assets/icone.ico) está no .gitignore: quem recebe o
repositório regenera com o mesmo comando e sai o mesmo ícone.

Desenho: um "selo de certificado" — disco azul com gradiente, folha branca
com linhas de texto e um selo dourado com fita no canto inferior direito.
Sem dependência de fontes do sistema.

Saída:
    assets/icone.ico — 16, 32, 48, 64, 128 e 256 px.

Códigos de saída:
    0 — ícone gerado;
    1 — Pillow ausente ou falha ao gravar o arquivo.
"""

from __future__ import annotations

import sys
from pathlib import Path

try:
    from PIL import Image, ImageDraw
except ImportError:
    print(
        "[ERRO] Pillow não está instalado.\n"
        "       Instale as dependências do projeto com:\n"
        "           python -m pip install -r requirements.txt",
        file=sys.stderr,
    )
    sys.exit(1)

# Tamanhos gravados no .ico. O 256 é a base do desenho; os menores saem
# por redimensionamento, para o selo continuar reconhecível em 16 px.
TAMANHOS = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
BASE = 256

# Paleta: azul institucional do disco, folha branca, texto cinza-azulado,
# dourado do selo.
AZUL_TOPO = (23, 92, 168)
AZUL_BASE = (8, 44, 92)
BRANCO = (255, 255, 255)
TEXTO = (94, 114, 140)
OURO = (240, 185, 66)
OURO_ESCURO = (196, 140, 30)
FITAS = (218, 84, 84)

# Raio do disco (o ícone "redondo" de app), em função da base.
RAIO = int(BASE * 0.46)


def _gradiente_vertical(largura: int, altura: int, topo: tuple, base: tuple):
    """
    Cria uma imagem RGB com gradiente vertical entre duas cores.

    Args:
        largura: Largura da imagem.
        altura: Altura da imagem.
        topo: Cor RGB do topo (R, G, B).
        base: Cor RGB da base (R, G, B).

    Returns:
        Image.Image: Imagem RGB já preenchida.
    """
    imagem = Image.new("RGB", (largura, altura))
    desenho = ImageDraw.Draw(imagem)

    for y in range(altura):
        t = y / max(altura - 1, 1)
        cor = tuple(
            round(topo[i] + (base[i] - topo[i]) * t) for i in range(3)
        )
        desenho.line([(0, y), (largura, y)], fill=cor)

    return imagem


def _desenhar_folha(desenho: ImageDraw.ImageDraw) -> None:
    """
    Desenha a folha branca do certificado com três linhas de texto.

    Args:
        desenho: Contexto de desenho da imagem base (256 px).
    """
    # Folha: retângulo branco central, um pouco abaixo do centro óptico.
    folha = (
        BASE * 0.24,
        BASE * 0.20,
        BASE * 0.76,
        BASE * 0.72,
    )
    desenho.rounded_rectangle(
        folha,
        radius=BASE * 0.03,
        fill=BRANCO,
        outline=(226, 234, 244),
        width=2,
    )

    # Três linhas de "texto" — a primeira mais longa, como um título.
    larguras = (0.34, 0.42, 0.30)
    espessura = max(BASE // 42, 3)
    y = BASE * 0.34
    for i, fracao in enumerate(larguras):
        x0 = BASE * 0.30
        x1 = x0 + BASE * fracao
        cor = TEXTO if i else (51, 106, 168)
        desenho.line([(x0, y), (x1, y)], fill=cor, width=espessura)
        y += BASE * 0.11


def _desenhar_selo(desenho: ImageDraw.ImageDraw) -> None:
    """
    Desenha o selo dourado com fitas no canto inferior direito da folha.

    Args:
        desenho: Contexto de desenho da imagem base (256 px).
    """
    cx, cy = BASE * 0.66, BASE * 0.62
    raio = BASE * 0.10

    # Fitas: dois retângulos inclinados para baixo, atrás do disco.
    largura_fita = BASE * 0.055
    for deslocamento in (-largura_fita * 0.6, largura_fita * 0.6):
        topo = cy + raio * 0.4
        base = cy + raio * 1.9
        desenho.polygon(
            [
                (cx + deslocamento - largura_fita / 2, topo),
                (cx + deslocamento + largura_fita / 2, topo),
                (cx + deslocamento + largura_fita * 0.9, base),
                (cx + deslocamento - largura_fita * 0.9, base),
            ],
            fill=FITAS,
        )

    # Disco dourado com contorno mais escuro e brilho interno.
    desenho.ellipse(
        [cx - raio, cy - raio, cx + raio, cy + raio],
        fill=OURO,
        outline=OURO_ESCURO,
        width=max(BASE // 64, 2),
    )
    desenho.ellipse(
        [cx - raio * 0.45, cy - raio * 0.45, cx + raio * 0.45, cy + raio * 0.45],
        fill=OURO_ESCURO,
    )


def gerar_icone(destino: Path) -> Path:
    """
    Desenha o ícone e grava o `.ico` com todos os tamanhos.

    O desenho é feito uma única vez em 256 px e redimensionado para os
    demais tamanhos, para o selo continuar reconhecível em 16 px.

    Args:
        destino: Caminho do arquivo `.ico` a gravar.

    Returns:
        Path: O mesmo `destino`, depois de gravado.

    Raises:
        OSError: Se a pasta ou o arquivo não puderem ser gravados.
    """
    imagem = _gradiente_vertical(BASE, BASE, AZUL_TOPO, AZUL_BASE)
    mascarador = Image.new("L", (BASE, BASE), 0)
    ImageDraw.Draw(mascarador).ellipse(
        [BASE // 2 - RAIO, BASE // 2 - RAIO, BASE // 2 + RAIO, BASE // 2 + RAIO],
        fill=255,
    )
    imagem.putalpha(mascarador)

    desenho = ImageDraw.Draw(imagem)
    _desenhar_folha(desenho)
    _desenhar_selo(desenho)

    destino.parent.mkdir(parents=True, exist_ok=True)
    imagem.save(destino, format="ICO", sizes=TAMANHOS)
    return destino


def main() -> int:
    """
    Ponto de entrada: gera o ícone e relata onde ele ficou.

    Returns:
        int: 0 quando o ícone é gravado, 1 em caso de falha.
    """
    raiz = Path(__file__).resolve().parent.parent
    destino = raiz / "assets" / "icone.ico"

    try:
        gerar_icone(destino)
    except OSError as erro:
        print(f"[ERRO] Não foi possível gravar '{destino}': {erro}", file=sys.stderr)
        return 1

    tamanhos = ", ".join(f"{t[0]}px" for t in TAMANHOS)
    print(f"[OK] Ícone gerado: {destino} ({tamanhos})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
