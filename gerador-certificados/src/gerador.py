"""
gerador.py
Geração dos certificados a partir de um modelo (PDF) + lista de participantes.

Fluxo
-----
    1. Abrir a PRIMEIRA página do PDF modelo com `pymupdf.open`.
     2. Escrever os campos/blocos do modelo com dados do participante.
        - Schema v1 (`modelo.versao == 1`): `modelo.campos`, campos posicionais,
          renderizados com `page.insert_text`.
        - Schema v2 (`modelo.versao == 2`): `modelo.blocos`, onde cada bloco pode
          ser do tipo "linha" (comportamento idêntico ao v1), "paragrafo" (texto
          corrido com placeholders inline, renderizado com `page.insert_textbox`)
          ou "imagem" (assinatura/logotipo, inserido com `page.insert_image`;
          um arquivo ausente é pulado com aviso em stderr, sem falhar o lote).
    3. Salvar em `saida/AAAA-MM-DD_HHMM_<evento>/certificado_<participante>_<palestra>.pdf`
       (uma pasta por execução; dentro dela, mesmo nome = substitui).
    4. (Opcional) concatenar tudo em um PDF único com `unir_em_pdf`.

Decisões de arquitetura
-----------------------
* **PyMuPDF, não reportlab.** O template já é um PDF; abrir e escrever no
  mesmo formato evita rasterizar e re-vetorializar, mantém o texto selecionável
  e não exige nenhum binário externo.

* **Pillow não é usado aqui.** Ele só aparece em `templates.gerar_preview`,
  para a miniatura da interface. Nada neste módulo depende dele — a única
  exceção é o teste manual deste arquivo, que usa o Pillow para fabricar um
  PNG de assinatura sintético.

* **Unidades em PONTOS.** `page.rect`, `page.insert_text`/`insert_textbox` e as
  coordenadas de `modelo.campos`/`modelo.blocos` falam a mesma língua:
  1 pt = 1/72". Um A4 paisagem tem 842 x 595 pt.

* **`y` do JSON (v1/linha) é o TOPO da linha**, não a linha de base. Isso é o
  que uma pessoa espera ao posicionar um texto numa tela. A conversão para
  *baseline* acontece em `_calcular_baseline`, imediatamente antes de escrever.

* **Blocos "paragrafo" (v2)**: o texto antigo do template é REMOVIDO por
  redação (sem retângulo branco: imagens e fundos coloridos ficam intactos).
  Modelos importados por marcadores (`formato: "html"`) são escritos com
  `insert_htmlbox`, que preserva negrito inline e usa a fonte do arquivo em
  `fontes/`; os demais com `insert_textbox`. Nos dois casos, um texto que
  não cabe encolhe até `escala_minima_fonte` (70%) antes de falhar.

* **Fontes internas do PyMuPDF são o padrão.** `helv`/`tiro`/`cour` funcionam
  sem nenhum arquivo instalado. Só caímos para `.ttf`/`.otf` quando o campo
  "fonte" do JSON aponta para um arquivo (ou para um nome lógico resolvido em
  `templates.resolver_fonte`).

Exemplo mínimo (v1)
-------------------
    from src import gerador, templates

    modelo = templates.carregar_modelo("evento_2026")
    config = gerador.ConfiguracaoGeracao(
        data_evento="12 de agosto de 2026",
        local_evento="YouTube",
        carga_horaria_padrao="1h30min",
    )

    resultado = gerador.gerar_certificados(participantes, modelo, config)
    for item in resultado.sucesso:          # pares (participante, caminho)
        print(item.participante.nome, item.caminho)
    print(resultado.pasta, resultado.erros)

    gerador.unir_em_pdf(resultado.caminhos, "saida/certificados.pdf")

Exemplo mínimo (v2)
-------------------
    config = gerador.ConfiguracaoGeracao(
        dados_evento={
            "palestra": "Mesa Redonda de IA",
            "projeto": "Projeto EQD",
            "data_evento": "10 de outubro de 2026",
            "carga_horaria": "4 horas",
            "cidade": "São Paulo",
            "coordenador": "Prof. Ana Lima",
            "cargo_coordenador": "Coordenadora",
        },
    )
"""

from __future__ import annotations

import re
import sys
import unicodedata
import warnings
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

import pymupdf

from .armazenamento import obter_pasta_dados, obter_pasta_fontes, obter_pasta_saida_padrao
from .caminhos import dados_usuario
from . import marcadores
from .dados import Participante
from .trava_pdf import TRAVA_PDF
from .templates import (
    EXTENSOES_FONTE,
    FONTES_INTERNAS_PYMUPDF,
    Modelo,
    _pastas_fontes_sistema,
    detectar_estilo_em,
    resolver_fonte,
)

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------

# Fontes internas do PyMuPDF e suas variantes, na ordem
# (regular, negrito, itálico, negrito+itálico).
#
# `None` significa que a família não possui variantes: são fontes de símbolos
# (Symbol, ZapfDingbats), usadas em contexts que não fazem sentido com peso.
VARIANTES_FONTES_INTERNAS: dict[str, tuple[str, str, str, str] | None] = {
    # Times-Roman
    "tiro": ("tiro", "tibo", "tiit", "tibi"),
    # Helvetica (compatível com Arial)
    "helv": ("helv", "hebo", "heit", "hebi"),
    # Courier
    "cour": ("cour", "cobo", "coit", "cobi"),
    # Símbolos matemáticos
    "symb": None,
    # Símbolos tipográficos (marcadores,-Star)
    "zadb": None,
}

# Sufixos dos arquivos de fonte procurados ao lado do arquivo base quando o
# JSON pede uma variante de uma fonte de arquivo.
SUFIXO_VARIANTE_NEGRITO = "-Bold"
SUFIXO_VARIANTE_ITALICO = "-Italic"
SUFIXO_VARIANTE_AMBAS = "-BoldItalic"

# Altura de ascent usada quando a fonte é malformada e `Font.ascender` volta
# com um valor <= 0. Equivale a ~80% do corpo da fonte, razoável para Times,
# Helvetica e Arial.
ASCENDER_FALLBACK = 0.8

# Caracteres aceitos no slug de um nome de arquivo.
CARACTERES_SLUG = re.compile(r"[^a-z0-9]+")

# Extensão dos certificados gerados.
EXTENSAO_SAIDA = ".pdf"

# Nome do caminho de saída padrão. Quando a configuração usa este valor (e só
# ele), `_resolver_pasta_saida` aponta para a pasta de dados do usuário em vez
# da raiz do projeto — ver `armazenamento.obter_pasta_saida_padrao`.
PASTA_SAIDA_PADRAO = "saida"

# Prefixo do nome do arquivo gerado.
PREFIXO_ARQUIVO = "certificado"

# Campos lidos do participante (atributos de `Participante`).
CAMPOS_DO_PARTICIPANTE = ("nome", "email", "palestra")

# Campos lidos da configuração, com o nome do atributo correspondente.
# Cobre tanto o nome "cru" do campo quanto o nome do atributo.
ALIASES_DA_CONFIGURACAO: dict[str, str] = {
    "titulo": "titulo_evento",
    "titulo_evento": "titulo_evento",
    "evento": "nome_evento",
    "nome_evento": "nome_evento",
    "palestrante": "nome_palestrante",
    "nome_palestrante": "nome_palestrante",
    "data": "data_evento",
    "data_evento": "data_evento",
    "local": "local_evento",
    "local_evento": "local_evento",
    "carga": "carga_horaria_padrao",
    "carga_horaria": "carga_horaria_padrao",
    "carga_horaria_padrao": "carga_horaria_padrao",
}

# Meses em português para formatação de data_emissao.
MESES_PT = (
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)

# Mapeamento de alinhamento textual v2 para constantes do PyMuPDF.
_ALINHAMENTO_PYMUPDF: dict[str, int] = {
    "left":    0,   # TEXT_ALIGN_LEFT
    "center":  1,   # TEXT_ALIGN_CENTER
    "right":   2,   # TEXT_ALIGN_RIGHT
    "justify": 3,   # TEXT_ALIGN_JUSTIFY
}

# Callback de progresso: recebe `(atual, total, nome)`.
ProgressoCallback = Callable[[int, int, str], None]


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------
@dataclass
class ConfiguracaoGeracao:
    """
    Parâmetros da geração de um certificado.

    Os textos fixos (título, evento, palestrante, data, local) alimentam os
    campos de mesmo nome em `modelo.campos`; a tipografia de cada campo vem do
    próprio modelo, não daqui.

    Para o schema v2 (blocos com placeholders inline), use `dados_evento` para
    fornecer todos os valores de substituição. As chaves devem corresponder aos
    placeholders usados nos blocos ({palestra}, {projeto}, {cidade} etc.).
    Chaves ausentes em `dados_evento` resultam em string vazia no texto gerado
    (o placeholder é substituído por "", não levanta KeyError).

    Atributos:
        titulo_evento: Título exibido no topo (campo "titulo", v1).
        nome_evento: Nome do evento (campo "evento", v1).
        nome_palestrante: Nome do palestrante (campo "palestrante", v1).
        data_evento: Data por extenso (campos "data"/"data_evento", v1).
        local_evento: Local/plataforma (campo "local", v1).
        pasta_saida: Pasta onde os PDFs são gravados. Um caminho absoluto é
            respeitado como está; o padrão `"saida/"` resolve para a pasta
            `saida/` da pasta de dados do usuário; qualquer outro caminho
            relativo também é resolvido dentro da pasta de dados.
        carga_horaria_padrao: Carga horária padrão (campo "carga_horaria", v1).
        sobrescrever: Mantido só por compatibilidade, sem efeito. Um arquivo
            de mesmo nome é sempre substituído; o sufixo "_2" só aparece
            quando dois participantes DIFERENTES do mesmo lote geram o mesmo
            nome de arquivo.
        pasta_por_execucao: Em `gerar_certificados` (lote), grava dentro de
            uma subpasta nova `AAAA-MM-DD_HHMM_<evento>/` da pasta de saída.
            Re-executar no mesmo minuto reaproveita a mesma subpasta.
        nome_execucao: Rótulo da subpasta da execução. Vazio = nome da
            palestra (dados_evento), ou nome_evento, ou "certificados".
        escala_minima_fonte: Piso da redução automática da fonte quando um
            texto (um nome longo, por exemplo) não cabe no bloco "paragrafo":
            0.7 = pode encolher até 70% do tamanho original. Abaixo disso a
            geração daquele participante falha com uma mensagem clara.
        dados_evento: Dicionário de valores para substituição de placeholders
            no schema v2. Exemplo: {"palestra": "Mesa Redonda", "cidade": "SP"}.
            Se vazio (padrão), todos os placeholders v2 são substituídos por "".
    """

    titulo_evento: str = "CERTIFICADO"
    nome_evento: str = ""
    nome_palestrante: str = ""
    data_evento: str = ""
    local_evento: str = ""
    pasta_saida: str = f"{PASTA_SAIDA_PADRAO}/"
    carga_horaria_padrao: str = "1h30min"
    sobrescrever: bool = False
    dados_evento: dict[str, str] = field(default_factory=dict)
    pasta_por_execucao: bool = True
    nome_execucao: str = ""
    escala_minima_fonte: float = marcadores.ESCALA_MINIMA_PADRAO


