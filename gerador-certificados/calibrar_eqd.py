"""
Lê o PDF do certificado EQD e gera o JSON de metadados do modelo
("Certificado eqd.json") na pasta de modelos do usuário, já calibrado com o
texto real do EQD e os blocos do rodapé.

Roda uma vez. Depois você ajusta fino na GUI (posições) e salva.

O que este script mede, e por quê
--------------------------------
Rodar às cegas, com `tamanho` e `cor` fixos no código, produz certificados
visivelmente errados: um parágrafo a 14 pt num gabarito de 26 pt sai miúdo, e
preto num gabarito roxo destoa. Por isso os três valores que deveriam ser
medidos — o retângulo do parágrafo, o tamanho da fonte e a cor — são lidos do
PDF em vez de chutados:

  * Retângulo do parágrafo: união dos blocos de texto que ficam entre as
    linhas "Certificamos ..." e "... horas.", e não a união das palavras
    "Certificamos" e "horas". Buscar só a primeira e a última palavra dá a
    largura do pedaço da esquerda e da direita — no EQD, 385 pt em vez dos
    742 pt do parágrafo inteiro — e o texto quebra em dezenas de linhas.

  * Tamanho e cor: lidos dos spans do PDF dentro da região de cada bloco
    (`templates.detectar_estilo_em`). Os dois placeholders que o gerador troca
    (`{nome}` e `{palestra}`) mudam o comprimento do texto, mas nunca o corpo
    da fonte, então o estilo medido é o que o texto novo vai usar.

  * Centro das linhas do rodapé: centro da LINHA inteira, e não o centro da
    palavra procurada. "Salvador" é a primeira palavra de "Salvador - BA, ...";
    ancorar nela joga a linha uns 100 pt para a esquerda da página.

O `dpi_aproximado` do JSON anterior é preservado: o gerador o usa para
decidir a resolução de rasterização, e perdê-lo não traz nenhum ganho.
"""

import json
import shutil
import sys
from pathlib import Path

import pymupdf

RAIZ_PROJETO = Path(__file__).resolve().parent
if str(RAIZ_PROJETO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROJETO))

from src.armazenamento import obter_pasta_modelos  # noqa: E402 - import após o caminho

# O modelo mora na pasta de modelos do usuário (ver `src.armazenamento`), e
# não mais em `templates/` do projeto: aquele diretório é renomeado para
# `templates_backup_migrado/` na primeira execução.
NOME_MODELO = "Certificado eqd"
PDF_ORIGEM = obter_pasta_modelos() / f"{NOME_MODELO}.pdf"
JSON_DESTINO = obter_pasta_modelos() / f"{NOME_MODELO}.json"

# Trechos que delimitam o parágrafo do corpo no PDF, e os textos que o
# substituem no certificado. Os placeholders entre chaves são trocados pelo
# gerador (ver `gerador._montar_contexto`).
INICIO_PARAGRAFO = "Certificamos"
FIM_PARAGRAFO = "horas."
PALAVRA_LOCAL_DATA = "Salvador"
PALAVRA_COORDENADOR = "Coordenador"

TEXTO_CORPO = (
    "Certificamos que {nome} participou da mesa redonda "
    "'{palestra}', promovida pelo projeto {projeto}, "
    "realizada em formato online no dia {data_evento}, "
    "com uma carga horária total de {carga_horaria}."
)
TEXTO_LOCAL_DATA = "{cidade}, {data_emissao}"
TEXTO_COORDENADOR = "{coordenador} - {cargo_coordenador}"

# Margem, em pontos, somada ao retângulo medido. O texto novo tem o tamanho da
# fonte original, mas a caixa precisa de folga: uma medição colada na borda
# deixa o pixel da última linha suja com o texto que a máscara não cobriu.
MARGEM = 3.0

# Fonte do rodapé. O EQD usa a Nourd, que não é distribuída com o projeto e
# portanto não pode ser carregada; `tiro` é o substituto serifado mais
# próximo do que o gerador já usa nos certificados.
FONTE_RODAPE = "tiro"

