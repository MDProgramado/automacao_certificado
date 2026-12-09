"""
marcadores.py
Importação de um certificado em PDF a partir dos marcadores entre colchetes.

A ideia
-------
    Quem desenha o certificado escreve, no próprio PDF, marcadores como
    "[Nome do Participante]" ou "[Data de emissão]". Este módulo:

    1. encontra os marcadores da página 1 (`detectar_marcadores`), com a
       caixa, a fonte, o tamanho, a cor e o parágrafo a que pertencem — um
       marcador quebrado em duas linhas conta como um só;
    2. sugere qual campo cada marcador representa (`sugerir_campo`);
    3. monta o JSON v2 do modelo (`criar_config_por_marcadores`): um bloco
       "paragrafo" com `formato: "html"` por parágrafo que contém marcadores;
    4. na geração (`renderizar_paragrafo_html`), o texto original do
       parágrafo é REMOVIDO por redação (imagens e desenhos de fundo ficam
       intactos) e reescrito com os valores do participante.

Por que `insert_htmlbox` (e não `insert_textbox`)
-------------------------------------------------
    * Estilos inline: o parágrafo original mistura Regular e Bold (o nome da
      palestra, por exemplo). Em HTML isso é só `<b>...</b>`; com
      `insert_textbox` seria preciso quebrar linhas e medir cada trecho à mão.
    * Fontes por arquivo: `@font-face` + `pymupdf.Archive` usam o `.ttf`/
      `.otf` da pasta `fontes/` para o regular e para o negrito.
    * Caber no espaço: `scale_low` reduz o bloco inteiro proporcionalmente
      até caber, com um piso (padrão 70%). Abaixo do piso, nada é escrito e
      o gerador levanta um erro claro.
    Custo conhecido: com fontes TrueType embutidas, alguns visualizadores
    extraem os espaços como U+00A0 (espaço sem quebra). O visual é idêntico;
    só a cópia de texto do PDF muda.

Fontes
------
    Os PDFs trazem as fontes em SUBCONJUNTO (só os glifos usados), que não
    servem para escrever um nome novo. Por isso a fonte é procurada pelo nome
    (ex.: "Nourd-Regular") na pasta `fontes/` da pasta de dados do usuário e
    nas fontes do sistema. Sem arquivo, usa-se uma substituta embutida
    (Helvetica para sans-serif, Times para serifadas) e `resolver_fontes`
    devolve um aviso para a interface mostrar.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pymupdf

from .caminhos import dados_usuario

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------

# Campos que um marcador pode representar: chave -> (rótulo na interface,
# texto que entra no lugar do marcador). `None` = ignorar (o texto do
# marcador continua no certificado como está).
CAMPOS_MARCADOR: dict[str, tuple[str, str | None]] = {
    "nome": ("Nome do participante", "{nome}"),
    "palestra": ("Palestra", "{palestra}"),
    "data_evento": ("Data do evento", "{data_evento}"),
    "carga_horaria": ("Carga horária", "{carga_horaria}"),
    "data_emissao": ("Data de emissão", "{data_emissao}"),
    "coordenador": ("Coordenador(a)", "{coordenador}"),
    "cargo_coordenador": ("Cargo do(a) coordenador(a)", "{cargo_coordenador}"),
    "coordenador_e_cargo": ("Coordenador(a) e cargo", "{coordenador_e_cargo}"),
    "cidade": ("Cidade", "{cidade}"),
    "projeto": ("Projeto", "{projeto}"),
    "ignorar": ("Ignorar (manter o texto)", None),
}

# Piso padrão da redução automática da fonte (70% do tamanho original).
ESCALA_MINIMA_PADRAO = 0.7

# Marcador: texto entre colchetes, sem colchetes aninhados.
_REGEX_MARCADOR = re.compile(r"\[([^\[\]]{1,200})\]")

# Prefixo de subconjunto de fonte embutida ("AAAAAA+Nourd-Regular").
_REGEX_SUBSET = re.compile(r"^[A-Z]{6}\+")

# Bits de `span["flags"]` no PyMuPDF.
_FLAG_ITALICO = 2
_FLAG_SERIFADA = 4
_FLAG_NEGRITO = 16

# As 14 fontes-padrão do PDF (e os nomes internos do PyMuPDF): o MuPDF já as
# tem embutidas, então não precisam de arquivo nem geram aviso.
_FONTES_PADRAO_PDF = {
    "helvetica": ("sans-serif", "Helvetica"),
    "arial": ("sans-serif", "Helvetica"),
    "times": ("serif", "Times"),
    "courier": ("monospace", "Courier"),
    "helv": ("sans-serif", "Helvetica"),
    "tiro": ("serif", "Times"),
    "cour": ("monospace", "Courier"),
}

# Extensões de arquivo de fonte aceitas.
_EXTENSOES_FONTE = (".ttf", ".otf", ".ttc")

# Palavras que indicam peso negrito no nome da fonte.
_PESOS_NEGRITO = ("bold", "heavy", "black", "semibold", "demibold", "extrabold", "negrito")

# Palavras que indicam fonte serifada no nome (para escolher a substituta).
_INDICIOS_SERIFA = (
    "times", "roman", "garamond", "georgia", "minion", "baskerville",
    "cambria", "palatino", "bookman", "caslon", "didot", "bodoni", "merriweather",
    "playfair", "lora", "tiro",
)

# Regras de sugestão: (campo, palavras que TODAS precisam aparecer).
# A ordem importa: a primeira regra que casa vence.
_REGRAS_SUGESTAO: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("coordenador_e_cargo", ("coordenador", "cargo")),
    ("coordenador_e_cargo", ("responsavel", "cargo")),
    ("data_emissao", ("emissao",)),
    ("data_emissao", ("data", "certificado")),
    ("data_emissao", ("hoje",)),
    ("carga_horaria", ("carga",)),
    ("carga_horaria", ("horas",)),
    ("carga_horaria", ("horaria",)),
    ("data_evento", ("data",)),
    ("cargo_coordenador", ("cargo",)),
    ("coordenador", ("coordenador",)),
    ("coordenador", ("coordenadora",)),
    ("coordenador", ("responsavel",)),
    ("coordenador", ("organizador",)),
    ("palestra", ("palestra",)),
    ("palestra", ("mesa",)),
    ("palestra", ("tema",)),
    ("palestra", ("titulo",)),
    ("palestra", ("curso",)),
    ("palestra", ("oficina",)),
    ("palestra", ("minicurso",)),
    ("palestra", ("atividade",)),
    ("palestra", ("workshop",)),
    ("cidade", ("cidade",)),
    ("cidade", ("local",)),
    ("cidade", ("municipio",)),
    ("projeto", ("projeto",)),
    ("projeto", ("evento",)),
    ("projeto", ("programa",)),
    ("nome", ("nome",)),
    ("nome", ("participante",)),
    ("nome", ("aluno",)),
    ("nome", ("aluna",)),
    ("nome", ("inscrito",)),
)


# ---------------------------------------------------------------------------
# Estruturas
# ---------------------------------------------------------------------------
@dataclass
class SpanInfo:
    """Um trecho de texto com estilo uniforme, como o PyMuPDF o descreve."""

    texto: str
    fonte: str
    tamanho: float
    cor: str
    negrito: bool
    italico: bool
    serifada: bool
    bbox: tuple[float, float, float, float]


@dataclass
class LinhaInfo:
    """Uma linha de texto da página, com os caracteres e seus estilos."""

    bbox: tuple[float, float, float, float]
    linha_base: float
    spans: list[SpanInfo]
    # (caractere, caixa, índice do span em `spans`)
    caracteres: list[tuple[str, tuple[float, float, float, float], int]]

    @property
    def texto(self) -> str:
        return "".join(c for c, _, _ in self.caracteres)


@dataclass
class Paragrafo:
    """
    Linhas consecutivas com o mesmo estilo-base e espaçamento regular.

    Atributos:
        indice: Posição do parágrafo na página (ordem de leitura).
        linhas: Linhas, de cima para baixo.
        bbox: União das caixas das linhas.
        alinhamento: "left", "center", "right" ou "justify" (detectado).
        fonte: Fonte predominante (sem o prefixo de subconjunto).
        fonte_negrito: Fonte dos trechos em negrito, se houver.
        tamanho: Tamanho predominante, em pontos.
        cor: Cor predominante, "#RRGGBB".
        passo: Distância entre linhas de base consecutivas, em pontos.
        texto: Texto do parágrafo, com as linhas unidas por espaço.
    """

    indice: int
    linhas: list[LinhaInfo]
    bbox: tuple[float, float, float, float]
    alinhamento: str
    fonte: str
    fonte_negrito: str | None
    tamanho: float
    cor: str
    passo: float
    serifada: bool
    texto: str
    # Para cada posição de `texto`: (linha, caractere) ou None (espaço de junção).
    mapa: list[tuple[int, int] | None] = field(default_factory=list, repr=False)


@dataclass
class Marcador:
    """
    Um marcador "[...]" encontrado no PDF.

    Atributos:
        indice: Posição do marcador na página (ordem de leitura).
        texto: Conteúdo entre colchetes, com espaços normalizados.
        bruto: O marcador como aparece, com colchetes ("[Nome do ...]").
        retangulos: Uma caixa por linha ocupada (dois, se quebrado).
        bbox: União das caixas.
        fonte, tamanho, cor, negrito: Estilo do primeiro caractere.
        paragrafo: Índice do `Paragrafo` que o contém.
        linhas: Índices (dentro do parágrafo) das linhas que ele ocupa.
        sugestao: Campo sugerido (chave de `CAMPOS_MARCADOR`).
    """

    indice: int
    texto: str
    bruto: str
    retangulos: list[tuple[float, float, float, float]]
    bbox: tuple[float, float, float, float]
    fonte: str
    tamanho: float
    cor: str
    negrito: bool
    paragrafo: int
    linhas: list[int]
    sugestao: str
    # Posição [início, fim) no texto do parágrafo.
    inicio: int = field(default=0, repr=False)
    fim: int = field(default=0, repr=False)


@dataclass
class AnaliseModelo:
    """Resultado de `analisar_pdf`: parágrafos e marcadores da página 1."""

    caminho: Path
    largura: float
    altura: float
    paragrafos: list[Paragrafo]
    marcadores: list[Marcador]


@dataclass
class FontesResolvidas:
    """
    Fontes de um parágrafo prontas para o `insert_htmlbox`.

    Atributos:
        css_fontes: Regras `@font-face` (vazio quando só há substitutas).
        familia: Valor de `font-family` a usar.
        arquivo_regular / arquivo_negrito: Arquivos encontrados (ou None).
        archive: `pymupdf.Archive` com as pastas dos arquivos, ou None.
        avisos: Mensagens para a interface ("fonte X não encontrada...").
        substituta: Nome legível da substituta usada, ou "".
    """

    css_fontes: str
    familia: str
    arquivo_regular: Path | None
    arquivo_negrito: Path | None
    archive: Any
    avisos: list[str]
    substituta: str


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _sem_acentos(texto: str) -> str:
    decomposto = unicodedata.normalize("NFD", texto)
    return "".join(c for c in decomposto if unicodedata.category(c) != "Mn")


def _normalizar(texto: str) -> str:
    """Minúsculas, sem acentos, só letras/dígitos separados por espaço."""
    base = _sem_acentos(texto or "").lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", base)).strip()


def _chave_fonte(nome: str) -> str:
    """Chave de comparação de nome de fonte: "Nourd-Regular" -> "nourdregular"."""
    return re.sub(r"[^a-z0-9]", "", _sem_acentos(nome or "").lower())


def nome_fonte_limpo(nome: str) -> str:
    """Remove o prefixo de subconjunto ("AAAAAA+") do nome da fonte."""
    return _REGEX_SUBSET.sub("", (nome or "").strip())


def _cor_hex(cor: Any) -> str:
    if isinstance(cor, (tuple, list)) and len(cor) >= 3:
        r, g, b = (int(max(0.0, min(1.0, float(v))) * 255 + 0.5) for v in cor[:3])
    else:
        valor = int(cor or 0) & 0xFFFFFF
        r, g, b = (valor >> 16) & 0xFF, (valor >> 8) & 0xFF, valor & 0xFF
    return f"#{r:02X}{g:02X}{b:02X}"


def _uniao(caixas: list[tuple[float, float, float, float]]) -> tuple[float, float, float, float]:
    return (
        min(c[0] for c in caixas),
        min(c[1] for c in caixas),
        max(c[2] for c in caixas),
        max(c[3] for c in caixas),
    )


def _eh_negrito(nome_fonte: str, flags: int) -> bool:
    nome = nome_fonte.lower()
    return bool(flags & _FLAG_NEGRITO) or any(peso in nome for peso in _PESOS_NEGRITO)


def _arredondar(caixa: tuple[float, ...] | pymupdf.Rect) -> list[float]:
    return [round(float(v), 2) for v in tuple(caixa)[:4]]


# ---------------------------------------------------------------------------
# Leitura da página
# ---------------------------------------------------------------------------
def _ler_linhas(pagina: pymupdf.Page) -> list[LinhaInfo]:
    """Extrai as linhas de texto (com caracteres) da página, em ordem de leitura."""
    dados = pagina.get_text("rawdict", flags=pymupdf.TEXTFLAGS_TEXT)
    linhas: list[LinhaInfo] = []

    for bloco in dados.get("blocks", []):
        if bloco.get("type") != 0:
            continue
        for linha in bloco.get("lines", []):
            spans: list[SpanInfo] = []
            caracteres: list[tuple[str, tuple[float, float, float, float], int]] = []
            base = None
            for span in linha.get("spans", []):
                chars = span.get("chars", [])
                texto = "".join(ch.get("c", "") for ch in chars)
                if not texto:
                    continue
                fonte = nome_fonte_limpo(span.get("font", ""))
                flags = int(span.get("flags", 0))
                spans.append(
                    SpanInfo(
                        texto=texto,
                        fonte=fonte,
                        tamanho=float(span.get("size", 0.0)),
                        cor=_cor_hex(span.get("color", 0)),
                        negrito=_eh_negrito(fonte, flags),
                        italico=bool(flags & _FLAG_ITALICO) or "italic" in fonte.lower(),
                        serifada=bool(flags & _FLAG_SERIFADA),
                        bbox=tuple(span.get("bbox", (0, 0, 0, 0))),
                    )
                )
                if base is None:
                    base = float(span.get("origin", (0, 0))[1])
                for ch in chars:
                    caracteres.append((ch.get("c", ""), tuple(ch.get("bbox", (0, 0, 0, 0))), len(spans) - 1))
            if not spans or not "".join(s.texto for s in spans).strip():
                continue
            linhas.append(
                LinhaInfo(
                    bbox=tuple(linha.get("bbox", (0, 0, 0, 0))),
                    linha_base=base if base is not None else float(linha["bbox"][3]),
                    spans=spans,
                    caracteres=caracteres,
                )
            )

    linhas.sort(key=lambda ln: (round(ln.bbox[1], 0), ln.bbox[0]))
    return linhas


def _estilo_dominante(linhas: list[LinhaInfo]) -> tuple[str, float, str, bool]:
    """(fonte, tamanho, cor, serifada) com mais caracteres nas linhas dadas."""
    contagem: Counter[tuple[str, float, str, bool]] = Counter()
    for linha in linhas:
        for span in linha.spans:
            contagem[(span.fonte, round(span.tamanho, 2), span.cor, span.serifada)] += len(span.texto.strip())
    if not contagem:
        return ("", 12.0, "#000000", False)
    return contagem.most_common(1)[0][0]


def _pertence(paragrafo: list[LinhaInfo], linha: LinhaInfo) -> bool:
    """Diz se `linha` continua o parágrafo cujas linhas são `paragrafo`."""
    _, tamanho, cor, _ = _estilo_dominante(paragrafo)
    _, tamanho_l, cor_l, _ = _estilo_dominante([linha])
    if abs(tamanho - tamanho_l) > max(0.6, 0.05 * tamanho) or cor != cor_l:
        return False

    ultima = paragrafo[-1]
    folga = linha.bbox[1] - ultima.bbox[3]
    if folga < -0.25 * tamanho or folga > 0.75 * tamanho:
        return False

    x0, _, x1, _ = _uniao([ln.bbox for ln in paragrafo])
    if min(x1, linha.bbox[2]) - max(x0, linha.bbox[0]) <= 0:
        return False

    if len(paragrafo) >= 2:
        passo = paragrafo[-1].linha_base - paragrafo[-2].linha_base
        if abs((linha.linha_base - ultima.linha_base) - passo) > 0.25 * tamanho:
            return False
    return True


def _detectar_alinhamento(linhas: list[LinhaInfo], largura_pagina: float, tamanho: float) -> str:
    tol = max(2.0, 0.15 * tamanho)
    esquerdas = [ln.bbox[0] for ln in linhas]
    direitas = [ln.bbox[2] for ln in linhas]
    centros = [(ln.bbox[0] + ln.bbox[2]) / 2 for ln in linhas]

    if len(linhas) == 1:
        if abs(centros[0] - largura_pagina / 2) <= 0.03 * largura_pagina:
            return "center"
        if direitas[0] >= largura_pagina * 0.85 and esquerdas[0] > largura_pagina * 0.5:
            return "right"
        return "left"

    def iguais(valores: list[float]) -> bool:
        return max(valores) - min(valores) <= tol

    if iguais(esquerdas) and iguais(direitas[:-1]):
        return "justify"
    if iguais(centros):
        return "center"
    if iguais(esquerdas):
        return "left"
    if iguais(direitas):
        return "right"
    return "center" if abs(sum(centros) / len(centros) - largura_pagina / 2) < 0.05 * largura_pagina else "left"


def _montar_paragrafo(indice: int, linhas: list[LinhaInfo], largura_pagina: float) -> Paragrafo:
    fonte, tamanho, cor, serifada = _estilo_dominante(linhas)

    negritos = Counter(
        span.fonte
        for linha in linhas
        for span in linha.spans
        if span.negrito and span.fonte != fonte and span.texto.strip()
    )
    fonte_negrito = negritos.most_common(1)[0][0] if negritos else None

    if len(linhas) >= 2:
        passos = [b.linha_base - a.linha_base for a, b in zip(linhas, linhas[1:])]
        passo = sum(passos) / len(passos)
    else:
        passo = max(linhas[0].bbox[3] - linhas[0].bbox[1], tamanho * 1.2)

    texto_partes: list[str] = []
    mapa: list[tuple[int, int] | None] = []
    for i, linha in enumerate(linhas):
        if i > 0:
            anterior = texto_partes[-1] if texto_partes else ""
            if not anterior.endswith(" "):
                texto_partes.append(" ")
                mapa.append(None)
        for j, (c, _, _) in enumerate(linha.caracteres):
            texto_partes.append(c)
            mapa.append((i, j))

    return Paragrafo(
        indice=indice,
        linhas=linhas,
        bbox=_uniao([ln.bbox for ln in linhas]),
        alinhamento=_detectar_alinhamento(linhas, largura_pagina, tamanho),
        fonte=fonte,
        fonte_negrito=fonte_negrito,
        tamanho=float(tamanho),
        cor=cor,
        passo=float(passo),
        serifada=serifada,
        texto="".join(texto_partes),
        mapa=mapa,
    )


def _agrupar_paragrafos(linhas: list[LinhaInfo], largura_pagina: float) -> list[Paragrafo]:
    grupos: list[list[LinhaInfo]] = []
    for linha in linhas:
        destino = None
        # Procura, de baixo para cima, um parágrafo aberto que esta linha continua.
        for grupo in reversed(grupos):
            if _pertence(grupo, linha):
                destino = grupo
                break
        if destino is None:
            grupos.append([linha])
        else:
            destino.append(linha)
    return [_montar_paragrafo(i, grupo, largura_pagina) for i, grupo in enumerate(grupos)]


def sugerir_campo(texto_marcador: str) -> str:
    """
    Sugere o campo de um marcador pelas palavras que ele contém.

    Exemplos:
        "Nome do Participante"                    -> "nome"
        "Data de emissão"                         -> "data_emissao"
        "Nome e Cargo do Coordenador do Evento"   -> "coordenador_e_cargo"

    Args:
        texto_marcador: Texto entre os colchetes.

    Returns:
        str: Chave de `CAMPOS_MARCADOR` ("ignorar" quando nada casa).
    """
    palavras = set(_normalizar(texto_marcador).split())
    for campo, exigidas in _REGRAS_SUGESTAO:
        if all(palavra in palavras for palavra in exigidas):
            return campo
    return "ignorar"


def _extrair_marcadores(paragrafos: list[Paragrafo]) -> list[Marcador]:
    marcadores: list[Marcador] = []
    for paragrafo in paragrafos:
        for achado in _REGEX_MARCADOR.finditer(paragrafo.texto):
            posicoes = [p for p in paragrafo.mapa[achado.start(): achado.end()] if p is not None]
            if not posicoes:
                continue
            por_linha: dict[int, list[tuple[float, float, float, float]]] = defaultdict(list)
            for i_linha, i_char in posicoes:
                por_linha[i_linha].append(paragrafo.linhas[i_linha].caracteres[i_char][1])
            retangulos = [_uniao(caixas) for _, caixas in sorted(por_linha.items())]
            i_linha0, i_char0 = posicoes[0]
            linha0 = paragrafo.linhas[i_linha0]
            span0 = linha0.spans[linha0.caracteres[i_char0][2]]
            texto = re.sub(r"\s+", " ", achado.group(1)).strip()
            marcadores.append(
                Marcador(
                    indice=len(marcadores),
                    texto=texto,
                    bruto=f"[{texto}]",
                    retangulos=retangulos,
                    bbox=_uniao(retangulos),
                    fonte=span0.fonte,
                    tamanho=span0.tamanho,
                    cor=span0.cor,
                    negrito=span0.negrito,
                    paragrafo=paragrafo.indice,
                    linhas=sorted(por_linha),
                    sugestao=sugerir_campo(texto),
                    inicio=achado.start(),
                    fim=achado.end(),
                )
            )
    return marcadores


def analisar_pdf(caminho_pdf: str | Path) -> AnaliseModelo:
    """
    Lê a página 1 do PDF e devolve parágrafos e marcadores.

    Args:
        caminho_pdf: PDF do certificado.

    Returns:
        AnaliseModelo: Parágrafos e marcadores encontrados.

    Raises:
        FileNotFoundError: Se o arquivo não existir.
        ValueError: Se o PDF não tiver páginas.
    """
    caminho = Path(caminho_pdf)
    if not caminho.is_file():
        raise FileNotFoundError(f"PDF não encontrado: {caminho}")
    with pymupdf.open(str(caminho)) as documento:
        if documento.page_count == 0:
            raise ValueError(f"O PDF não tem páginas: {caminho.name}")
        pagina = documento.load_page(0)
        largura, altura = pagina.rect.width, pagina.rect.height
        paragrafos = _agrupar_paragrafos(_ler_linhas(pagina), largura)
    return AnaliseModelo(caminho, largura, altura, paragrafos, _extrair_marcadores(paragrafos))


def detectar_marcadores(caminho_pdf: str | Path) -> list[Marcador]:
    """
    Encontra todos os trechos "[...]" da página 1 do PDF.

    Um marcador quebrado em duas linhas ("[Nome do" / "Participante]") é
    devolvido como UM marcador, com um retângulo por linha.

    Args:
        caminho_pdf: PDF do certificado.

    Returns:
        list[Marcador]: Marcadores em ordem de leitura (vazia se não houver).
    """
    return analisar_pdf(caminho_pdf).marcadores


# ---------------------------------------------------------------------------
# Fontes
# ---------------------------------------------------------------------------
_CACHE_INDICE_FONTES: dict[str, tuple[float, dict[str, Path]]] = {}


def _pastas_sistema() -> list[Path]:
    # Import tardio: `templates` importa este módulo.
    from .templates import _pastas_fontes_sistema

    return _pastas_fontes_sistema()


def pasta_fontes_usuario() -> Path:
    """Pasta `fontes/` da pasta de dados do usuário (criada se necessário)."""
    return dados_usuario("fontes")


def _indexar_pasta(pasta: Path, ler_nome_interno: bool) -> dict[str, Path]:
    indice: dict[str, Path] = {}
    if not pasta.is_dir():
        return indice
    try:
        arquivos = sorted(p for p in pasta.rglob("*") if p.suffix.lower() in _EXTENSOES_FONTE)
    except OSError:
        return indice
    for arquivo in arquivos:
        chaves = {_chave_fonte(arquivo.stem)}
        if ler_nome_interno:
            try:
                fonte = pymupdf.Font(fontfile=str(arquivo))
                chaves.add(_chave_fonte(fonte.name))
            except Exception:  # noqa: BLE001 - arquivo de fonte inválido é ignorado
                pass
        for chave in list(chaves):
            chaves.add(re.sub(r"(regular|roman|book|normal)$", "", chave))
        for chave in chaves:
            if chave:
                indice.setdefault(chave, arquivo)
    return indice


def _indice_fontes() -> list[dict[str, Path]]:
    """Índices (usuário primeiro, depois sistema) de chave de nome -> arquivo."""
    indices: list[dict[str, Path]] = []
    pastas = [(pasta_fontes_usuario(), True)] + [(p, False) for p in _pastas_sistema()]
    for pasta, interno in pastas:
        try:
            marca = pasta.stat().st_mtime if pasta.is_dir() else -1.0
        except OSError:
            marca = -1.0
        chave = str(pasta)
        em_cache = _CACHE_INDICE_FONTES.get(chave)
        if em_cache is None or em_cache[0] != marca:
            em_cache = (marca, _indexar_pasta(pasta, interno))
            _CACHE_INDICE_FONTES[chave] = em_cache
        indices.append(em_cache[1])
    return indices


def localizar_arquivo_fonte(nome_fonte: str) -> Path | None:
    """
    Procura o arquivo de uma fonte pelo nome que aparece no PDF.

    Ordem: pasta `fontes/` do usuário (pelo nome do arquivo e pelo nome
    interno da fonte), depois as fontes do sistema (pelo nome do arquivo).
    "Nourd-Regular" casa com "Nourd-Regular.ttf", "NourdRegular.otf" ou
    "Nourd.ttf".

    Args:
        nome_fonte: Nome como no PDF, com ou sem prefixo de subconjunto.

    Returns:
        Path | None: Arquivo encontrado, ou None.
    """
    nome = nome_fonte_limpo(nome_fonte)
    if not nome:
        return None
    if Path(nome).suffix.lower() in _EXTENSOES_FONTE and Path(nome).is_file():
        return Path(nome)
    chave = _chave_fonte(nome)
    candidatas = [chave, re.sub(r"(regular|roman|book|normal)$", "", chave)]
    for indice in _indice_fontes():
        for candidata in candidatas:
            if candidata and candidata in indice:
                return indice[candidata]
    return None


def _generica(nome_fonte: str, serifada: bool) -> tuple[str, str]:
    """(família CSS genérica, nome legível) da substituta para uma fonte."""
    nome = (nome_fonte or "").lower()
    if any(x in nome for x in ("mono", "courier", "consol")) or nome in ("cour",):
        return "monospace", "Courier"
    if nome in ("helv",) or "sans" in nome:
        return "sans-serif", "Helvetica"
    if any(x in nome for x in _INDICIOS_SERIFA):
        return "serif", "Times"
    return ("serif", "Times") if serifada and not nome else ("sans-serif", "Helvetica")


def resolver_fontes(
    fonte: str | None,
    fonte_negrito: str | None = None,
    serifada: bool = False,
) -> FontesResolvidas:
    """
    Decide quais arquivos de fonte (ou qual substituta) o parágrafo usa.

    Args:
        fonte: Nome da fonte regular, como no PDF ("Nourd-Regular"), ou um
            nome interno do PyMuPDF ("helv", "tiro").
        fonte_negrito: Nome da fonte dos trechos em negrito, se houver.
        serifada: Dica do PDF, usada só quando o nome não diz nada.

    Returns:
        FontesResolvidas: CSS de fontes, família e avisos para a interface.
    """
    nome = nome_fonte_limpo(fonte or "")
    generica, nome_generica = _generica(nome, serifada)
    avisos: list[str] = []

    familia_padrao = re.split(r"[-,]", nome.lower(), maxsplit=1)[0] if nome else ""
    if familia_padrao in _FONTES_PADRAO_PDF and not localizar_arquivo_fonte(nome):
        generica, nome_generica = _FONTES_PADRAO_PDF[familia_padrao]
        return FontesResolvidas("", generica, None, None, None, [], "")

    arquivo = localizar_arquivo_fonte(nome) if nome else None
    if arquivo is None:
        if nome:
            avisos.append(
                f"Fonte '{nome}' não encontrada em {pasta_fontes_usuario()} nem nas fontes do "
                f"sistema: usando a substituta {nome_generica}. Para usar a fonte original, "
                f"copie o arquivo .ttf/.otf de '{nome}'"
                + (f" e de '{fonte_negrito}'" if fonte_negrito else "")
                + " para a pasta de fontes."
            )
        return FontesResolvidas("", generica, None, None, None, avisos, nome_generica if nome else "")

    arquivo_negrito = None
    if fonte_negrito:
        arquivo_negrito = localizar_arquivo_fonte(fonte_negrito)
        if arquivo_negrito is None:
            avisos.append(
                f"Fonte negrito '{nome_fonte_limpo(fonte_negrito)}' não encontrada: os trechos "
                f"em negrito sairão com '{arquivo.name}'. Copie o arquivo para {pasta_fontes_usuario()}."
            )

    archive = pymupdf.Archive()
    pastas_adicionadas: set[str] = set()
    for item in (arquivo, arquivo_negrito):
        if item is not None and str(item.parent) not in pastas_adicionadas:
            archive.add(str(item.parent))
            pastas_adicionadas.add(str(item.parent))

    css = f'@font-face {{font-family: fcert; src: url("{arquivo.name}");}}\n'
    if arquivo_negrito is not None:
        css += f'@font-face {{font-family: fcert; font-weight: bold; src: url("{arquivo_negrito.name}");}}\n'
    return FontesResolvidas(css, f"fcert, {generica}", arquivo, arquivo_negrito, archive, avisos, "")


# ---------------------------------------------------------------------------
# Configuração (JSON v2) a partir dos marcadores
# ---------------------------------------------------------------------------
def _runs_do_paragrafo(paragrafo: Paragrafo, trocas: list[tuple[int, int, str]]) -> str:
    """
    Converte o parágrafo em HTML com `<b>`/`<i>` e os marcadores trocados.

    Args:
        paragrafo: Parágrafo analisado.
        trocas: `(início, fim, texto_novo)` no texto do parágrafo; o texto
            novo é um placeholder `{campo}` e entra sem escape.

    Returns:
        str: HTML do parágrafo (literais escapados, `{`/`}` dobrados).
    """
    estilos: list[tuple[bool, bool]] = []
    for posicao in paragrafo.mapa:
        if posicao is None:
            # Espaço de junção entre linhas: sem estilo, para não esticar
            # um negrito do fim da linha até o começo da seguinte.
            estilos.append((False, False))
            continue
        i_linha, i_char = posicao
        linha = paragrafo.linhas[i_linha]
        span = linha.spans[linha.caracteres[i_char][2]]
        estilo = (span.negrito and span.fonte != paragrafo.fonte, span.italico)
        estilos.append(estilo)

    pedacos: list[tuple[str, tuple[bool, bool], bool]] = []  # (texto, estilo, é_placeholder)
    posicao = 0
    for inicio, fim, novo in sorted(trocas):
        for k in range(posicao, inicio):
            pedacos.append((paragrafo.texto[k], estilos[k], False))
        pedacos.append((novo, estilos[inicio], True))
        posicao = fim
    for k in range(posicao, len(paragrafo.texto)):
        pedacos.append((paragrafo.texto[k], estilos[k], False))

    saida: list[str] = []
    atual: tuple[bool, bool] = (False, False)

    def abrir(estilo: tuple[bool, bool]) -> str:
        return ("<b>" if estilo[0] else "") + ("<i>" if estilo[1] else "")

    def fechar(estilo: tuple[bool, bool]) -> str:
        return ("</i>" if estilo[1] else "") + ("</b>" if estilo[0] else "")

    for texto, estilo, placeholder in pedacos:
        if estilo != atual:
            saida.append(fechar(atual))
            saida.append(abrir(estilo))
            atual = estilo
        if placeholder:
            saida.append(texto)
        else:
            saida.append(html.escape(texto, quote=False).replace("{", "{{").replace("}", "}}"))
    saida.append(fechar(atual))
    return re.sub(r"\s+", " ", "".join(saida)).strip()


def _proximo_texto_abaixo(analise: AnaliseModelo, paragrafo: Paragrafo) -> float:
    x0, _, x1, y1 = paragrafo.bbox
    limites = [
        outro.bbox[1]
        for outro in analise.paragrafos
        if outro.indice != paragrafo.indice
        and outro.bbox[1] >= y1 - 0.5
        and min(x1, outro.bbox[2]) - max(x0, outro.bbox[0]) > 0
    ]
    return min(limites) if limites else analise.altura


def _retangulo_bloco(analise: AnaliseModelo, paragrafo: Paragrafo) -> list[float]:
    x0, y0, x1, y1 = paragrafo.bbox
    largura_pagina = analise.largura
    margem = 0.05 * largura_pagina

    # Meia-largura do parágrafo mais largo de várias linhas: é a "coluna" do
    # texto corrido, e dá às linhas soltas espaço para crescer sem invadir a arte.
    larguras = [p.bbox[2] - p.bbox[0] for p in analise.paragrafos if len(p.linhas) > 1]
    coluna = max(larguras) if larguras else (x1 - x0) * 1.5

    if paragrafo.alinhamento == "center":
        centro = (x0 + x1) / 2
        meia = max(centro - x0, x1 - centro)
        if len(paragrafo.linhas) == 1:
            meia = max(meia, coluna / 2)
        meia = min(meia, centro - margem, largura_pagina - margem - centro) if meia > (x1 - x0) / 2 else meia
        x0, x1 = centro - meia, centro + meia
    elif len(paragrafo.linhas) == 1 and paragrafo.alinhamento == "left":
        x1 = max(x1, min(x0 + coluna, largura_pagina - margem))
    elif len(paragrafo.linhas) == 1 and paragrafo.alinhamento == "right":
        x0 = min(x0, max(x1 - coluna, margem))

    if len(paragrafo.linhas) == 1:
        altura = paragrafo.passo * 1.05
    else:
        folga = _proximo_texto_abaixo(analise, paragrafo) - y1 - 0.3 * paragrafo.tamanho
        altura = len(paragrafo.linhas) * paragrafo.passo + max(0.0, min(paragrafo.passo, folga))
    return _arredondar((x0, y0, x1, y0 + altura))


def criar_config_por_marcadores(
    caminho_pdf: str | Path,
    mapeamento: dict[int, str] | None = None,
    escala_minima: float = ESCALA_MINIMA_PADRAO,
    analise: AnaliseModelo | None = None,
) -> dict[str, Any]:
    """
    Monta o JSON v2 do modelo a partir dos marcadores do PDF.

    Cada parágrafo com pelo menos um marcador mapeado vira um bloco
    "paragrafo" com `formato: "html"`. Marcadores "ignorar" continuam como
    texto no certificado.

    Args:
        caminho_pdf: PDF do certificado.
        mapeamento: `{índice do marcador: campo}`. Ausentes = sugestão.
        escala_minima: Piso da redução automática da fonte (0 < x <= 1).
        analise: Análise já feita (evita reler o PDF).

    Returns:
        dict: Configuração `{"versao": 2, "blocos": {...}, "origem": ...}`.
    """
    analise = analise or analisar_pdf(caminho_pdf)
    mapeamento = mapeamento or {}

    por_paragrafo: dict[int, list[Marcador]] = defaultdict(list)
    for marcador in analise.marcadores:
        por_paragrafo[marcador.paragrafo].append(marcador)

    blocos: dict[str, dict[str, Any]] = {}
    nomes_usados: Counter[str] = Counter()
    for paragrafo in analise.paragrafos:
        marcadores = por_paragrafo.get(paragrafo.indice, [])
        trocas: list[tuple[int, int, str]] = []
        campos: list[str] = []
        for marcador in marcadores:
            campo = mapeamento.get(marcador.indice, marcador.sugestao)
            placeholder = CAMPOS_MARCADOR.get(campo, (None, None))[1]
            if placeholder is None:
                continue
            trocas.append((marcador.inicio, marcador.fim, placeholder))
            campos.append(campo)
        if not trocas:
            continue

        base = campos[0] if len(campos) == 1 else "paragrafo"
        nomes_usados[base] += 1
        nome_bloco = base if nomes_usados[base] == 1 else f"{base}_{nomes_usados[base]}"

        bloco: dict[str, Any] = {
            "tipo": "paragrafo",
            "formato": "html",
            "retangulo": _retangulo_bloco(analise, paragrafo),
            "texto": _runs_do_paragrafo(paragrafo, trocas),
            "fonte": paragrafo.fonte,
            "tamanho": round(paragrafo.tamanho, 2),
            "cor": paragrafo.cor,
            "alinhamento": paragrafo.alinhamento,
            "espacamento_linhas": round(paragrafo.passo / paragrafo.tamanho, 4),
            "linha_base": round(paragrafo.linhas[0].linha_base, 2),
            "areas_remocao": [_arredondar(linha.bbox) for linha in paragrafo.linhas],
        }
        # O piso só vai para o bloco quando difere do padrão: assim o piso
        # escolhido na geração (ConfiguracaoGeracao.escala_minima_fonte) vale.
        if abs(float(escala_minima) - ESCALA_MINIMA_PADRAO) > 1e-9:
            bloco["escala_minima"] = float(escala_minima)
        if paragrafo.fonte_negrito:
            bloco["fonte_negrito"] = paragrafo.fonte_negrito
        if paragrafo.serifada:
            bloco["serifada"] = True
        blocos[nome_bloco] = bloco

    return {
        "versao": 2,
        "origem": "marcadores",
        "blocos": blocos,
        "marcadores": {
            str(m.indice): {"texto": m.bruto, "campo": mapeamento.get(m.indice, m.sugestao)}
            for m in analise.marcadores
        },
    }


# ---------------------------------------------------------------------------
# Renderização na geração
# ---------------------------------------------------------------------------
_CACHE_DESLOCAMENTO: dict[str, float] = {}


def _css_bloco(fontes: FontesResolvidas, bloco: dict[str, Any]) -> str:
    tamanho = float(bloco.get("tamanho", 14.0))
    altura_linha = tamanho * float(bloco.get("espacamento_linhas", 1.2))
    alinhamento = bloco.get("alinhamento", "left")
    if alinhamento not in ("left", "center", "right", "justify"):
        alinhamento = "left"
    cor = bloco.get("cor") or "#000000"
    return (
        fontes.css_fontes
        + "* {margin: 0; padding: 0;}\n"
        + f"body {{font-family: {fontes.familia}; font-size: {tamanho:.2f}px; "
        f"line-height: {altura_linha:.2f}px; color: {cor}; text-align: {alinhamento};}}\n"
    )


def _deslocamento_linha_base(css: str, archive: Any) -> float:
    """Distância entre o topo da caixa e a 1ª linha de base, medida uma vez por CSS."""
    if css in _CACHE_DESLOCAMENTO:
        return _CACHE_DESLOCAMENTO[css]
    documento = pymupdf.open()
    try:
        pagina = documento.new_page(width=2000, height=600)
        pagina.insert_htmlbox(pymupdf.Rect(0, 0, 2000, 600), "Hg", css=css, archive=archive)
        valor = 0.0
        for bloco in pagina.get_text("dict").get("blocks", []):
            for linha in bloco.get("lines", []):
                for span in linha.get("spans", []):
                    valor = float(span["origin"][1])
                    break
                break
            break
    finally:
        documento.close()
    _CACHE_DESLOCAMENTO[css] = valor
    return valor


def _formatar_html(texto: str, contexto: dict[str, str]) -> str:
    seguro: defaultdict[str, str] = defaultdict(str)
    for chave, valor in contexto.items():
        seguro[chave] = html.escape(str(valor), quote=False)
    try:
        return texto.format_map(seguro)
    except (ValueError, KeyError, IndexError):
        return texto


# Fração central (em altura) da caixa de uma linha usada na redação.
FRACAO_MIOLO_LINHA = 0.4


def miolo_da_linha(area: Any) -> list[float] | None:
    """
    Faixa central, em altura, da caixa de uma linha de texto (para a redação).

    A caixa de uma linha vai do ascendente ao descendente da fonte (~1,35x o
    tamanho). Com a entrelinha comum (~1,2x), ela invade a linha vizinha, e
    o MuPDF remove também os caracteres da vizinha que a caixa cobre em
    parte: uma linha fixa colada ao nome sumiria do certificado. A faixa
    central só alcança os caracteres da própria linha, e basta para
    removê-los inteiros (a redação tira o caractere, não pixels).

    Args:
        area: Caixa `[x0, y0, x1, y1]` da linha, em pontos.

    Returns:
        list[float] | None: A faixa central, ou None se `area` for inválida.
    """
    if not isinstance(area, (list, tuple)) or len(area) < 4:
        return None
    x0, y0, x1, y1 = (float(v) for v in area[:4])
    corte = max(0.0, y1 - y0) * (1.0 - FRACAO_MIOLO_LINHA) / 2.0
    return [x0, y0 + corte, x1, y1 - corte]


def remover_texto(pagina: pymupdf.Page, areas: list[Any]) -> None:
    """
    Remove o TEXTO do template nas áreas dadas, sem cobrir nada.

    Usa redação sem preenchimento: imagens (`PDF_REDACT_IMAGE_NONE`) e
    desenhos vetoriais (`PDF_REDACT_LINE_ART_NONE`) ficam intactos, então um
    fundo colorido ou uma arte por trás do texto continuam aparecendo.

    Args:
        pagina: Página de destino.
        areas: Retângulos `[x0, y0, x1, y1]` em pontos.
    """
    adicionou = False
    for area in areas:
        if not isinstance(area, (list, tuple)) or len(area) < 4:
            continue
        pagina.add_redact_annot(pymupdf.Rect(*area[:4]), fill=False)
        adicionou = True
    if adicionou:
        pagina.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_NONE,
            graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
            text=pymupdf.PDF_REDACT_TEXT_REMOVE,
        )


def renderizar_paragrafo_html(
    pagina: pymupdf.Page,
    nome_bloco: str,
    bloco: dict[str, Any],
    contexto: dict[str, str],
    escala_minima: float | None = None,
) -> float:
    """
    Escreve um bloco "paragrafo" com `formato: "html"`.

    O texto do template já deve ter sido removido (ver `remover_texto`).
    Os valores do contexto são escapados antes de entrar no HTML.

    Args:
        pagina: Página de destino.
        nome_bloco: Nome do bloco (para mensagens).
        bloco: Bloco normalizado.
        contexto: Valores dos placeholders.
        escala_minima: Piso da redução; None = o do bloco (ou 0,7).

    Returns:
        float: Escala usada (1.0 = tamanho original).

    Raises:
        ValueError: Se o texto não couber nem no piso da redução.
    """
    texto = _formatar_html(str(bloco.get("texto", "")), contexto)
    if not re.sub(r"<[^>]+>", "", texto).strip():
        return 1.0

    fontes = resolver_fontes(bloco.get("fonte"), bloco.get("fonte_negrito"), bool(bloco.get("serifada")))
    css = _css_bloco(fontes, bloco)

    x0, y0, x1, y1 = (float(v) for v in bloco.get("retangulo", [0, 0, 100, 50])[:4])
    linha_base = bloco.get("linha_base")
    if linha_base is not None:
        novo_y0 = float(linha_base) - _deslocamento_linha_base(css, fontes.archive)
        y1 += novo_y0 - y0
        y0 = novo_y0

    piso = escala_minima if escala_minima is not None else bloco.get("escala_minima", ESCALA_MINIMA_PADRAO)
    piso = min(1.0, max(0.05, float(piso)))

    folga, escala = pagina.insert_htmlbox(
        pymupdf.Rect(x0, y0, x1, y1),
        f"<body>{texto}</body>",
        css=css,
        archive=fontes.archive,
        scale_low=piso,
    )
    if folga < 0:
        tamanho = float(bloco.get("tamanho", 14.0))
        raise ValueError(
            f"O texto do bloco '{nome_bloco}' não coube no espaço do modelo nem reduzindo a "
            f"fonte até {piso:.0%} ({tamanho * piso:.1f} pt; original {tamanho:.1f} pt). "
            "Abrevie o texto (por exemplo, um nome muito longo) ou diminua o piso "
            "'escala_minima' do bloco."
        )
    return float(escala)