@dataclass(eq=False)
class CertificadoGerado:
    """
    Um certificado gerado: o participante e o PDF que é dele.

    É o vínculo que o envio por e-mail usa para anexar o arquivo certo a
    cada pessoa. Funciona como caminho (`os.PathLike` e `str()`), então
    código antigo que fazia `Path(item)` ou `unir_em_pdf(resultado.sucesso)`
    continua funcionando.

    Atributos:
        participante: Quem recebe o certificado.
        caminho: Caminho absoluto do PDF.
    """

    participante: Participante
    caminho: str

    def __fspath__(self) -> str:
        return self.caminho

    def __str__(self) -> str:
        return self.caminho


@dataclass
class ResultadoGeracao:
    """
    Resumo de uma geração em lote.

    Atributos:
        sucesso: Um `CertificadoGerado` (participante, caminho) por PDF
            gerado sem erro, na ordem de processamento.
        erros: Pares `(nome_do_participante, mensagem)` de quem falhou.
        pasta: Pasta onde o lote foi gravado (a pasta da execução).

    Uma falha em um participante nunca interrompe os demais: quem falhar não
    aparece em `sucesso` e entra em `erros`.
    """

    sucesso: list[CertificadoGerado] = field(default_factory=list)
    erros: list[tuple[str, str]] = field(default_factory=list)
    pasta: str = ""

    @property
    def caminhos(self) -> list[str]:
        """Caminhos dos PDFs gerados, como a antiga `list[str]` de `sucesso`."""
        return [item.caminho for item in self.sucesso]

    @property
    def total(self) -> int:
        """Total de participantes processados (gerados com sucesso + falhas)."""
        return len(self.sucesso) + len(self.erros)

    @property
    def falhas(self) -> int:
        """Quantidade de participantes que falharam."""
        return len(self.erros)


# ---------------------------------------------------------------------------
# Helpers internos
# ---------------------------------------------------------------------------
def _limpar_texto(valor: Any) -> str:
    """Converte qualquer valor em texto sem espaços nas bordas."""
    if valor is None:
        return ""
    return str(valor).strip()


def _normalizar_chave(chave: Any) -> str:
    """
    Normaliza o nome de um campo para comparação.

    Minúsculas, sem acentos e com espaços/hifens virando "_", de forma que
    "Carga Horária", "carga-horaria" e "carga_horaria" caiam na mesma chave.

    Args:
        chave: Nome do campo, vindo do JSON ou do DataFrame.

    Returns:
        str: Chave normalizada.
    """
    base = unicodedata.normalize("NFD", _limpar_texto(chave).lower())
    sem_acento = "".join(c for c in base if unicodedata.category(c) != "Mn")
    return re.sub(r"[\s\-]+", "_", sem_acento)


def _raiz_do_projeto() -> Path:
    """
    Base dos caminhos relativos de saída: a pasta de dados do usuário.

    Nome antigo mantido por compatibilidade. Antes apontava para a raiz do
    projeto via `__file__`, o que num `.exe` cai na pasta temporária do
    PyInstaller. Ver `caminhos.dados_usuario`.

    Returns:
        Path: Caminho absoluto da pasta de dados do usuário.
    """
    return dados_usuario()


def _resolver_pasta_saida(pasta_saida: str | Path) -> Path:
    """
    Resolve a pasta de saída, aplicando o padrão da pasta de dados do usuário.

    Três casos, na ordem:

        1. Caminho absoluto: respeitado como está. É o que permite gerar numa
           pasta escolhida à mão (o smoke test usa isso).
        2. O padrão `"saida"` (com ou sem barra, com ou sem `saida/`):
           resolve para `armazenamento.obter_pasta_saida_padrao()`, que é a
           pasta `saida/` dentro da pasta de dados do usuário. Num `.exe`
           empacotado não existe pasta de escrita ao lado do executável.
        3. Qualquer outro caminho relativo: interpretado a partir da pasta de
           dados do usuário, e não do diretório atual — assim o gerador se
           comporta igual em desenvolvimento e no `.exe`.

    Args:
        pasta_saida: Pasta configurada, relativa ou absoluta.

    Returns:
        Path: Caminho absoluto da pasta de saída.
    """
    texto = _limpar_texto(pasta_saida)
    caminho = Path(texto or PASTA_SAIDA_PADRAO)

    if caminho.is_absolute():
        return caminho

    if caminho.name.lower() == PASTA_SAIDA_PADRAO and len(caminho.parts) == 1:
        return obter_pasta_saida_padrao()

    return _raiz_do_projeto() / caminho


def _slug(texto: str) -> str:
    """
    Converte um texto em um slug seguro para nome de arquivo.

    Minúsculas, sem acentos, espaços e pontuação viram "_", e apenas
    `[a-z0-9_]` sobrevive no resultado.

    Args:
        texto: Texto de origem (nome do participante, nome da palestra).

    Returns:
        str: Slug; string vazia quando o texto não produz nada aproveitável.
    """
    base = unicodedata.normalize("NFD", _limpar_texto(texto).lower())
    sem_acento = "".join(c for c in base if unicodedata.category(c) != "Mn")
    return CARACTERES_SLUG.sub("_", sem_acento).strip("_")


def _cor_para_tupla(cor: Any) -> tuple[float, float, float]:
    """
    Converte a cor de um campo para a tupla `(r, g, b)` que o PyMuPDF espera.

    Aceita "#RRGGBB" (canônico) e tuplas/listas de inteiros 0-255. O resultado
    é normalizado para a faixa 0.0-1.0 exigida pelo PDF.

    Args:
        cor: Cor declarada no campo do modelo.

    Returns:
        tuple[float, float, float]: Componentes no intervalo 0.0-1.0.

    Raises:
        ValueError: Se a cor não for "#RRGGBB" nem uma tripla de inteiros.
    """
    texto = _limpar_texto(cor)

    if re.fullmatch(r"#[0-9a-fA-F]{6}", texto):
        vermelho = int(texto[1:3], 16)
        verde = int(texto[3:5], 16)
        azul = int(texto[5:7], 16)
        return (vermelho / 255.0, verde / 255.0, azul / 255.0)

    if isinstance(cor, (tuple, list)) and len(cor) == 3:
        return tuple(max(0.0, min(1.0, float(canal) / 255.0)) for canal in cor)  # type: ignore[return-value]

    raise ValueError(
        f"Cor inválida: {cor!r}. Use '#RRGGBB' ou uma tripla (r, g, b) de 0 a 255."
    )


def _obter_fonte(fonte: pymupdf.Font | str) -> pymupdf.Font:
    """
    Carrega (com cache) um objeto `pymupdf.Font` a partir do nome de uma fonte.

    O cache importa: `Font()` relê e reconstrói as métricas a cada chamada, e
    um certificado chega a ter meia dúzia de campos.

    Args:
        fonte: Nome de fonte interna do PyMuPDF ou caminho de arquivo.

    Returns:
        pymupdf.Font: Fonte carregada, pronta para medir texto.
    """
    chave = fonte if isinstance(fonte, str) else str(fonte)

    if chave not in _CACHE_FONTES:
        if Path(chave).suffix.lower() in EXTENSOES_FONTE:
            _CACHE_FONTES[chave] = pymupdf.Font(fontfile=chave)
        else:
            _CACHE_FONTES[chave] = pymupdf.Font(chave)

    return _CACHE_FONTES[chave]


# Cache de estilos detectados no PDF original, por (caminho do modelo, bloco).
# Ver `limpar_cache_estilo()`.
_CACHE_ESTILO: dict[tuple[str, str], dict[str, Any]] = {}


# Cache de `pymupdf.Font` por nome, para não reler as métricas a cada campo.
_CACHE_FONTES: dict[str, pymupdf.Font] = {}