# Altura de uma linha do rodapé, em múltiplos do tamanho da fonte. O
# `insert_textbox` do PyMuPDF reserva um pouco mais que o `lineheight` pedido
# (ele soma ascendente e descendente), então 1.3 não basta para caber duas
# linhas: com 1.3 o `rc` voltava negativo por meio ponto. 1.6 dá folga real.
FATOR_ALTURA_LINHA = 1.6

# Linhas de rodapé que o retângulo precisa comportar. Uma cabe com folga; a
# segunda é seguro para quando o texto substituto não cabe em uma só — data por
# extenso e nome de coordenador são compridos.
LINHAS_RODAPE = 2

# Folga mantida entre a máscara e a arte decorativa vizinha.
GAP_ENTRE_ARTES = 2.0

# Uma imagem que cobre quase a página inteira é o fundo do gabarito, não
# decoração: não pode contar como obstáculo, senão não sobra espaço livre
# nenhum. O mesmo vale para o preenchimento branco de página cheia.
AREA_MINIMA_OBSTACULO = 0.90


def _uniao(bboxes: list[tuple[float, float, float, float]]) -> list[float]:
    """
    Junta vários retângulos em um só, dos cantos mais externos.

    Args:
        bboxes: Lista de tuplas `(x0, y0, x1, y1)`.

    Returns:
        list[float]: `[x0, y0, x1, y1]` da união.
    """
    return [
        min(b[0] for b in bboxes),
        min(b[1] for b in bboxes),
        max(b[2] for b in bboxes),
        max(b[3] for b in bboxes),
    ]


def _com_margem(retangulo: list[float], margem: float = MARGEM) -> list[float]:
    """
    Expande um retângulo por uma margem simétrica, em todas as bordas.

    Args:
        retangulo: `[x0, y0, x1, y1]` em pontos.
        margem: Quanto somar de cada lado.

    Returns:
        list[float]: Retângulo expandido, arredondado para 1 casa.
    """
    x0, y0, x1, y1 = retangulo
    return [
        round(max(0.0, x0 - margem), 1),
        round(max(0.0, y0 - margem), 1),
        round(x1 + margem, 1),
        round(y1 + margem, 1),
    ]


def _retangulo_do_paragrafo(page: pymupdf.Page) -> list[float]:
    """
    Mede o retângulo do parágrafo do corpo no PDF.

    A estratégia é linha a linha, e não palavra a palavra: entra no primeiro
    bloco de texto que contém o trecho inicial e sai no primeiro que contém o
    trecho final. Assim o retângulo cobre o parágrafo inteiro, com a largura de
    todas as suas linhas — inclusive as mais largas, que raramente coincidem
    com a primeira.

    Args:
        page: Página do modelo.

    Returns:
        list[float]: `[x0, y0, x1, y1]` com a margem já somada.

    Raises:
        SystemExit: Se nenhum dos trechos for encontrado no PDF.
    """
    blocos = [b for b in page.get_text("dict")["blocks"] if b.get("type") == 0]

    alvo_inicio = next(
        (b for b in blocos if INICIO_PARAGRAFO in _texto_do_bloco(b)), None
    )
    alvo_fim = next(
        (b for b in blocos if FIM_PARAGRAFO in _texto_do_bloco(b)), None
    )

    if alvo_inicio is None or alvo_fim is None:
        raise SystemExit(
            f"Não localizei o parágrafo no PDF.\n"
            f"  Procuro por: {INICIO_PARAGRAFO!r} e {FIM_PARAGRAFO!r}\n"
            f"  Se o gabarito mudou, ajuste INICIO_PARAGRAFO/FIM_PARAGRAFO."
        )

    inicio, fim = blocos.index(alvo_inicio), blocos.index(alvo_fim)
    if inicio > fim:
        inicio, fim = fim, inicio

    # Um parágrafo justificado tem todas as linhas com a mesma altura; a união
    # dos blocos do intervalo é o próprio parágrafo.
    return _com_margem(_uniao([b["bbox"] for b in blocos[inicio : fim + 1]]))


def _texto_do_bloco(bloco: dict) -> str:
    """
    Junta o texto de todas as linhas de um bloco do `get_text("dict")`.

    Args:
        bloco: Bloco de texto do PyMuPDF.

    Returns:
        str: Texto do bloco, com espaços normalizados.
    """
    partes = [
        span.get("text", "")
        for linha in bloco.get("lines", [])
        for span in linha.get("spans", [])
    ]
    return " ".join(partes)


def _estilo_em(page: pymupdf.Page, retangulo: list[float]) -> dict[str, float]:
    """
    Lê tamanho e cor do texto que o PDF tem dentro de um retângulo.

    Não reutiliza `templates.detectar_estilo_em` de propósito: ele reabre o
    arquivo do zero para cada bloco, e aqui a página já está aberta. O que
    importa aqui é só `tamanho` e `cor` — a fonte é escolhida pelo rodapé.

    O span procurado é o de MAIOR área dentro do retângulo, e não o primeiro:
    numa página com logo e cabeçalho, o primeiro span pode ser o do título, e o
    tamanho do parágrafo viria errado.

    Args:
        page: Página do modelo.
        retangulo: `[x0, y0, x1, y1]` da região de interesse.

    Returns:
        dict[str, float]: `{"tamanho": float, "cor": "#RRGGBB"}`. As chaves
        ausentes quando não há texto na região.
    """
    regiao = pymupdf.Rect(*retangulo)
    melhor: tuple[float, dict] | None = None

    for bloco in page.get_text("dict")["blocks"]:
        if bloco.get("type") != 0:
            continue
        for linha in bloco.get("lines", []):
            for span in linha.get("spans", []):
                bbox = span.get("bbox")
                if not bbox or not pymupdf.Rect(bbox).intersects(regiao):
                    continue
                area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
                if melhor is None or area > melhor[0]:
                    melhor = (area, span)

    if melhor is None:
        return {}

    span = melhor[1]
    valor = int(span.get("color", 0))
    return {
        "tamanho": round(float(span.get("size", 14.0)), 1),
        "cor": f"#{(valor >> 16) & 0xFF:02X}{(valor >> 8) & 0xFF:02X}{valor & 0xFF:02X}",
    }


def _faixa_livre_horizontal(
    page: pymupdf.Page,
    y0: float,
    y1: float,
) -> tuple[float, float]:
    """
    Acha o maior intervalo horizontal sem arte decorativa numa faixa.

    O EQD é montado de PNGs grandes (a página inteira, as cantoneiras, as
    faixas laterais). A máscara do rodapé é um retângulo branco desenhado por
    cima da página: se ele invadir uma dessas PNGs, apaga a decoração em vez de
    só o texto. Por isso a largura da máscara precisa ser limitada ao vão livre
    entre as artes.

    Uma faixa sem nenhum obstáculo devolve a página inteira.

    Args:
        page: Página do modelo.
        y0: Topo da faixa em pontos.
        y1: Base da faixa em pontos.

    Returns:
        tuple[float, float]: `(x0, x1)` do maior vão livre.
    """
    largura = page.rect.width
    area_pagina = page.rect.get_area()
    faixa = pymupdf.Rect(0.0, y0, largura, y1)

    obstaculos: list[pymupdf.Rect] = []

    for info in page.get_image_info():
        rect = pymupdf.Rect(info["bbox"])
        if rect.get_area() < AREA_MINIMA_OBSTACULO * area_pagina and rect.intersects(faixa):
            obstaculos.append(rect)

    for desenho in page.get_drawings():
        rect = pymupdf.Rect(desenho["rect"])
        if rect.get_area() < AREA_MINIMA_OBSTACULO * area_pagina and rect.intersects(faixa):
            obstaculos.append(rect)

    if not obstaculos:
        return 0.0, largura

    # Junta os obstáculos que se encostam e sobra o maior vão entre eles.
    ordenados = sorted(obstaculos, key=lambda r: (r.x0, r.x1))
    fundidos: list[pymupdf.Rect] = [ordenados[0]]
    for rect in ordenados[1:]:
        if rect.x0 <= fundidos[-1].x1:
            fundidos[-1].x1 = max(fundidos[-1].x1, rect.x1)
        else:
            fundidos.append(rect)

    vaos: list[tuple[float, float]] = []
    if fundidos[0].x0 > 0.0:
        vaos.append((0.0, fundidos[0].x0))
    for anterior, proximo in zip(fundidos, fundidos[1:]):
        vaos.append((anterior.x1, proximo.x0))
    if fundidos[-1].x1 < largura:
        vaos.append((fundidos[-1].x1, largura))

    x0, x1 = max(vaos, key=lambda v: v[1] - v[0])
    return x0, x1