def _variante_interna(nome: str, negrito: bool, italico: bool) -> str:
    """
    Escolhe a variante de uma fonte interna do PyMuPDF.

    Args:
        nome: Família da fonte interna ("tiro", "helv", "cour", "symb", "zadb").
        negrito: Se True, pede a variante negrito.
        italico: Se True, pede a variante itálica.

    Returns:
        str: Nome da variante correspondente no PyMuPDF.

    Raises:
        ValueError: Se a família não tiver a variante pedida (caso de `symb`
            e `zadb`, que são fontes de símbolos).
    """
    variantes = VARIANTES_FONTES_INTERNAS.get(nome)

    if variantes is None:
        if negrito or italico:
            estilos = "negrito" if negrito else "itálico"
            raise ValueError(
                f"A fonte interna '{nome}' do PyMuPDF não possui variante {estilos}: "
                "ela é usada para caracteres simbólicos, que não têm peso ou "
                "inclinação. Escolha 'tiro', 'helv' ou 'cour' no campo 'fonte' "
                "do modelo, ou apague 'negrito'/'italico' deste campo."
            )
        return nome

    if not (negrito or italico):
        return variantes[0]
    if negrito and italico:
        return variantes[3]
    return variantes[1] if negrito else variantes[2]


def _caminho_fonte(nome: str, exato: bool) -> Path:
    """
    Resolve o campo "fonte" para um caminho de arquivo de fonte.

    Aceita um caminho (absoluto ou relativo) ou um nome lógico como "arial",
    procurado na pasta de fontes do usuário e depois nas fontes do sistema.

    Args:
        nome: Valor do campo "fonte".
        exato: Quando True, exige que o *nome do arquivo* case exatamente com
            o pedido. Isso é obrigatório ao buscar uma variante, porque uma
            busca por "contido em" devolveria justamente o arquivo negrito
            ("arial" casaria com "arialbd.ttf"), e o pedido era a base.

    Returns:
        Path: Caminho absoluto do arquivo de fonte.

    Raises:
        FileNotFoundError: Se a fonte não for localizada. A mensagem lista os
            caminhos efetivamente percorridos.
    """
    candidato = Path(_limpar_texto(nome))

    # 1) Caminho informado direto.
    if candidato.suffix.lower() in EXTENSOES_FONTE:
        if candidato.is_file():
            return candidato.resolve()
        raise FileNotFoundError(f"Arquivo de fonte não encontrado: {candidato}")

    base = candidato.stem.lower()
    percorridos: list[Path] = []

    # 2) Pasta de fontes do usuário.
    pasta_fontes = obter_pasta_fontes()
    percorridos.append(pasta_fontes)

    # 3) Fontes do sistema.
    percorridos.extend(_pastas_fontes_sistema())

    if not exato:
        # Busca tolerante: aproveita o que o módulo de modelos já resolve.
        return Path(resolver_fonte(nome))

    for pasta in percorridos:
        if not pasta.is_dir():
            continue
        try:
            for arquivo in pasta.rglob("*"):
                if not arquivo.is_file():
                    continue
                if arquivo.suffix.lower() not in EXTENSOES_FONTE:
                    continue
                if arquivo.stem.lower() == base:
                    return arquivo.resolve()
        except (OSError, PermissionError):
            continue

    raise FileNotFoundError(
        f"Fonte '{nome}' não encontrada (busca exata pelo nome do arquivo).\n"
        f"Procurado em: {', '.join(str(p) for p in percorridos)}"
    )


def _variante_de_arquivo(caminho: Path, negrito: bool, italico: bool) -> Path:
    """
    Procura, na mesma pasta da fonte base, o arquivo da variante pedida.

    Usa a convenção de nomes `<base>-Bold`, `<base>-Italic` e
    `<base>-BoldItalic`, que é a usada por Google Fonts, Fontsource e pelos
    repositórios de fontes livres.

    Args:
        caminho: Caminho da fonte base.
        negrito: Se True, pede a variante negrito.
        italico: Se True, pede a variante itálica.

    Returns:
        Path: Caminho absoluto do arquivo da variante.

    Raises:
        FileNotFoundError: Se a variante não existir. A mensagem lista os
            nomes testados, para facilitar o diagnóstico no JSON do modelo.
    """
    if negrito and italico:
        sufixos = [SUFIXO_VARIANTE_AMBAS]
    elif negrito:
        sufixos = [SUFIXO_VARIANTE_NEGRITO]
    else:
        sufixos = [SUFIXO_VARIANTE_ITALICO]

    # A extensão original tem precedência, mas aceitamos a ".ttf" como reserva:
    # é comum uma família ser distribuída com a base em .otf e a variante .ttf.
    extensoes = [caminho.suffix.lower()]
    extensoes += [ext for ext in (".ttf", ".otf") if ext not in extensoes]

    tentados: list[Path] = []
    for sufixo in sufixos:
        for extensao in extensoes:
            candidato = caminho.with_name(f"{caminho.stem}{sufixo}{extensao}")
            tentados.append(candidato)
            if candidato.is_file():
                return candidato.resolve()

    raise FileNotFoundError(
        f"Variante de fonte não encontrada para '{caminho.name}'.\n"
        f"Tentado: {', '.join(t.name for t in tentados)}"
    )


def _resolver_variante_fonte(fonte: str, negrito: bool, italico: bool) -> str:
    """
    Resolve o campo "fonte" de um certificado para um valor utilizável.

    São três os casos, nesta ordem:

        1. **Fonte interna do PyMuPDF** ("helv", "tiro", "cour", "symb",
           "zadb"): devolve a variante correspondente, combinando negrito e
           itálico ("helv" -> "hebi" quando os dois forem True).

        2. **Arquivo de fonte** (`.ttf`/`.otf`/`.ttc`, absoluto, relativo ou
           nome lógico como "arial"): devolve o caminho da variante pedida,
           procurada como `<base>-Bold`, `<base>-Italic` ou
           `<base>-BoldItalic` na mesma pasta da fonte base.

        3. **Sem negrito e sem itálico**: devolve a fonte como está, sem
           procurar nada em disco.

    Args:
        fonte: Valor do campo "fonte" (nome interno ou caminho de arquivo).
        negrito: Se True, pede a variante negrito.
        italico: Se True, pede a variante itálica.

    Returns:
        str: Nome interno do PyMuPDF ou caminho absoluto de um arquivo de fonte.

    Raises:
        ValueError: Se a fonte for interna e não tiver a variante pedida.
        FileNotFoundError: Se o arquivo de fonte, ou sua variante, não existir.
    """
    nome = _limpar_texto(fonte)

    # Sem estilo pedido, não há nada a resolver.
    if not (negrito or italico):
        if not nome:
            return "helv"
        if nome.lower() in FONTES_INTERNAS_PYMUPDF:
            return nome.lower()
        return str(_caminho_fonte(nome, exato=False))

    # 1) Fonte interna do PyMuPDF.
    if nome.lower() in FONTES_INTERNAS_PYMUPDF:
        return _variante_interna(nome.lower(), negrito, italico)

    # 2) Arquivo de fonte. A base precisa ser achada pelo nome exato, senão uma
    #    busca por "contido em" devolveria a própria variante que procuramos.
    if not nome:
        return _variante_interna("helv", negrito, italico)

    base = _caminho_fonte(nome, exato=True)
    return str(_variante_de_arquivo(base, negrito, italico))


def _calcular_baseline(page_or_font: pymupdf.Font | str, y_topo: float, fontsize: float) -> float:
    """
    Converte a coordenada Y do modelo (topo da linha) em Y de linha de base.

    `page.insert_text` posiciona pela linha de base, mas quem preenche o JSON do
    modelo pensa em pixels na tela e posiciona pelo topo do texto. Esta função
    é a ponte entre as duas coisas: sobe do topo até a linha de base, o
    equivalente a "escolher Baseline" numa caixa de texto do InDesign.

    O ascent vem de `pymupdf.Font.ascender`, que é adimensional (medido para
    corpo 1) e precisa ser multiplicado pelo tamanho real da fonte.

    Args:
        page_or_font: Fonte já carregada (`pymupdf.Font`) ou o nome dela, que
            será carregado sob demanda.
        y_topo: Coordenada Y do topo da linha, em pontos.
        fontsize: Tamanho da fonte em pontos.

    Returns:
        float: Y da linha de base, em pontos.
    """
    fonte = page_or_font if isinstance(page_or_font, pymupdf.Font) else _obter_fonte(page_or_font)

    try:
        ascender = float(fonte.ascender)
    except (AttributeError, TypeError, ValueError):
        ascender = 0.0

    if ascender <= 0:
        # Fonte malformada ou arquivo que o MuPDF não conseguiu interpretar.
        warnings.warn(
            f"Ascent inválido ({ascender!r}) para a fonte "
            f"'{fonte.name}'; usando fallback de {ASCENDER_FALLBACK:g}.",
            RuntimeWarning,
            stacklevel=2,
        )
        ascender = ASCENDER_FALLBACK

    return float(y_topo) + ascender * float(fontsize)


def _valor_do_campo(nome_campo: str, participante: Participante, config: ConfiguracaoGeracao) -> str:
    """
    Descobre o texto que deve ser escrito em um campo do modelo.

    A busca acontece nesta ordem:

        1. Atributos do participante (`nome`, `email`, `palestra`);
        2. Atributos da configuração com o mesmo nome;
        3. Alias conhecidos (`data` -> `data_evento`, `carga_horaria` ->
           `carga_horaria_padrao`, `titulo` -> `titulo_evento`...);
        4. Colunas da planilha do participante, comparando o nome normalizado.

    Um campo que não encontra valor em lugar nenhum devolve string vazia — e
    uma string vazia faz o chamador pular a escrita, deixando o template
    intacto naquele ponto.

    Args:
        nome_campo: Chave do campo em `modelo.campos`.
        participante: Participante que recebe o certificado.
        config: Configuração da geração.

    Returns:
        str: Texto do campo, ou string vazia.
    """
    chave = _normalizar_chave(nome_campo)

    if chave in CAMPOS_DO_PARTICIPANTE:
        return _limpar_texto(getattr(participante, chave, ""))

    if chave in ALIASES_DA_CONFIGURACAO:
        return _limpar_texto(getattr(config, ALIASES_DA_CONFIGURACAO[chave], ""))

    # Atributo homônimo na configuração (ex.: campo "data_evento").
    if hasattr(config, chave):
        return _limpar_texto(getattr(config, chave))

    # Coluna com o mesmo nome na planilha original.
    for coluna, valor in (getattr(participante, "dados_brutos", None) or {}).items():
        if _normalizar_chave(coluna) == chave:
            return _limpar_texto(valor)

    return ""


def _data_emissao_hoje() -> str:
    """
    Retorna a data de hoje no formato "DD de MÊS de AAAA" em português.

    Exemplo: "30 de setembro de 2026".

    Returns:
        str: Data formatada.
    """
    hoje = date.today()
    return f"{hoje.day} de {MESES_PT[hoje.month - 1]} de {hoje.year}"


def _montar_contexto(participante: "Participante", config: ConfiguracaoGeracao) -> dict[str, str]:
    """
    Monta o dicionário de substituição de placeholders para um participante.

    Combina, em ordem de prioridade crescente:
        1. Defaults vazios para todas as chaves conhecidas;
        2. `config.dados_evento` (valores fornecidos pela GUI/chamador);
        3. Dados do participante (`nome`, `email`) — sempre têm prioridade;
           a `palestra` da planilha só preenche quando `dados_evento` não
           informa uma.

    A chave `data_emissao` é calculada automaticamente se não vier preenchida
    em `dados_evento` (usa a data de hoje em formato "DD de MÊS de AAAA").

    Chaves ausentes resultam em string vazia — o `.format_map` não levanta
    KeyError mesmo para placeholders não listados.

    Args:
        participante: Participante que recebe o certificado.
        config: Configuração da geração.

    Returns:
        dict[str, str]: Contexto de substituição; toda chave ausente retorna "".
    """
    # Base: defaultdict garante que chaves ausentes retornem "".
    ctx: defaultdict[str, str] = defaultdict(str)

    # Dados do evento (palestra, projeto, cidade, carga_horaria etc.).
    for chave, valor in (config.dados_evento or {}).items():
        ctx[str(chave)] = _limpar_texto(valor)

    # data_emissao automática se não fornecida.
    if not ctx.get("data_emissao"):
        ctx["data_emissao"] = _data_emissao_hoje()

    # Dados do participante têm prioridade máxima.
    ctx["nome"] = _limpar_texto(getattr(participante, "nome", ""))
    ctx["email"] = _limpar_texto(getattr(participante, "email", ""))

    # Palestra: o nome digitado nos dados do evento ("Nome da palestra no
    # certificado") vence, porque é a forma revisada pelo operador. A palestra
    # da linha da planilha só entra quando o evento não informa nenhuma — é o
    # caso de um lote com várias palestras gerado sem filtro.
    if not ctx.get("palestra"):
        ctx["palestra"] = _limpar_texto(getattr(participante, "palestra", ""))

    # Marcador único "[Nome e Cargo do Coordenador]": junta os dois sem
    # deixar um " - " pendurado quando um deles está vazio.
    if not ctx.get("coordenador_e_cargo"):
        ctx["coordenador_e_cargo"] = " - ".join(
            valor for valor in (ctx.get("coordenador", ""), ctx.get("cargo_coordenador", "")) if valor
        )

    return ctx  # type: ignore[return-value]


def _format_seguro(texto: str, contexto: dict[str, str]) -> str:
    """
    Substitui placeholders `{chave}` no texto usando o contexto.

    Usa `str.format_map` com um `defaultdict(str)`, portanto chaves ausentes
    no contexto são substituídas por string vazia em vez de levantar KeyError.

    Args:
        texto: Template com placeholders `{chave}`.
        contexto: Valores de substituição.

    Returns:
        str: Texto com placeholders substituídos.
    """
    base: defaultdict[str, str] = defaultdict(str)
    base.update(contexto)
    try:
        return texto.format_map(base)
    except (ValueError, KeyError):
        # Falha pontual (ex.: chaves literais com { }): devolve o original.
        return texto


# Estilos detectados no PDF original, por bloco do modelo.
#
# A detecção abre e varre o PDF template, o que é caro para um lote de centenas
# de participantes. Como o modelo não muda durante o lote, cada bloco é
# detectado UMA vez e o resultado fica aqui, indexado por
# (caminho do modelo, nome do bloco).
#
# Um lote é um dicionário passageiro criado por `gerar_certificados()` e
# descartado no fim — por isso `gerar_certificado()` aceita `cache_estilo`
# opcional e cria o seu quando called isoladamente.
CacheEstilo = dict[tuple[str, str], dict[str, Any]]


def limpar_cache_estilo() -> None:
    """
    Descarta todos os estilos detectados e mantidos em cache.

    Chame depois de editar ou trocar o PDF de um modelo: o cache guarda o
    estilo do arquivo anterior e a herança passaria a usar valores obsoletos.
    """
    _CACHE_ESTILO.clear()


def _retangulo_de_busca_do_bloco(
    bloco: dict[str, Any],
    largura_pagina: float,
) -> list[float]:
    """
    Monta o retângulo usado para procurar o span que origina o bloco.

    Um parágrafo já tem o seu retângulo. Uma linha tem só uma âncora (x, y) e
    um texto de largura desconhecida, então a busca usa uma caixa em torno da
    âncora, com a altura de uma linha de texto e a largura da página: em
    `center`/`right` o texto cresce para a esquerda, e a largura cheia cobre
    qualquer alinhamento.

    Args:
        bloco: Bloco normalizado (tipo 'paragrafo' ou 'linha').
        largura_pagina: Largura da página do modelo, em pontos.

    Returns:
        list[float]: Retângulo [x0, y0, x1, y1] da região de busca.
    """
    if bloco.get("tipo") == "paragrafo":
        bruto = bloco.get("retangulo")
        if isinstance(bruto, (list, tuple)) and len(bruto) >= 4:
            return [float(v) for v in bruto[:4]]
        return [0.0, 0.0, float(largura_pagina), 100.0]

    altura_linha = max(4.0, float(bloco.get("tamanho", 14.0))) * 1.2
    y = float(bloco.get("y", 0.0))
    return [0.0, y, float(largura_pagina), y + altura_linha]


def _precisa_auto_deteccao(bloco: dict[str, Any]) -> bool:
    """
    Diz se o bloco deixa fonte ou cor para o gerador escolher.

    Um bloco "automático" é aquele que não traz `fonte` nem `cor` — o JSON
    written à mão pode omitir os dois, e nesse caso o gerador herda o estilo
    do span original. Qualquer um dos dois declarado já é suficiente: o que
    faltar é que será herdado.

    Args:
        bloco: Bloco normalizado.

    Returns:
        bool: True quando ao menos um dos dois valores precisa ser herdado.
    """
    return not _limpar_texto(bloco.get("fonte")) or not _limpar_texto(bloco.get("cor"))


def _preparar_cache_estilo(modelo: Modelo) -> CacheEstilo:
    """
    Detecta, uma única vez por bloco, o estilo que o PDF original usa ali.

    Só os blocos que precisam de herança entram no cache: um bloco com `fonte`
    e `cor` explícitos nunca é consultado pelo PDF template.

    Args:
        modelo: Modelo cujos blocos serão analisados.

    Returns:
        CacheEstilo: Cache pronta para ser passada a `gerar_certificado()`.
    """
    cache: CacheEstilo = {}
    caminho_modelo = str(modelo.caminho)

    for nome_bloco, bloco in modelo.blocos.items():
        if bloco.get("tipo") == "imagem":
            # Imagem não tem fonte nem cor a herdar; a detecção aqui só
            # encontraria o texto que existe por baixo dela no PDF.
            continue
        if not _precisa_auto_deteccao(bloco):
            continue

        chave = (caminho_modelo, nome_bloco)
        retangulo = _retangulo_de_busca_do_bloco(bloco, modelo.largura)
        estilo = _CACHE_ESTILO.get(chave)

        if estilo is None:
            estilo = detectar_estilo_em(caminho_modelo, retangulo)
            _CACHE_ESTILO[chave] = estilo

        if estilo:
            cache[chave] = estilo
            print(
                f"   [auto] bloco '{nome_bloco}': herdando do PDF original "
                f"fonte={estilo['fonte']!r} tamanho={estilo['tamanho']:.1f} "
                f"cor={estilo['cor']!r}",
                file=sys.stderr,
            )
        else:
            cache[chave] = {}
            print(
                f"   [auto] bloco '{nome_bloco}': nenhum span do PDF original "
                "intersecta a região; usando os padrões do gerador.",
                file=sys.stderr,
            )

    return cache


def _estilo_herdado(
    bloco: dict[str, Any],
    estilo: dict[str, Any] | None,
) -> tuple[str | None, str | None]:
    """
    Decide o que o bloco herda do PDF original: fonte e/ou cor.

    Args:
        bloco: Bloco normalizado.
        estilo: Estilo detectado para este bloco, ou None/vazio.

    Returns:
        tuple[str | None, str | None]: `(fonte, cor)` herdados. Cada item é
            None quando o bloco já declara o valor e não deve ser substituído.
    """
    if not estilo:
        return None, None
    return estilo.get("fonte"), estilo.get("cor")