def _paragrafo_do_rodape(
    page: pymupdf.Page,
    palavra: str,
    texto: str,
) -> dict[str, object]:
    """
    Monta um bloco 'paragrafo' do rodapé a partir de uma linha do PDF.

    Três decisões que seem arbitrárias e não são:

    - O tipo é 'paragrafo', e não 'linha'. O bloco 'linha' escreve o texto por
      cima do gabarito sem pintar nada: o placeholder original ("Salvador - BA,
      [Data de emissão]") continua visível atrás do texto novo e os dois se
      amontoam na mesma linha. Só o 'paragrafo' pinta o retângulo de branco
      antes de escrever (ver `_renderizar_bloco_paragrafo`, passo 1).

    - A máscara ocupa todo o vão livre entre as artes decorativas, e não só a
      largura da linha medida. O texto substituto é mais comprido que o
      placeholder — "Salvador - BA, 30 de setembro de 2026" é 23 pt mais largo
      que "Salvador - BA, [Data de emissão]" — e com a caixa colada na medição
      ele quebra em duas linhas e não cabe, o que faz a geração levantar
      ValueError. Alargar até a decoração, e não até a margem da página, apaga
      o texto sem apagar a arte.

    - A caixa comporta duas linhas, pela mesma razão: com uma só, um nome de
      coordenador mais longo faz a geração falhar em vez de quebrar a linha.

    Args:
        page: Página do modelo.
        palavra: Palavra que identifica a linha no PDF.
        texto: Texto do bloco, com placeholders entre chaves.

    Returns:
        dict[str, object]: Bloco no schema v2.
    """
    linhas = [
        linha
        for bloco in page.get_text("dict")["blocks"]
        if bloco.get("type") == 0
        for linha in bloco.get("lines", [])
        if palavra in " ".join(
            span.get("text", "") for span in linha.get("spans", [])
        )
    ]

    if not linhas:
        raise SystemExit(
            f"Não localizei a linha '{palavra}' no PDF.\n"
            f"  Ajuste PALAVRA_LOCAL_DATA/PALAVRA_COORDENADOR no início do script."
        )

    bbox = _uniao([linha["bbox"] for linha in linhas])

    # O estilo é medido na caixa apertada da linha original: a caixa larga da
    # máscara passa por outras artes, e o span de maior área nela não seria
    # necessariamente o texto do rodapé.
    estilo = _estilo_em(page, _com_margem(bbox, 2.0))
    tamanho = float(estilo.get("tamanho", 14.0))

    topo = max(0.0, bbox[1] - MARGEM)
    altura = tamanho * FATOR_ALTURA_LINHA * LINHAS_RODAPE
    base = topo + altura + MARGEM

    x0, x1 = _faixa_livre_horizontal(page, topo, base)

    return {
        "tipo": "paragrafo",
        "retangulo": [
            round(x0 + GAP_ENTRE_ARTES, 1),
            round(topo, 1),
            round(max(x0 + GAP_ENTRE_ARTES, x1 - GAP_ENTRE_ARTES), 1),
            round(base, 1),
        ],
        "texto": texto,
        "fonte": FONTE_RODAPE,
        "tamanho": tamanho,
        "cor": estilo.get("cor", "#000000"),
        "alinhamento": "center",
        "espacamento_linhas": 1.3,
    }