def _mascarar_regiao(pagina: pymupdf.Page, mascara: Any) -> None:
    """
    Remove o TEXTO do template na região da máscara, sem cobrir nada.

    Antes, um retângulo branco era pintado por cima: isso escondia o texto
    só visualmente (ele continuava no PDF) e quebrava modelos com fundo
    colorido ou imagem atrás do texto. Agora é só redação
    (`add_redact_annot` + `apply_redactions`) com imagens e desenhos
    preservados — ver `marcadores.remover_texto`.

    Args:
        pagina: Página de destino.
        mascara: `[x0, y0, x1, y1]` em pontos.
    """
    marcadores.remover_texto(pagina, [list(mascara)[:4]])


def _retangulo_escrita(
    linhas_medidas: list[tuple[str, float, float, float]],
    espacamento: float,
) -> pymupdf.Rect:
    """
    Caixa ocupada por um bloco 'linha' ainda não escrito.

    Args:
        linhas_medidas: Lista de `(texto, largura, x_real, y_topo)` — a
            geometria de cada linha, medida antes da escrita.
        espacamento: Distância vertical entre uma linha e a seguinte.

    Returns:
        pymupdf.Rect: União das caixas das linhas não vazias. Linhas vazias
            são ignoradas: elas só empurram a caneta para baixo, não ocupam
            região na página.
    """
    caixas = [
        pymupdf.Rect(x, y_topo, x + largura, y_topo + espacamento)
        for texto, largura, x, y_topo in linhas_medidas
        if texto
    ]
    if not caixas:
        return pymupdf.Rect()
    uniao = caixas[0]
    for caixa in caixas[1:]:
        uniao |= caixa
    return uniao


def _mascarar_texto_colidente(
    pagina: pymupdf.Page,
    rect_escrita: pymupdf.Rect,
    margem: float = 4.0,
) -> None:
    """
    Apaga do template só o texto que colidiria com a escrita do bloco.

    É a correção do bug de sobreposição: um bloco 'linha' posicionado por
    cima de um placeholder impresso ("[Nome e Cargo do Coordenador]",
    "Salvador - BA, [Data de emissão]") escrevia o valor novo SEM apagar o
    antigo — e as duas peças de texto saíam empilhadas na mesma faixa.

    A remoção é dirigida pela colisão, não por um palpite de tamanho:

        1. Recebe a caixa em que o texto novo vai ser impresso.
        2. Aumenta essa caixa em `margem` pontos de cada lado.
        3. Procura na página os spans do template que intersectam essa
           caixa e apaga a região da união deles.

    Um bloco num lugar vazio, portanto, não apaga nada; um bloco por cima
    de um placeholder apaga exatamente o placeholder inteiro (a união usa a
    caixa COMPLETA do span, para não deixar fatia do texto antigo).

    Args:
        pagina: Página de destino.
        rect_escrita: Caixa da escrita nova, sem margem.
        margem: Folga adicionada à procura, em pontos.
    """
    if rect_escrita.is_empty:
        return

    busca = pymupdf.Rect(rect_escrita)
    busca.x0 -= margem
    busca.y0 -= margem
    busca.x1 += margem
    busca.y1 += margem

    colididos: list[pymupdf.Rect] = []
    for bloco in pagina.get_text("dict")["blocks"]:
        if bloco.get("type") != 0:
            continue
        for linha in bloco.get("lines", []):
            for span in linha.get("spans", []):
                retangulo = pymupdf.Rect(span["bbox"])
                interseccao = retangulo & busca
                if interseccao.is_valid and interseccao.width > 0 and interseccao.height > 0:
                    colididos.append(retangulo)

    if not colididos:
        return

    uniao = colididos[0]
    for retangulo in colididos[1:]:
        uniao |= retangulo
    _mascarar_regiao(pagina, list(uniao))


def _renderizar_bloco_linha(
    pagina: pymupdf.Page,
    nome_bloco: str,
    bloco: dict[str, Any],
    contexto: dict[str, str],
    aliases: dict[str, str],
    estilo: dict[str, Any] | None = None,
) -> None:
    """
    Renderiza um bloco do tipo 'linha' (schema v2).

    Comportamento idêntico ao schema v1: âncora + (x, y) + insert_text.
    Suporta `\\n` no campo `texto` para múltiplas linhas empilhadas na mesma
    âncora; cada linha desce `tamanho * 1.2` pontos em relação à anterior.
    A quebra é SEMPRE por `insert_text` linha a linha — nunca
    `insert_textbox`, que requebraria um nome longo em várias linhas sem
    aviso nenhum.

    Quando o bloco não declara `fonte`/`cor`, os valores vêm de `estilo`, o
    estilo detectado no span do PDF original naquela região.

    Máscara: a escrita nunca deixa o texto impresso do template aparecendo
    por baixo. ANTES de escrever, o bloco apaga

        (a) a região declarada na chave opcional `mascara` (quando existe) e
        (b) QUALQUER span do template que colidiria com a caixa da escrita.

    O item (b) é o que corrige o bug de sobreposição: um bloco 'linha'
    posicionado por cima de um placeholder como
    "[Nome e Cargo do Coordenador do Evento]" ou
    "Salvador - BA, [Data de emissão]" escrevia o valor novo por cima do
    antigo, e as duas peças de texto saíam empilhadas na mesma faixa. A
    remoção é dirigida pela colisão real (ver `_mascarar_texto_colidente`),
    então um bloco em região vazia não apaga nada.

    Args:
        pagina: Página de destino.
        nome_bloco: Identificador do bloco (usado em mensagens de debug).
        bloco: Dicionário do bloco normalizado (tipo 'linha').
        contexto: Dicionário de substituição dos placeholders.
        aliases: Cache de alias de fontes registradas na página.
        estilo: Estilo herdado do PDF original (fonte/tamanho/cor).
    """
    texto_raw = _format_seguro(bloco.get("texto", ""), contexto)
    if not texto_raw:
        return

    fonte_herdada, cor_herdada = _estilo_herdado(bloco, estilo)
    fonte = _resolver_variante_fonte(
        bloco.get("fonte") or fonte_herdada or "helv",
        negrito=False,
        italico=False,
    )
    fontsize = float(bloco.get("tamanho", 14.0))
    cor = _cor_do_campo(bloco, cor_substituida=cor_herdada)
    ancora = bloco.get("ancora", "center")
    x = float(bloco.get("x", 0.0))
    y_base = float(bloco.get("y", 0.0))
    espacamento = fontsize * 1.2

    fonte_medida = _obter_fonte(fonte)

    # Medição ANTES da máscara e da escrita: a geometria alimenta a remoção
    # automática do placeholder e não pode depender do que já está na página.
    linhas_medidas: list[tuple[str, float, float, float]] = []
    y_medida = y_base
    for linha in texto_raw.split("\n"):
        linha = linha.rstrip()
        largura = fonte_medida.text_length(linha, fontsize) if linha else 0.0
        linhas_medidas.append(
            (linha, largura, _x_para_ancora(ancora, x, largura), y_medida)
        )
        y_medida += espacamento

    # 1) Máscara: região declarada no JSON (se houver) somada ao texto do
    #    template que colidiria com o que prestes a ser escrito.
    mascara = bloco.get("mascara")
    if mascara:
        _mascarar_regiao(pagina, mascara)
    _mascarar_texto_colidente(
        pagina, _retangulo_escrita(linhas_medidas, espacamento)
    )

    fontname = _resolver_para_escrita(pagina, fonte, aliases)

    for linha, _largura, x_real, y_base in linhas_medidas:
        if not linha:
            continue
        y_real = _calcular_baseline(fonte_medida, y_base, fontsize)
        pagina.insert_text(
            (x_real, y_real),
            linha,
            fontname=fontname,
            fontsize=fontsize,
            color=cor,
        )


def _medir_textbox(
    largura: float,
    altura: float,
    texto: str,
    fonte: str,
    tamanho: float,
    alinhamento: int,
    espacamento: float,
) -> float:
    """
    Testa, numa página descartável, se o texto cabe na caixa.

    `insert_textbox` não tem modo "só medir"; testar fora da página real
    evita deixar rastros nela a cada tentativa da redução automática.

    Returns:
        float: Retorno do `insert_textbox` (negativo = não coube).
    """
    documento = pymupdf.open()
    try:
        pagina = documento.new_page(width=largura + 10, height=altura + 10)
        nome = fonte
        if Path(fonte).suffix.lower() in EXTENSOES_FONTE:
            pagina.insert_font(fontname="CFM", fontfile=fonte)
            nome = "CFM"
        return float(
            pagina.insert_textbox(
                pymupdf.Rect(0, 0, largura, altura),
                texto,
                fontname=nome,
                fontsize=tamanho,
                align=alinhamento,
                lineheight=espacamento,
            )
        )
    finally:
        documento.close()