def main() -> int:
    """
    Mede o PDF do EQD e grava o JSON de metadados do modelo.

    Returns:
        int: Código de saída (0 = sucesso).
    """
    if not PDF_ORIGEM.exists():
        raise SystemExit(f"Não encontrei: {PDF_ORIGEM}")

    doc = pymupdf.open(str(PDF_ORIGEM))
    page = doc[0]
    largura, altura = page.rect.width, page.rect.height

    print(f"Página: {largura:.1f} x {altura:.1f} pt")
    print()

    retangulo_corpo = _retangulo_do_paragrafo(page)
    estilo_corpo = _estilo_em(page, retangulo_corpo)
    if not estilo_corpo:
        raise SystemExit("Não há texto dentro do retângulo medido do parágrafo.")

    local_data = _paragrafo_do_rodape(page, PALAVRA_LOCAL_DATA, TEXTO_LOCAL_DATA)
    coordenador = _paragrafo_do_rodape(page, PALAVRA_COORDENADOR, TEXTO_COORDENADOR)

    corpo = {
        "tipo": "paragrafo",
        "retangulo": retangulo_corpo,
        "texto": TEXTO_CORPO,
        "fonte": FONTE_RODAPE,
        "tamanho": estilo_corpo["tamanho"],
        "cor": estilo_corpo["cor"],
        "alinhamento": "justify",
        "espacamento_linhas": 1.3,
    }

    json_v2: dict[str, object] = {
        "versao": 2,
        "blocos": {
            "corpo": corpo,
            "local_data": local_data,
            "coordenador": coordenador,
        },
    }

    # `dpi_aproximado` não é medido aqui: o gerador o usa na rasterização e o
    # valor anterior (quando existe) é mais fiel do que o DPI das imagens.
    if JSON_DESTINO.exists():
        try:
            anterior = json.loads(JSON_DESTINO.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            anterior = {}
        if anterior.get("dpi_aproximado"):
            json_v2["dpi_aproximado"] = anterior["dpi_aproximado"]

    # Backup antes de sobrescrever: uma calibração é ajustada à mão depois, e
    # perder a versão anterior significa perder o trabalho de ajuste. Os slots
    # giram em vez de se sobrescreverem: `.bak` fica com a versão de duas
    # execuções atrás e `.bak2` com a imediatamente anterior.
    if JSON_DESTINO.exists():
        bak = JSON_DESTINO.with_suffix(".json.bak")
        bak2 = JSON_DESTINO.with_suffix(".json.bak2")
        if bak2.exists():
            shutil.copy2(bak2, bak)
        shutil.copy2(JSON_DESTINO, bak2)
        print(f"Backup do JSON anterior: {bak2}")

    JSON_DESTINO.write_text(
        json.dumps(json_v2, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print()
    print(f"JSON salvo em: {JSON_DESTINO}")
    print()
    print(f"  corpo      : rect={retangulo_corpo} "
          f"tamanho={corpo['tamanho']} cor={corpo['cor']}")
    print(f"  local_data : rect={local_data['retangulo']} "
          f"tamanho={local_data['tamanho']} cor={local_data['cor']}")
    print(f"  coordenador: rect={coordenador['retangulo']} "
          f"tamanho={coordenador['tamanho']} cor={coordenador['cor']}")
    print()
    print("Agora rode: python main.py")
    print("Na aba 'Editar Template', selecione 'Certificado eqd.pdf' e confira a prévia.")

    return 0


if __name__ == "__main__":
    sys.exit(main())