def _renderizar_bloco_paragrafo(
    pagina: pymupdf.Page,
    nome_bloco: str,
    bloco: dict[str, Any],
    contexto: dict[str, str],
    aliases: dict[str, str],
    estilo: dict[str, Any] | None = None,
    escala_minima: float = marcadores.ESCALA_MINIMA_PADRAO,
) -> float:
    """
    Renderiza um bloco do tipo 'paragrafo' (schema v2).

    Dois formatos:

    * `formato: "html"` (modelos importados por marcadores): o texto aceita
      `<b>`/`<i>` e é escrito com `insert_htmlbox`, com a fonte do arquivo
      em `fontes/` (ou uma substituta). O texto do template já foi removido
      antes, pelas `areas_remocao` (ver `gerar_certificado`).
    * texto simples (modelos antigos): remove o texto do template no
      retângulo (ou na `mascara`) por redação, sem pintar nada por cima, e
      escreve com `insert_textbox`.

    Nos dois casos, um texto que não cabe (um nome muito longo) faz a fonte
    encolher automaticamente até `escala_minima` do tamanho original; só
    abaixo disso a geração falha.

    Args:
        pagina: Página de destino.
        nome_bloco: Identificador do bloco (usado nas mensagens de erro).
        bloco: Dicionário do bloco normalizado (tipo 'paragrafo').
        contexto: Dicionário de substituição dos placeholders.
        aliases: Cache de alias de fontes registradas na página.
        estilo: Estilo herdado do PDF original (fonte/tamanho/cor).
        escala_minima: Piso da redução automática (0.7 = 70%), vindo de
            `ConfiguracaoGeracao.escala_minima_fonte`. Um `escala_minima`
            declarado explicitamente no bloco do JSON tem prioridade.

    Returns:
        float: Escala de fonte usada (1.0 = tamanho original).

    Raises:
        ValueError: Se o texto não couber nem com a fonte no piso.
    """
    piso = float(bloco.get("escala_minima", escala_minima))
    piso = min(1.0, max(0.05, piso))

    if bloco.get("formato") == "html":
        if not bloco.get("areas_remocao"):
            mascara = bloco.get("mascara") or bloco.get("retangulo")
            if mascara:
                _mascarar_regiao(pagina, mascara)
        return marcadores.renderizar_paragrafo_html(pagina, nome_bloco, bloco, contexto, piso)

    retangulo_raw = bloco.get("retangulo", [0.0, 0.0, 200.0, 100.0])
    rect = pymupdf.Rect(*retangulo_raw[:4])

    # 1) Remove o texto do template (a `mascara` explícita tem prioridade).
    if not bloco.get("areas_remocao"):
        mascara = bloco.get("mascara")
        _mascarar_regiao(pagina, mascara if mascara else retangulo_raw)

    # 2) Substituição dos placeholders.
    texto = _format_seguro(bloco.get("texto", ""), contexto)
    if not texto:
        return 1.0

    # 3) Resolução de fonte e cor, herdando do PDF original quando ausentes.
    fonte_herdada, cor_herdada = _estilo_herdado(bloco, estilo)
    fonte = _resolver_variante_fonte(
        bloco.get("fonte") or fonte_herdada or "tiro",
        negrito=False,
        italico=False,
    )
    fontsize = float(bloco.get("tamanho", 14.0))
    cor = _cor_do_campo(bloco, cor_substituida=cor_herdada)
    fontname = _resolver_para_escrita(pagina, fonte, aliases)
    align = _ALINHAMENTO_PYMUPDF.get(bloco.get("alinhamento", "justify"), 3)
    espacamento_linhas = float(bloco.get("espacamento_linhas", 1.2))

    # 4) Maior tamanho que cabe, de 2% em 2%, até o piso.
    escala = 1.0
    while True:
        rc = _medir_textbox(
            rect.width, rect.height, texto, fonte, fontsize * escala, align, espacamento_linhas
        )
        if rc >= 0:
            break
        if escala <= piso + 1e-9:
            raise ValueError(
                f"O texto do bloco '{nome_bloco}' não coube no retângulo nem reduzindo a "
                f"fonte até {piso:.0%} ({fontsize * piso:.1f} pt; original {fontsize:.1f} pt). "
                "Abrevie o texto (por exemplo, um nome muito longo), aumente o retângulo no "
                "editor de template ou diminua o piso 'escala_minima'."
            )
        escala = max(piso, escala - 0.02)

    pagina.insert_textbox(
        rect,
        texto,
        fontname=fontname,
        fontsize=fontsize * escala,
        color=cor,
        align=align,
        lineheight=espacamento_linhas,
    )
    return escala


def _resolver_caminho_imagem(caminho_txt: str) -> Path:
    """
    Resolve o caminho de um bloco do tipo 'imagem'.

    Um caminho absoluto (o caso de quem apontou para um arquivo qualquer do
    computador) volta como está. Um caminho relativo é resolvido dentro da
    pasta de dados do usuário — a mesma que o `.exe` tem permissão de ler —
    e nunca a partir da pasta do executável, que costuma ser somente leitura.

    Args:
        caminho_txt: Caminho declarado no bloco.

    Returns:
        Path: Caminho absoluto (ou potencialmente absoluto, dependendo do
            sistema de arquivos) do arquivo de imagem.
    """
    caminho = Path(caminho_txt)
    if not caminho.is_absolute():
        caminho = obter_pasta_dados() / caminho
    return caminho


def _aplicar_opacidade(pixmap: pymupdf.Pixmap, opacidade: float) -> pymupdf.Pixmap:
    """
    Devolve uma cópia da imagem com o canal alfa multiplicado pela opacidade.

    O PyMuPDF não tem um parâmetro de transparência em `insert_image`, então a
    opacidade é materializada no próprio pixmap: o alfa de cada pixel é
    multiplicado por `opacidade` (1.0 = sem mudança, 0.0 = invisível). Quando
    a imagem não tem canal alfa (JPEG, BMP), um é criado antes da escala.

    Args:
        pixmap: Imagem original, sem alteração.
        opacidade: Fator no intervalo 0.0–1.0.

    Returns:
        pymupdf.Pixmap: Cópia com o alfa escalado.
    """
    copia = pymupdf.Pixmap(pixmap) if pixmap.alpha else pymupdf.Pixmap(pixmap, 1)
    if opacidade >= 1.0:
        return copia

    amostras = copia.samples_mv
    componentes = copia.n  # inclui o alfa, que é o último canal
    total_pixels = copia.width * copia.height
    ultimo = componentes - 1

    for indice in range(total_pixels):
        pos = indice * componentes + ultimo
        amostras[pos] = int(amostras[pos] * opacidade)

    return copia


def _renderizar_bloco_imagem(
    pagina: pymupdf.Page,
    nome_bloco: str,
    bloco: dict[str, Any],
) -> None:
    """
    Renderiza um bloco do tipo 'imagem' (schema v2) — assinatura ou logotipo.

    A imagem é inserida mantendo a proporção original: `largura` é o que o
    operador controla, a altura vem da relação altura/largura do arquivo. `y`
    é o TOPO do retângulo da imagem, a mesma convenção do `y` dos blocos de
    texto, então o rodapé de assinatura é calibrado da mesma forma que uma
    linha de nome.

    Uma imagem ausente ou ilegível NUNCA derruba o lote: o problema é
    anunciado em stderr e o bloco é pulado, deixando o certificado sem a
    assinatura em vez de gerar N falhas idênticas para N participantes.

    `alpha=True` é repassado a TODAS as chamadas de `insert_image`: sem ele
    o PyMuPDF pode inserir a imagem sem o canal alfa, e um PNG de assinatura
    desenhada sobre fundo branco cobriria o layout do certificado. Imagem sem
    transparência nenhuma (JPEG, PNG sem alfa) não sofre com o parâmetro —
    ele é simplesmente ignorado.

    Args:
        pagina: Página de destino.
        nome_bloco: Identificador do bloco (usado nas mensagens de aviso).
        bloco: Dicionário do bloco normalizado (tipo 'imagem').
    """
    caminho_txt = _limpar_texto(bloco.get("caminho"))
    if not caminho_txt:
        print(
            f"[gerador] bloco '{nome_bloco}': nenhum caminho de imagem informado; "
            "bloco pulado.",
            file=sys.stderr,
        )
        return

    caminho = _resolver_caminho_imagem(caminho_txt)
    if not caminho.is_file():
        print(
            f"[gerador] bloco '{nome_bloco}': imagem não encontrada em "
            f"'{caminho}'; bloco pulado.",
            file=sys.stderr,
        )
        return

    try:
        pixmap_original = pymupdf.Pixmap(str(caminho))
    except Exception as erro:  # noqa: BLE001 - arquivo corrompido não derruba o lote
        print(
            f"[gerador] bloco '{nome_bloco}': não foi possível ler "
            f"'{caminho.name}' ({erro}); bloco pulado.",
            file=sys.stderr,
        )
        return

    if pixmap_original.width <= 0 or pixmap_original.height <= 0:
        print(
            f"[gerador] bloco '{nome_bloco}': imagem sem dimensões "
            f"'{caminho.name}'; bloco pulado.",
            file=sys.stderr,
        )
        return

    largura = max(1.0, float(bloco.get("largura", 150.0)))
    altura = largura * (pixmap_original.height / pixmap_original.width)
    x_real = _x_para_ancora(
        bloco.get("ancora", "center"),
        float(bloco.get("x", 0.0)),
        largura,
    )
    y_topo = float(bloco.get("y", 0.0))
    retangulo = pymupdf.Rect(x_real, y_topo, x_real + largura, y_topo + altura)

    try:
        opacidade = float(bloco.get("opacidade", 1.0))
    except (TypeError, ValueError):
        opacidade = 1.0
    opacidade = min(1.0, max(0.0, opacidade))

    try:
        if opacidade < 1.0:
            pixmap = _aplicar_opacidade(pixmap_original, opacidade)
        else:
            pixmap = pixmap_original
        pagina.insert_image(retangulo, pixmap=pixmap, alpha=True)
    except Exception as erro:  # noqa: BLE001 - último recurso: insere sem alfa
        print(
            f"[gerador] bloco '{nome_bloco}': falha ao inserir "
            f"'{caminho.name}' com opacidade {opacidade:g} ({erro}); "
            "tentando sem transparência.",
            file=sys.stderr,
        )
        try:
            pagina.insert_image(retangulo, filename=str(caminho), alpha=True)
        except Exception:  # noqa: BLE001 - imagem realmente incompatível
            print(
                f"[gerador] bloco '{nome_bloco}': imagem não inserida; bloco pulado.",
                file=sys.stderr,
            )


def _cor_do_campo(campo: dict[str, Any], cor_substituida: str | None = None) -> tuple[float, float, float]:
    """
    Lê a cor de um campo, tolerando cor ausente ou malformada.

    Args:
        campo: Dicionário do campo, como vem de `modelo.campos`.
        cor_substituida: Cor herdada do PDF quando o bloco não declara a sua.
            Quando informada, tem precedência sobre `campo["cor"]`.

    Returns:
        tuple[float, float, float]: Cor no intervalo 0.0-1.0.
    """
    bruto = cor_substituida or campo.get("cor", "#212121")
    try:
        return _cor_para_tupla(bruto)
    except ValueError:
        warnings.warn(
            f"Cor inválida no campo: {bruto!r}. Usando '#212121'.",
            RuntimeWarning,
            stacklevel=2,
        )
        return _cor_para_tupla("#212121")


def _x_para_ancora(ancora: str, x: float, largura_texto: float) -> float:
    """
    Converte a âncora do campo em uma coordenada X concreta.

    O `x` do modelo é a âncora: o centro, a borda esquerda ou a borda direita
    do texto, conforme o alinhamento pedido. Aqui transformamos isso no X real
    da origem do texto, que o `insert_text` entende como borda esquerda.

    Args:
        ancora: "center", "left" ou "right".
        x: Posição da âncora, em pontos.
        largura_texto: Largura do texto já medida, em pontos.

    Returns:
        float: X da borda esquerda do texto, em pontos.
    """
    if ancora == "left":
        return float(x)
    if ancora == "right":
        return float(x) - largura_texto
    return float(x) - largura_texto / 2.0


def _nome_arquivo(participante: Participante) -> str:
    """
    Monta o nome do arquivo de um certificado, sem extensão.

    O formato é `certificado_<participante>_<palestra>`. Quando a palestra não
    está informada, a parte correspondente é omitida em vez de virar um "_"
    pendurado no fim.

    Args:
        participante: Participante que recebe o certificado.

    Returns:
        str: Nome do arquivo, já seguro para o sistema operacional.
    """
    partes = [PREFIXO_ARQUIVO]

    for texto in (participante.nome, participante.palestra):
        slug = _slug(texto)
        if slug:
            partes.append(slug)

    return "_".join(partes)


def _caminho_de_saida(
    config: ConfiguracaoGeracao,
    nome: str,
    nomes_usados: set[str] | None = None,
) -> Path:
    """
    Decide o caminho final do arquivo, criando a pasta se necessário.

    Um arquivo de mesmo nome já existente é SUBSTITUÍDO: cada lote grava na
    sua própria pasta de execução, então não há o que preservar ali, e
    gerar de novo é a forma de corrigir um certificado.

    O único sufixo que existe é para dois participantes diferentes do mesmo
    lote que gerem o mesmo nome de arquivo (homônimos): `nomes_usados` guarda
    os nomes já usados no lote, e o segundo homônimo vira `nome_2.pdf`.

    Args:
        config: Configuração da geração.
        nome: Nome do arquivo sem extensão.
        nomes_usados: Nomes (em minúsculas, com extensão) já usados neste
            lote. Atualizado por esta função. None = chamada avulsa.

    Returns:
        Path: Caminho absoluto onde gravar.
    """
    pasta = _resolver_pasta_saida(config.pasta_saida)
    pasta.mkdir(parents=True, exist_ok=True)

    candidato = f"{nome}{EXTENSAO_SAIDA}"
    if nomes_usados is not None:
        indice = 2
        while candidato.lower() in nomes_usados:
            candidato = f"{nome}_{indice}{EXTENSAO_SAIDA}"
            indice += 1
        nomes_usados.add(candidato.lower())

    return pasta / candidato


def nome_pasta_execucao(config: ConfiguracaoGeracao, agora: datetime | None = None) -> str:
    """
    Nome da subpasta de uma execução: `AAAA-MM-DD_HHMM_<evento>`.

    Args:
        config: Configuração do lote (fornece o rótulo do evento).
        agora: Momento da execução; padrão = agora.

    Returns:
        str: Nome seguro para o sistema de arquivos.
    """
    momento = agora or datetime.now()
    rotulo = (
        _limpar_texto(config.nome_execucao)
        or _limpar_texto((config.dados_evento or {}).get("palestra"))
        or _limpar_texto(config.nome_evento)
        or "certificados"
    )
    slug = _slug(rotulo)[:60].strip("_") or "certificados"
    return f"{momento:%Y-%m-%d_%H%M}_{slug}"


def criar_pasta_execucao(config: ConfiguracaoGeracao, agora: datetime | None = None) -> Path:
    """
    Cria uma pasta NOVA para a execução dentro da pasta de saída.

    Dois lotes do mesmo evento no mesmo minuto não dividem a pasta: o
    segundo vai para `..._2`, `..._3`... Reaproveitar misturaria os PDFs e,
    pior, o `send_log.csv` do primeiro lote faria o envio do segundo pular
    quem já recebeu o certificado anterior.

    Args:
        config: Configuração do lote.
        agora: Momento da execução; padrão = agora.

    Returns:
        Path: Caminho absoluto da pasta, recém-criada e vazia.
    """
    raiz = _resolver_pasta_saida(config.pasta_saida)
    raiz.mkdir(parents=True, exist_ok=True)
    nome = nome_pasta_execucao(config, agora)
    pasta = raiz / nome
    sufixo = 2
    while True:
        try:
            pasta.mkdir()
            return pasta
        except FileExistsError:
            pasta = raiz / f"{nome}_{sufixo}"
            sufixo += 1


def _resolver_para_escrita(
    pagina: pymupdf.Page,
    fonte: str,
    aliases: dict[str, str],
) -> str:
    """
    Devolve o `fontname` a passar para `insert_text`.

    As fontes internas do PyMuPDF são reconhecidas pelo próprio nome. Já um
    arquivo de fonte precisa ser registrado na página antes — o `insert_text`
    aceita apenas um alias, não um caminho (passar o caminho direto levanta
    "need font file or buffer").

    Args:
        pagina: Página onde o texto será escrito.
        fonte: Fonte já resolvida por `_resolver_variante_fonte`.
        aliases: Cache de alias por fonte, compartilhado por toda a página.

    Returns:
        str: Alias registrado na página, ou o nome interno da fonte.
    """
    if Path(fonte).suffix.lower() not in EXTENSOES_FONTE:
        return fonte

    if fonte not in aliases:
        alias = f"CF{len(aliases)}"
        pagina.insert_font(fontname=alias, fontfile=fonte)
        aliases[fonte] = alias

    return aliases[fonte]


def _escrever_campos(
    pagina: pymupdf.Page,
    modelo: Modelo,
    participante: Participante,
    config: ConfiguracaoGeracao,
) -> int:
    """
    Escreve todos os campos do modelo na página.

    Campos sem valor (string vazia) são pulados, deixando o desenho do template
    como está.

    A centralização usa `Font.text_length` + `insert_text`, e não
    `insert_textbox`. A razão é prática: `insert_textbox` recebe um
    *retângulo* e requebra o texto para caber nele, devolvendo um valor
    negativo quando não cabe — um nome longo seria silenciosamente truncado
    ou quebrado em duas linhas, sem nenhum aviso. Como aqui cada campo é uma
    única linha de largura desconhecida, medir e desenhar na borda esquerda dá
    controle exato, sem quebra automática e sem depender de um retângulo
    arbitrário que ainda precisaria ser dimensionado com `ascender` e
    `descender`.

    Args:
        pagina: Página de destino.
        modelo: Modelo, com os campos e suas posições.
        participante: Participante que recebe o certificado.
        config: Configuração da geração.

    Returns:
        int: Quantidade de campos efetivamente escritos.

    Raises:
        RuntimeError: Se o PyMuPDF recusar escrever algum texto.
    """
    aliases: dict[str, str] = {}
    escritos = 0

    for nome_campo, campo in modelo.campos.items():
        texto = _valor_do_campo(nome_campo, participante, config)
        if not texto:
            continue

        fonte = _resolver_variante_fonte(
            campo.get("fonte", "helv"),
            bool(campo.get("negrito", False)),
            bool(campo.get("italico", False)),
        )
        fontsize = float(campo.get("tamanho", 14.0))
        fonte_medida = _obter_fonte(fonte)

        largura = fonte_medida.text_length(texto, fontsize)
        x = _x_para_ancora(campo.get("ancora", "center"), float(campo.get("x", 0.0)), largura)
        y = _calcular_baseline(fonte_medida, float(campo.get("y", 0.0)), fontsize)

        escrito = pagina.insert_text(
            (x, y),
            texto,
            fontname=_resolver_para_escrita(pagina, fonte, aliases),
            fontsize=fontsize,
            color=_cor_do_campo(campo),
        )

        if escrito < 0:
            raise RuntimeError(
                f"O PyMuPDF não conseguiu escrever o campo '{nome_campo}' "
                f"(código {escrito}) na página. Verifique o tamanho da fonte e "
                "as coordenadas no JSON do modelo."
            )

        escritos += 1

    return escritos


def sanitizar_nome_arquivo(nome: str) -> str:
    """
    Converte um nome em um nome de arquivo seguro para o sistema operacional.

    Atalho público para o slug interno: minúsculas, sem acentos, espaços e
    pontuação viram "_".

    Args:
        nome: Nome do participante ou do arquivo.

    Returns:
        str: Nome de arquivo seguro.
    """
    return _slug(nome)


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------
def obter_pasta_saida(config: ConfiguracaoGeracao | None = None) -> Path:
    """
    Retorna (e cria, se necessário) o caminho da pasta de saída.

    Args:
        config: Configuração a consultar. Se None, usa a pasta de saída
            padrão (a `saida/` da pasta de dados do usuário).

    Returns:
        Path: Caminho absoluto da pasta de saída.
    """
    pasta = _resolver_pasta_saida(
        config.pasta_saida if config else f"{PASTA_SAIDA_PADRAO}/"
    )
    pasta.mkdir(parents=True, exist_ok=True)
    return pasta


def gerar_certificado(
    participante: Participante,
    modelo: Modelo,
    config: ConfiguracaoGeracao,
    cache_estilo: CacheEstilo | None = None,
    nomes_usados: set[str] | None = None,
) -> str:
    """
    Gera o certificado de um único participante.

    Grava direto em `config.pasta_saida` (sem pasta de execução) e substitui
    um arquivo de mesmo nome.

    Abre a primeira página do PDF modelo, escreve os campos/blocos do modelo
    com os dados do participante e da configuração, e salva o resultado em
    `saida/`. O documento é sempre fechado, inclusive em caso de erro.

    Detecta automaticamente a versão do schema:
        - `modelo.versao == 1` → caminho legado: `_escrever_campos()` (campos
          posicionais v1). Preserva todo o comportamento anterior.
        - `modelo.versao == 2` → itera `modelo.blocos` e chama
          `_renderizar_bloco_paragrafo()`, `_renderizar_bloco_linha()` ou
          `_renderizar_bloco_imagem()` conforme o tipo de cada bloco.

    Blocos v2 sem `fonte` e/ou `cor` herdam esses valores do span do PDF
    original na mesma região. A detecção é feita por `detectar_estilo_em()` e
    memoizada por bloco, de modo que um lote de N participantes custa uma única
    varredura do template.

    Campos/blocos sem valor são pulados: o template aparece sem aquele texto.
    Nenhum arquivo temporário é criado fora de `saida/`.

    Args:
        participante: Participante que recebe o certificado.
        modelo: Modelo (template) a ser usado.
        config: Textos do evento e parâmetros de saída.
        cache_estilo: Estilos já detectados para este modelo, compartilhados por
            todo o lote. Quando None, detecta apenas o necessário para este
            certificado.
        nomes_usados: Nomes de arquivo já usados no lote (ver
            `_caminho_de_saida`); None em chamadas avulsas.

    Returns:
        str: Caminho absoluto do PDF gerado.

    Raises:
        FileNotFoundError: Se o PDF do modelo não existir.
        ValueError: Se o modelo pedir uma variante de fonte inexistente, ou se
            um bloco 'paragrafo' (v2) não couber no retângulo configurado.
        RuntimeError: Se o PyMuPDF recusar escrever algum campo (v1).
    """
    caminho = Path(modelo.caminho)
    if not caminho.is_file():
        raise FileNotFoundError(f"Modelo não encontrado: {caminho}")

    destino = _caminho_de_saida(config, _nome_arquivo(participante), nomes_usados)

    documento = pymupdf.open(str(caminho))
    try:
        pagina = documento.load_page(0)

        if modelo.versao == 2:
            # Schema v2: renderiza blocos (paragrafo | linha | imagem).
            # Imagens desenhadas POR ÚLTIMO para que nenhuma máscara
            # branca de parágrafo apague a assinatura.
            blocos = modelo.blocos
            aliases: dict[str, str] = {}
            contexto = _montar_contexto(participante, config)
            estilos = _preparar_cache_estilo(modelo) if cache_estilo is None else cache_estilo

            # Remoção prévia do texto do template (modelos por marcadores):
            # todas as áreas ANTES de escrever qualquer bloco, para que a
            # redação de um bloco nunca apague o texto novo de outro. Cada
            # área é a caixa de uma linha; só o miolo dela vai para a
            # redação, para não levar junto a linha vizinha do template.
            areas = [
                marcadores.miolo_da_linha(area)
                for bloco in blocos.values()
                if bloco.get("tipo") != "imagem"
                for area in bloco.get("areas_remocao", [])
            ]
            marcadores.remover_texto(pagina, areas)

            for nome_bloco, bloco in blocos.items():
                if bloco.get("tipo") == "imagem":
                    continue
                estilo = estilos.get((str(caminho), nome_bloco))
                tipo = bloco.get("tipo", "linha")
                if tipo == "paragrafo":
                    _renderizar_bloco_paragrafo(
                        pagina,
                        nome_bloco,
                        bloco,
                        contexto,
                        aliases,
                        estilo,
                        escala_minima=config.escala_minima_fonte,
                    )
                else:
                    _renderizar_bloco_linha(pagina, nome_bloco, bloco, contexto, aliases, estilo)

            for nome_bloco, bloco in blocos.items():
                if bloco.get("tipo") != "imagem":
                    continue
                _renderizar_bloco_imagem(pagina, nome_bloco, bloco)
        else:
            # Schema v1: caminho legado — campos posicionais.
            _escrever_campos(pagina, modelo, participante, config)

        documento.save(
            str(destino),
            garbage=3,  # compacta o PDF: descarta objetos não referenciados
            deflate=True,  # comprime os fluxos
        )
    finally:
        documento.close()

    return str(destino)


def gerar_certificados(
    participantes: Iterable[Participante],
    modelo: Modelo,
    config: ConfiguracaoGeracao,
    callback_progresso: ProgressoCallback | None = None,
) -> ResultadoGeracao:
    """
    Gera os certificados de uma lista de participantes.

    A geração é estritamente sequencial e isolada por participante: uma falha
    não interrompe os demais, e o erro fica registrado em `ResultadoGeracao.erros`.
    O `callback_progresso` é chamado a cada participante processado, com
    sucesso ou não, para que a interface não fique travada sem retorno.

    Nenhuma thread é criada aqui de propósito: quem controla o paralelismo é a
    interface, que sabe quando a janela pode ser fechada.

    Com `config.pasta_por_execucao` (padrão), o lote vai para uma subpasta
    nova `AAAA-MM-DD_HHMM_<evento>/` da pasta de saída, informada em
    `ResultadoGeracao.pasta`.

    Args:
        participantes: Participantes a processar.
        modelo: Modelo (template) usado em todos os certificados.
        config: Textos do evento e parâmetros de saída.
        callback_progresso: Callback opcional com a assinatura
            `(atual, total, nome)`, chamado após cada participante.

    Returns:
        ResultadoGeracao: Pares (participante, PDF) gerados e erros por
        participante.
    """
    # Materializado para conhecer o total: o iterable pode ser um gerador.
    lista = list(participantes)
    total = len(lista)

    if config.pasta_por_execucao:
        pasta = criar_pasta_execucao(config)
        config = replace(config, pasta_saida=str(pasta), pasta_por_execucao=False)
    else:
        pasta = obter_pasta_saida(config)

    resultado = ResultadoGeracao(pasta=str(pasta))
    nomes_usados: set[str] = set()

    # Estilos herdados do PDF original: detectados uma vez para o lote inteiro,
    # e não por participante. Só os blocos que omitem `fonte`/`cor` custam uma
    # varredura do template.
    with TRAVA_PDF:
        estilos = _preparar_cache_estilo(modelo) if modelo.versao == 2 else {}

    for indice, participante in enumerate(lista, start=1):
        nome = _limpar_texto(getattr(participante, "nome", "")) or "(sem nome)"

        try:
            # A trava vale por certificado (ver `trava_pdf`): uma prévia
            # pedida no meio do lote espera só este, não o lote inteiro.
            with TRAVA_PDF:
                caminho = gerar_certificado(
                    participante, modelo, config, cache_estilo=estilos, nomes_usados=nomes_usados
                )
            resultado.sucesso.append(CertificadoGerado(participante, caminho))
        except Exception as erro:  # noqa: BLE001 - uma falha não derruba o lote
            resultado.erros.append((nome, f"{type(erro).__name__}: {erro}"))

        if callback_progresso is not None:
            try:
                callback_progresso(indice, total, nome)
            except Exception:  # noqa: BLE001 - a GUI não pode derrubar o lote
                pass
            except BaseException as interrupcao:
                # Cancelamento (a GUI usa uma BaseException): o que já foi
                # gerado segue junto, para o lote parcial poder ser enviado.
                interrupcao.resultado_parcial = resultado  # type: ignore[attr-defined]
                raise

    return resultado


def unir_em_pdf(
    caminhos: Sequence[str | Path],
    caminho_saida: str | Path,
) -> str:
    """
    Junta vários certificados em um único PDF.

    A ordem das páginas é exatamente a ordem de `caminhos`. A pasta de destino
    é criada se não existir, e um PDF parcial é removido se a operação falhar
    no meio.

    Args:
        caminhos: PDFs a concatenar, na ordem desejada.
        caminho_saida: Caminho do PDF único a ser gerado.

    Returns:
        str: Caminho absoluto do PDF unificado.

    Raises:
        ValueError: Se a lista de caminhos for vazia, ou se o destino for um
            dos arquivos de entrada.
        FileNotFoundError: Se algum PDF de entrada não existir.
    """
    entradas = [Path(c) for c in caminhos]
    if not entradas:
        raise ValueError("Nenhum certificado informado para unir.")

    destino = Path(caminho_saida)
    destino.parent.mkdir(parents=True, exist_ok=True)

    resolvido_destino = destino.resolve()
    for entrada in entradas:
        if entrada.resolve() == resolvido_destino:
            raise ValueError(
                f"O PDF de saída é também uma das entradas: {destino}. "
                "Escolha outro nome para o arquivo unificado."
            )

    documento = pymupdf.open()
    try:
        for entrada in entradas:
            if not entrada.is_file():
                raise FileNotFoundError(f"Certificado não encontrado: {entrada}")
            with pymupdf.open(str(entrada)) as origem:
                documento.insert_pdf(origem)
        documento.save(str(destino), garbage=3, deflate=True)
    except Exception:
        # Não deixa um arquivo pela metade no disco.
        destino.unlink(missing_ok=True)
        raise
    finally:
        documento.close()

    return str(destino)
