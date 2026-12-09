"""
templates.py
Gerenciamento dos modelos (templates) de certificado.

Arquitetura
-----------
    - Os templates são PDFs (não imagens).
    - A leitura é feita com **PyMuPDF** (`import pymupdf`).
      NÃO usar pdf2image/poppler (exige binário externo) nem Pillow para ler
      o PDF — o PyMuPDF já devolve a geometria da página.
    - Todas as coordenadas e tamanhos são expressos em **PONTOS**
      (1 pt = 1/72 polegada), que é a unidade nativa do PDF.
    - Pillow entra apenas em `gerar_preview`, para exibir a miniatura na GUI.

Metadados
---------
    Um arquivo JSON de mesmo nome do modelo (`evento_2026.json`) descreve os
    campos de renderização. Sem ele, os campos são gerados automaticamente
    por `criar_config_padrao()` e o modelo é marcado com
    `metadados_padrao = True`.

    Há dois formatos de JSON suportados:

    **Schema v1** (retrocompatível — campos posicionais):
        {
          "campos": {
            "nome": {
              "x": 421.0,
              "y": 380.0,
              "ancora": "center",
              "fonte": "helv",
              "tamanho": 36.0,
              "cor": "#212121",
              "negrito": false,
              "italico": false
            }
          },
          "dpi_aproximado": 300
        }

    **Schema v2** (blocos — parágrafos inline, linhas e imagens):
        {
          "versao": 2,
          "blocos": {
            "corpo": {
              "tipo": "paragrafo",
              "retangulo": [x0, y0, x1, y1],
              "texto": "Certificamos que {nome} participou...",
              "fonte": "tiro",
              "tamanho": 14,
              "cor": "#000000",
              "alinhamento": "justify",
              "espacamento_linhas": 1.3
            },
            "local_data": {
              "tipo": "linha",
              "x": 421, "y": 520, "ancora": "center",
              "texto": "{cidade}, {data_emissao}",
              "fonte": "tiro", "tamanho": 12, "cor": "#000000"
            },
            "assinatura": {
              "tipo": "imagem",
              "caminho": "assinaturas/assinatura_coordenador.png",
              "x": 421, "y": 400, "largura": 180,
              "ancora": "center",
              "opacidade": 1.0
            }
          }
        }

    Detecção automática:
        - JSON com "versao": 2  → usa blocos (v2).
        - JSON com "campos"     → usa campos (v1).
        - Sem JSON              → criar_config_padrao() gera v2.
"""

import json
import math
import os
import re
import sys
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

import pymupdf

from .armazenamento import obter_pasta_fontes, obter_pasta_modelos

# Extensão aceita como modelo base. Nesta arquitetura, só PDF.
EXTENSOES_MODELO = (".pdf",)

# Formatações de saída geradas a partir do modelo.
FORMATOS_SAIDA = ("png", "pdf")

# Resolução de referência usada quando o PDF não declara DPI.
DPI_PADRAO = 300

# Teto do DPI do preview: acima disso a memória do rasterizado dispara sem
# ganho visível em uma miniatura exibida em tela.
DPI_MAXIMO_PREVIEW = 300

# Piso do DPI do preview: garante que mesmo uma página enorme saia legível.
DPI_MINIMO_PREVIEW = 20

# Largura mínima aceita num preview. Abaixo disso o cálculo do DPI está
# quebrado e é melhor falhar com mensagem do que exibir um pixel.
LARGURA_MINIMA_PREVIEW = 50

# Pontos por polegada. O PDF é medido em pontos e `get_pixmap(dpi=...)` espera
# pontos por polegada, então toda conversão largura_px <-> largura_pt passa por
# este fator (72 pt = 1 polegada, e 72 DPI = escala 1:1).
PONTOS_POR_POLEGADA = 72.0

# Resolução padrão (A4 paisagem) assumida na documentação e no fallback.
RESOLUCAO_PADRAO = (842.0, 595.0)

# Arredondamento permitido ao comparar proporções entre modelos.
TOLERANCIA_PROPORCAO = 0.05

# Queda máxima permitida de resolução ao trocar modelo (20%).
TOLERANCIA_REDUCAO_RESOLUCAO = 0.20

# Fonte lógica padrão: Helvetica interna do PyMuPDF.
# Evita depender de arquivo externo no primeiro uso.
FONTE_PADRAO = "helv"

# Nomes internos de fonte do PyMuPDF (page.insert_text(fontname=...)).
FONTES_INTERNAS_PYMUPDF = frozenset({"helv", "tiro", "cour", "symb", "zadb"})

# Extensões de fonte aceitas em `resolver_fonte`.
EXTENSOES_FONTE = (".ttf", ".otf", ".ttc")

# Nome da subpasta de fontes dentro da pasta de modelos. Mantido por
# compatibilidade com mensagens antigas; a pasta real de fontes é a da pasta
# de dados do usuário (ver `armazenamento.obter_pasta_fontes`).
SUBPASTA_FONTES = "fontes"

# Regex para ignorar arquivos ocultos (ponto no início do nome).
PADRAO_ARQUIVO_IGNORADO = re.compile(r"^\.")

# Arquivos temporários gerados pelo bloco de teste (ignorados na listagem).
PREFIXO_ARQUIVO_IGNORADO = re.compile(r"^_")

# Alinhamentos aceitos em blocos do tipo "paragrafo".
ALINHAMENTOS_VALIDOS = frozenset({"left", "center", "right", "justify"})


class AvisoModelo(Warning):
    """
    Aviso emitido quando a troca de modelo apresenta incompatibilidades.

    Não é um erro: o gerador pode optar por forçar a troca mesmo com
    proporção, dimensões ou conjunto de campos diferentes.
    """

    pass


@dataclass
class Modelo:
    """
    Representa um modelo de certificado (PDF) disponível.

    Atributos:
        nome: Nome de exibição do modelo (nome do arquivo sem extensão).
        caminho: Caminho absoluto do arquivo do modelo.
        formato: Extensão do modelo em minúsculas (hoje, sempre `pdf`).
        largura: Largura da PRIMEIRA página, em pontos.
        altura: Altura da PRIMEIRA página, em pontos.
        paginas: Quantidade de páginas do PDF.
        campos: Dicionário de campos de renderização v1 (coordenadas em pt).
        dpi_aproximado: DPI declarado pelo PDF, se houver.
        metadados_padrao: True quando os campos vieram de
            `criar_config_padrao()` em vez do arquivo JSON.
        versao: Versão do schema do JSON (1 ou 2). Default 1.
        blocos: Dicionário de blocos v2 (parágrafos e linhas inline).
    """

    nome: str
    caminho: Path
    formato: str
    largura: float
    altura: float
    paginas: int = 1
    campos: dict[str, dict[str, Any]] = field(default_factory=dict)
    dpi_aproximado: int | None = None
    metadados_padrao: bool = True
    versao: int = 1
    blocos: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def resolucao(self) -> tuple[float, float]:
        """Dimensões da primeira página em pontos (largura, altura)."""
        return (self.largura, self.altura)

    @property
    def proporcao(self) -> float:
        """Proporção largura/altura da página."""
        if self.altura <= 0:
            return 0.0
        return self.largura / self.altura

    @property
    def caminho_config(self) -> Path:
        """Caminho do JSON de metadados associado ao modelo."""
        return self.caminho.with_suffix(".json")

    @property
    def tem_config_json(self) -> bool:
        """True se existe um arquivo JSON com os metadados do modelo."""
        return self.caminho_config.exists()

    def __str__(self) -> str:
        paginas = f"{self.paginas}p" if self.paginas != 1 else "1p"
        return f"{self.nome} [{self.formato.upper()}] {self.largura:g}x{self.altura:g}pt ({paginas})"


# ---------------------------------------------------------------------------
# Helpers internos
# ---------------------------------------------------------------------------
def _limpar_texto(valor: Any) -> str:
    """Converte qualquer valor em texto, tratando nulos e espaços nas bordas."""
    if valor is None:
        return ""
    return str(valor).strip()


def _normalizar_chave(chave: Any) -> str:
    """Normaliza a chave de um campo para comparação (minúsculas, sem espaços)."""
    return re.sub(r"[\s-]+", "_", _limpar_texto(chave).lower())


def _numero(valor: Any, padrao: float) -> float:
    """Converte um valor para float, com fallback tolerante a str/None."""
    try:
        return float(valor)
    except (TypeError, ValueError):
        return float(padrao)


def _inteiro(valor: Any, padrao: int) -> int:
    """Converte um valor para int, com fallback."""
    return int(_numero(valor, padrao))


def _booleano(valor: Any, padrao: bool = False) -> bool:
    """Converte um valor qualquer em bool de forma tolerante."""
    if valor is None:
        return padrao
    if isinstance(valor, bool):
        return valor
    return _limpar_texto(valor).lower() in ("true", "1", "sim", "s", "yes", "y", "on")


def _normalizar_ancora(ancora: Any) -> str:
    """Normaliza a âncora horizontal do texto para center/left/right."""
    texto = _limpar_texto(ancora).lower()
    if texto in ("left", "esquerda", "e"):
        return "left"
    if texto in ("right", "direita", "d"):
        return "right"
    return "center"


def _normalizar_cor(cor: Any) -> str:
    """Normaliza uma cor para o formato #RRGGBB."""
    texto = _limpar_texto(cor)
    if not texto:
        return "#212121"

    # Formato já canônico
    if re.fullmatch(r"#[0-9a-fA-F]{6}", texto):
        return texto.upper()

    # Tripla RGB: (12, 34, 56), "12,34,56" ou "#0C2238"
    partes = re.findall(r"\d+", texto)
    if len(partes) >= 3:
        r, g, b = (max(0, min(255, int(p))) for p in partes[:3])
        return f"#{r:02X}{g:02X}{b:02X}"

    return "#212121"


def _normalizar_fonte(fonte: Any) -> str:
    """Normaliza o campo de fonte: nome interno do PyMuPDF ou caminho de arquivo."""
    texto = _limpar_texto(fonte)
    if not texto:
        return FONTE_PADRAO
    # Nomes internos são curtos e sem separadores de caminho.
    if texto.lower() in FONTES_INTERNAS_PYMUPDF:
        return texto.lower()
    return texto


def _normalizar_campo(cfg: Any, x: float = 0.0, y: float = 0.0) -> dict[str, Any]:
    """
    Normaliza um dicionário de campo v1 para a estrutura esperada.

    Tolera valores "errados" vindos de um JSON editado à mão (strings, null,
    cores em RGB, âncoras em português) convertendo para o tipo correto.

    Args:
        cfg: Dicionário de configuração do campo (pode estar vazio/inválido).
        x: Valor padrão para a coordenada X.
        y: Valor padrão para a coordenada Y.

    Returns:
        dict[str, Any]: Campo normalizado.
    """
    if not isinstance(cfg, dict):
        cfg = {}

    return {
        "x": _numero(cfg.get("x"), x),
        "y": _numero(cfg.get("y"), y),
        "ancora": _normalizar_ancora(cfg.get("ancora")),
        "fonte": _normalizar_fonte(cfg.get("fonte")),
        "tamanho": max(4.0, _numero(cfg.get("tamanho"), 14.0)),
        "cor": _normalizar_cor(cfg.get("cor")),
        "negrito": _booleano(cfg.get("negrito")),
        "italico": _booleano(cfg.get("italico")),
    }


def _normalizar_alinhamento(alinhamento: Any) -> str:
    """Normaliza o alinhamento de um parágrafo para um dos valores aceitos."""
    texto = _limpar_texto(alinhamento).lower()
    if texto in ("justify", "justificado", "justificar"):
        return "justify"
    if texto in ("left", "esquerda"):
        return "left"
    if texto in ("right", "direita"):
        return "right"
    if texto in ("center", "centro", "centralizado"):
        return "center"
    return "justify"  # padrão para parágrafos de certificado


def _normalizar_mascara(cfg: Any) -> list[float] | None:
    """
    Normaliza a máscara opcional de um bloco (campo "mascara", schema v2).

    A máscara é um retângulo `[x0, y0, x1, y1]` em pontos que o gerador
    preenche de branco ANTES de escrever, servindo para apagar o texto
    impresso do template naquela região — o caso clássico de um bloco "linha"
    por cima de um placeholder como "[Nome e Cargo do Coordenador]".

    O campo é OPCIONAL e a ausência é preservada: quando o JSON não traz
    `mascara` (ou a traz inválida), a chave nem entra no bloco normalizado.
    Preencher um default aqui apagaria arte do certificado sem ninguém pedir.

    Args:
        cfg: Dicionário de configuração do bloco.

    Returns:
        list[float] | None: Retângulo com 4 floats, ou None quando o campo
        não existe ou não é uma lista/tupla de 4 números.
    """
    bruto = cfg.get("mascara")
    if not isinstance(bruto, (list, tuple)) or len(bruto) < 4:
        return None
    try:
        return [float(valor) for valor in bruto[:4]]
    except (TypeError, ValueError):
        return None


def _normalizar_bloco_paragrafo(cfg: Any) -> dict[str, Any]:
    """
    Normaliza um bloco do tipo 'paragrafo' (schema v2).

    `fonte` e `cor` só entram no dicionário quando o JSON realmente os declara.
    A ausência é preservada de propósito: o gerador usa a chave faltando como
    sinal para herdar fonte e cor do span do PDF original naquela região. Fillar
    um default aqui apagaria essa informação antes dela chegar ao gerador.

    `mascara` (opcional) também só entra quando existe: retângulo a ser
    pintado de branco no lugar do `retangulo`, para quem precisa apagar uma
    área maior do que a caixa de texto — ver `_normalizar_mascara()`.

    Args:
        cfg: Dicionário de configuração do bloco.

    Returns:
        dict[str, Any]: Bloco normalizado.
    """
    if not isinstance(cfg, dict):
        cfg = {}

    # Retângulo: [x0, y0, x1, y1] — fallback para posição neutra.
    retangulo_raw = cfg.get("retangulo", [0.0, 0.0, 100.0, 50.0])
    if isinstance(retangulo_raw, (list, tuple)) and len(retangulo_raw) >= 4:
        retangulo = [float(v) for v in retangulo_raw[:4]]
    else:
        retangulo = [0.0, 0.0, 100.0, 50.0]

    bloco: dict[str, Any] = {
        "tipo": "paragrafo",
        "retangulo": retangulo,
        "texto": _limpar_texto(cfg.get("texto")),
        "tamanho": max(4.0, _numero(cfg.get("tamanho"), 14.0)),
        "alinhamento": _normalizar_alinhamento(cfg.get("alinhamento")),
        "espacamento_linhas": max(0.5, _numero(cfg.get("espacamento_linhas"), 1.2)),
    }

    # Ausentes de propósito: o gerador herda do PDF original.
    if _limpar_texto(cfg.get("fonte")):
        bloco["fonte"] = _normalizar_fonte(cfg.get("fonte"))
    if _limpar_texto(cfg.get("cor")):
        bloco["cor"] = _normalizar_cor(cfg.get("cor"))

    mascara = _normalizar_mascara(cfg)
    if mascara is not None:
        bloco["mascara"] = mascara

    return bloco


def _normalizar_bloco_linha(cfg: Any) -> dict[str, Any]:
    """
    Normaliza um bloco do tipo 'linha' (schema v2 — equivalente ao campo v1
    mas com suporte a placeholder inline e campo 'texto').

    `fonte` e `cor` só entram no dicionário quando o JSON realmente os declara.
    Ver `_normalizar_bloco_paragrafo()` para o motivo.

    `mascara` (opcional) só entra quando existe — ver `_normalizar_mascara()`.
    É o campo que faz o bloco apagar o placeholder impresso do template (por
    exemplo "[Nome e Cargo do Coordenador]") antes de escrever o texto novo.

    Args:
        cfg: Dicionário de configuração do bloco.

    Returns:
        dict[str, Any]: Bloco normalizado.
    """
    if not isinstance(cfg, dict):
        cfg = {}

    bloco: dict[str, Any] = {
        "tipo": "linha",
        "x": _numero(cfg.get("x"), 0.0),
        "y": _numero(cfg.get("y"), 0.0),
        "ancora": _normalizar_ancora(cfg.get("ancora")),
        "texto": _limpar_texto(cfg.get("texto")),
        "tamanho": max(4.0, _numero(cfg.get("tamanho"), 14.0)),
    }

    if _limpar_texto(cfg.get("fonte")):
        bloco["fonte"] = _normalizar_fonte(cfg.get("fonte"))
    if _limpar_texto(cfg.get("cor")):
        bloco["cor"] = _normalizar_cor(cfg.get("cor"))

    mascara = _normalizar_mascara(cfg)
    if mascara is not None:
        bloco["mascara"] = mascara

    return bloco


def _normalizar_bloco_imagem(cfg: Any) -> dict[str, Any]:
    """
    Normaliza um bloco do tipo 'imagem' (schema v2).

    É o bloco da assinatura (ou de qualquer logotipo) do certificado. O
    caminho aceito é absoluto ou relativo à pasta de dados do usuário —
    ver `armazenamento.obter_pasta_dados()` — e é preservado como está, sem
    resolução aqui: quem resolve em tempo de geração é o gerador, porque o
    mesmo JSON serve a qualquer máquina (o `.exe` de um colega não enxerga
    o mesmo `C:\\` que a sua).

    `opacidade` entra sempre no dicionário (padrão 1.0 = opaca) porque ela
    não tem equivalente herdável: diferente de fonte e cor, o PDF original
    não tem o que dizer sobre a transparência de uma imagem que não existe
    nele.

    Args:
        cfg: Dicionário de configuração do bloco.

    Returns:
        dict[str, Any]: Bloco normalizado.
    """
    if not isinstance(cfg, dict):
        cfg = {}

    return {
        "tipo": "imagem",
        "caminho": _limpar_texto(cfg.get("caminho")),
        "x": _numero(cfg.get("x"), 0.0),
        "y": _numero(cfg.get("y"), 0.0),
        "largura": max(1.0, _numero(cfg.get("largura"), 150.0)),
        "ancora": _normalizar_ancora(cfg.get("ancora")),
        "opacidade": min(1.0, max(0.0, _numero(cfg.get("opacidade"), 1.0))),
    }


def _normalizar_bloco(chave: str, cfg: Any) -> dict[str, Any]:
    """
    Normaliza um bloco v2 de acordo com seu campo 'tipo'.

    Args:
        chave: Identificador do bloco (usado em mensagens de erro).
        cfg: Dicionário bruto do bloco.

    Returns:
        dict[str, Any]: Bloco normalizado.

    Raises:
        ValueError: Se o tipo não for reconhecido.
    """
    if not isinstance(cfg, dict):
        raise ValueError(f"Bloco '{chave}' deve ser um dicionário, recebido: {type(cfg).__name__}")

    tipo = _limpar_texto(cfg.get("tipo")).lower()
    if tipo == "paragrafo":
        return _normalizar_bloco_paragrafo(cfg)
    if tipo == "linha":
        return _normalizar_bloco_linha(cfg)
    if tipo == "imagem":
        return _normalizar_bloco_imagem(cfg)

    raise ValueError(
        f"Tipo de bloco desconhecido em '{chave}': '{tipo}'. "
        "Valores aceitos: 'paragrafo', 'linha', 'imagem'."
    )


def _coletar_arquivos_modelo(pasta: Path, ignorar_temporarios: bool = True) -> Iterator[Path]:
    """
    Itera sobre os PDFs de modelo válidos na pasta.

    Args:
        pasta: Pasta de templates.
        ignorar_temporarios: Quando True, pula arquivos iniciados por `_`.

    Yields:
        Path: Caminho de cada PDF encontrado.
    """
    try:
        itens = sorted(pasta.iterdir(), key=lambda p: p.name.lower())
    except (OSError, PermissionError):
        return

    for item in itens:
        if not item.is_file():
            continue

        if PADRAO_ARQUIVO_IGNORADO.match(item.name):
            continue

        if ignorar_temporarios and PREFIXO_ARQUIVO_IGNORADO.match(item.name):
            continue

        if item.suffix.lower() in EXTENSOES_MODELO:
            yield item


def _extrair_geometria(caminho: Path) -> tuple[float, float, int, int | None]:
    """
    Lê a geometria da primeira página do PDF com PyMuPDF.

    Args:
        caminho: Caminho do arquivo PDF.

    Returns:
        tuple[float, float, int, int | None]: Tupla
        `(largura_pt, altura_pt, total_de_paginas, dpi_aproximado)`.
        O DPI é None quando o PDF não declara a informação.

    Raises:
        ValueError: Se o PDF estiver corrompido ou não for um PDF válido.
    """
    try:
        with pymupdf.open(str(caminho)) as documento:
            paginas = int(documento.page_count)
            pagina = documento.load_page(0)
            retangulo = pagina.rect

            largura = float(retangulo.width)
            altura = float(retangulo.height)

            dpi = _detectar_dpi(pagina)

            return largura, altura, paginas, dpi
    except Exception as erro:  # noqa: BLE001 - erro do arquivo, não do código
        raise ValueError(f"Erro ao ler o PDF do modelo: {caminho}\nDetalhe: {erro}") from erro


def _detectar_dpi(pagina: Any) -> int | None:
    """
    Tenta descobrir o DPI declarado pelo PDF a partir das imagens embutidas.

    O PyMuPDF não expõe um "DPI da página" — um PDF é um sistema vetorial, e a
    resolução só aparece ligada às imagens que ele contém. Quando a primeira
    página não tem imagens, não há o que detectar.

    Args:
        pagina: Primeira página do documento.

    Returns:
        int | None: DPI declarado pela primeira imagem da página, ou None.
    """
    # `get_image_info()` devolve dicts com "xres"/"yres" (pixels por polegada).
    # Já `get_images()` devolveria tuplas com o xref na posição 0 — cuidado.
    try:
        for info in pagina.get_image_info():
            for chave in ("xres", "yres"):
                valor = _numero(info.get(chave), 0)
                if 24 <= valor <= 2400:
                    return int(valor)
    except Exception:
        pass

    return None


def _resolver_nome_modelo(
    nome: str | Path,
    pasta: Path,
    ignorar_temporarios: bool = True,
) -> Path:
    """
    Resolve um nome de modelo (com ou sem `.pdf`) para um caminho único.

    A busca acontece em três passos:
        1) Caminho completo já existente no disco.
        2) Correspondência exata do basename dentro da pasta de templates.
        3) Correspondência por prefixo único (ex.: "evento" -> "evento_2026").

    Args:
        nome: Nome do modelo ou caminho do arquivo.
        pasta: Pasta de templates.
        ignorar_temporarios: Quando False, também considera arquivos com
            prefixo `_` (usado pelo bloco de teste para carregar `_teste`).

    Returns:
        Path: Caminho absoluto do modelo encontrado.

    Raises:
        FileNotFoundError: Se nenhum modelo corresponder.
        ValueError: Se houver mais de uma correspondência (nome ambíguo).
    """
    candidato = Path(nome)
    tem_extensao = candidato.suffix.lower() in EXTENSOES_MODELO

    # 1) Caminho já existente no disco.
    if tem_extensao and candidato.exists():
        return candidato.resolve()

    # 2) Arquivo com o mesmo nome dentro da pasta de templates.
    if tem_extensao:
        na_pasta = (pasta / candidato.name).resolve()
        if na_pasta.exists():
            return na_pasta

    base = _limpar_texto(candidato.stem).lower()
    arquivos = list(_coletar_arquivos_modelo(pasta, ignorar_temporarios=ignorar_temporarios))

    # 3a) Correspondência exata do basename.
    exatos = [a.resolve() for a in arquivos if a.stem.lower() == base]
    if len(exatos) == 1:
        return exatos[0]
    if len(exatos) > 1:
        nomes = ", ".join(sorted(a.name for a in exatos))
        raise ValueError(f"Nome ambíguo para o modelo '{nome}': {nomes}")

    # 3b) Correspondência por prefixo único.
    prefixos = [a.resolve() for a in arquivos if a.stem.lower().startswith(base)]
    if len(prefixos) == 1:
        return prefixos[0]
    if len(prefixos) > 1:
        nomes = ", ".join(sorted(a.name for a in prefixos))
        raise ValueError(
            f"Nome ambíguo para o modelo '{nome}': {nomes}\n"
            "Informe o nome completo do modelo."
        )

    raise FileNotFoundError(f"Modelo não encontrado: {nome}\nProcurado em: {pasta}")


def _mesclar_campos(padrao: dict[str, dict[str, Any]], custom: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """
    Faz merge profundo dos campos v1: o JSON sobrescreve o padrão.

    Campos presentes só no JSON são adicionados; campos só do padrão que não
    aparecem no JSON continuam com os valores padrão.

    Args:
        padrao: Configuração gerada por `criar_config_padrao`.
        custom: Bloco "campos" lido do JSON do modelo.

    Returns:
        dict[str, dict[str, Any]]: Campos mesclados e normalizados.
    """
    resultado: dict[str, dict[str, Any]] = {
        chave: dict(cfg) for chave, cfg in padrao.items()
    }

    for chave, cfg in (custom or {}).items():
        chave_norm = _normalizar_chave(chave)

        if chave_norm in resultado:
            mesclado = dict(resultado[chave_norm])
            if isinstance(cfg, dict):
                mesclado.update(cfg)
            resultado[chave_norm] = _normalizar_campo(mesclado)
        else:
            # Campo novo definido apenas no JSON.
            resultado[chave_norm] = _normalizar_campo(cfg)

    return resultado


def _carregar_json_config(caminho_json: Path) -> dict[str, Any]:
    """
    Carrega e valida o JSON de metadados do modelo.

    Args:
        caminho_json: Caminho do arquivo JSON.

    Returns:
        dict[str, Any]: Conteúdo do JSON.

    Raises:
        ValueError: Se o JSON estiver malformado ou não for um objeto.
    """
    try:
        with caminho_json.open("r", encoding="utf-8") as arquivo:
            dados = json.load(arquivo)
    except json.JSONDecodeError as erro:
        raise ValueError(f"JSON de metadados inválido: {caminho_json}\nDetalhe: {erro}") from erro
    except OSError as erro:
        raise ValueError(f"Erro ao ler o JSON de metadados: {caminho_json}\nDetalhe: {erro}") from erro

    if not isinstance(dados, dict):
        raise ValueError(f"O JSON de metadados deve conter um objeto: {caminho_json}")

    return dados


def _comparar_modelos(atual: "Modelo | None", novo: "Modelo") -> list[str]:
    """
    Compara dois modelos e devolve a lista de incompatibilidades encontradas.

    Regras (todas opcionais —Trocar o modelo é permitido mesmo com avisos):
        a) Proporção (aspect ratio) difere em mais de 5%.
        b) Alguma dimensão cai mais de 20%.
        c) O conjunto de chaves de blocos (v2) ou campos (v1) difere.

    Nota: quando os modelos têm versões diferentes (um v1, outro v2), emite
    aviso sobre a mudança de schema mas não bloqueia a troca.

    Args:
        atual: Modelo em uso, ou None na primeira seleção.
        novo: Modelo recém-carregado.

    Returns:
        list[str]: Mensagens de aviso (vazia quando tudo compatível).
    """
    if atual is None:
        return []

    avisos: list[str] = []

    # (a) Proporção
    if atual.altura > 0 and novo.altura > 0 and atual.proporcao > 0:
        delta = abs(novo.proporcao - atual.proporcao) / atual.proporcao
        if delta > TOLERANCIA_PROPORCAO:
            avisos.append(
                f"proporção difere em {delta * 100:.1f}% "
                f"({atual.largura:g}x{atual.altura:g}pt vs {novo.largura:g}x{novo.altura:g}pt)"
            )

    # (b) Queda de dimensão
    for rotulo, dim_atual, dim_novo in (
        ("largura", atual.largura, novo.largura),
        ("altura", atual.altura, novo.altura),
    ):
        if dim_atual > 0:
            queda = (dim_atual - dim_novo) / dim_atual
            if queda > TOLERANCIA_REDUCAO_RESOLUCAO:
                avisos.append(
                    f"{rotulo} caiu {queda * 100:.1f}% "
                    f"({dim_atual:g}pt → {dim_novo:g}pt, acima do limite de 20%)"
                )

    # (c) Conjunto de chaves — compara blocos (v2) ou campos (v1) conforme versão.
    if atual.versao != novo.versao:
        avisos.append(
            f"schema mudou de v{atual.versao} para v{novo.versao}; "
            "verifique a compatibilidade dos placeholders"
        )
    elif novo.versao == 2:
        # v2: compara conjuntos de chaves de blocos.
        chaves_atual = set(atual.blocos)
        chaves_novo = set(novo.blocos)
        removidos = sorted(chaves_atual - chaves_novo)
        adicionados = sorted(chaves_novo - chaves_atual)
        if removidos:
            avisos.append(f"blocos ausentes no novo modelo: {', '.join(removidos)}")
        if adicionados:
            avisos.append(f"blocos novos no novo modelo: {', '.join(adicionados)}")
    else:
        # v1: compara conjunto de campos.
        campos_atual = set(atual.campos)
        campos_novo = set(novo.campos)
        removidos = sorted(campos_atual - campos_novo)
        adicionados = sorted(campos_novo - campos_atual)
        if removidos:
            avisos.append(f"campos ausentes no novo modelo: {', '.join(removidos)}")
        if adicionados:
            avisos.append(f"campos novos no novo modelo: {', '.join(adicionados)}")

    return avisos


def _emitir_avisos(avisos: list[str]) -> None:
    """Emite cada aviso usando `warnings.warn` com a classe `AvisoModelo`."""
    for mensagem in avisos:
        warnings.warn(f"[Modelo] {mensagem}", AvisoModelo, stacklevel=3)


def _pastas_fontes_sistema() -> list[Path]:
    """Lista as pastas de fontes do sistema operacional, se existirem."""
    candidatas: list[Path] = []

    if sys.platform == "win32":
        raiz = os.environ.get("WINDIR") or "C:\\Windows"
        candidatas.append(Path(raiz) / "Fonts")
        candidatas.append(Path.home() / "AppData" / "Local" / "Microsoft" / "Windows" / "Fonts")
    elif sys.platform == "darwin":
        candidatas.extend([Path("/Library/Fonts"), Path("/System/Library/Fonts")])
    else:
        candidatas.extend(
            [
                Path("/usr/share/fonts"),
                Path("/usr/local/share/fonts"),
                Path.home() / ".fonts",
                Path.home() / ".local" / "share" / "fonts",
            ]
        )

    return [p for p in candidatas if p.is_dir()]


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------
def obter_pasta_templates() -> Path:
    """
    Retorna a pasta de modelos do usuário.

    Nome antigo mantido porque é o termo que todo o resto do código já usa.
    A pasta em si é a `modelos/` dentro da pasta de dados do usuário
    (`armazenamento.obter_pasta_modelos()`), e não mais a `templates/` do
    projeto: num `.exe` empacotado com PyInstaller aquela pasta é somente
    leitura e some a cada execução.

    A pasta é sempre criada, então este função não levanta
    `FileNotFoundError`. Os modelos chegam nela pela importação feita na
    interface ou pela migração automática do primeiro start.

    Returns:
        Path: Caminho absoluto da pasta de modelos, já criada.
    """
    return obter_pasta_modelos()


def criar_config_padrao(nome: str, largura: float, altura: float) -> dict[str, Any]:
    """
    Cria uma configuração padrão no schema v2 para um modelo PDF.

    Gera um único bloco 'corpo' do tipo 'paragrafo' centralizado na página,
    com um texto genérico contendo os placeholders mais comuns.

    O retângulo do bloco ocupa de 10% a 90% da largura e de 35% a 65% da
    altura da página, garantindo um posicionamento neutro e legível.

    Args:
        nome: Nome do modelo (reservado para uso futuro em templates).
        largura: Largura da página em pontos.
        altura: Altura da página em pontos.

    Returns:
        dict[str, Any]: Configuração v2 completa com chave 'versao' e 'blocos'.
    """
    x0 = largura * 0.10
    y0 = altura * 0.35
    x1 = largura * 0.90
    y1 = altura * 0.65

    return {
        "versao": 2,
        "blocos": {
            "corpo": {
                "tipo": "paragrafo",
                "retangulo": [x0, y0, x1, y1],
                "texto": (
                    "Certificamos que {nome} participou do evento '{palestra}' "
                    "em {data_evento} com carga horária de {carga_horaria}."
                ),
                "fonte": "tiro",
                "tamanho": 14.0,
                "cor": "#000000",
                "alinhamento": "justify",
                "espacamento_linhas": 1.3,
            }
        },
    }


def listar_modelos(
    pasta: str | Path | None = None,
    ignorar_temporarios: bool = True,
) -> list[str]:
    """
    Lista os modelos (PDFs) disponíveis na pasta de templates.

    Por padrão ignora arquivos ocultos (`.`) e temporários (`_`), como
    `_teste.pdf`. Passe `ignorar_temporarios=False` para incluí-los — é o que
    o bloco de teste deste módulo usa para validar o arquivo temporário.

    Args:
        pasta: Pasta de modelos. Se None, usa `obter_pasta_templates()`.
        ignorar_temporarios: Se True (padrão), oculta arquivos com prefixo `_`.

    Returns:
        list[str]: Nomes dos arquivos (basename), ordenados alfabeticamente
        sem diferenciar maiúsculas de minúsculas.
    """
    pasta_templates = Path(pasta) if pasta else obter_pasta_templates()
    nomes = [
        arquivo.name
        for arquivo in _coletar_arquivos_modelo(pasta_templates, ignorar_temporarios)
    ]

    return sorted(nomes, key=lambda n: n.lower())


def carregar_modelo(nome: str | Path) -> "Modelo":
    """
    Carrega um modelo PDF a partir do nome (com ou sem extensão) ou caminho.

    Usa a PRIMEIRA página do PDF para dimensões e metadados. Se o arquivo tiver
    mais páginas, emite `AvisoModelo` e segue com a primeira.

    Detecção de versão do schema:
        - JSON com "versao": 2 e "blocos" → carrega como v2.
        - JSON com "campos"               → carrega como v1.
        - Sem JSON                        → gera configuração padrão v2.

    Args:
        nome: Nome do modelo ou caminho do arquivo PDF.

    Returns:
        Modelo: Modelo carregado, com dimensões em PONTOS.

    Raises:
        FileNotFoundError: Se o modelo não existir.
        ValueError: Se o nome for ambíguo, o PDF estiver corrompido ou as
            dimensões forem suspeitas (menores que 50 pt).
    """
    pasta_templates = obter_pasta_templates()
    # `ignorar_temporarios=False` permite carregar `_teste`, que é ocultado
    # da listagem por ser um arquivo temporário.
    caminho = _resolver_nome_modelo(nome, pasta_templates, ignorar_temporarios=False)

    largura, altura, paginas, dpi = _extrair_geometria(caminho)

    # Documentos com mais de uma página usam apenas a primeira.
    if paginas > 1:
        warnings.warn(
            f"[Modelo] template com {paginas} páginas; usando apenas a primeira",
            AvisoModelo,
            stacklevel=2,
        )

    if largura <= 50 or altura <= 50:
        raise ValueError(
            f"Modelo com dimensões suspeitas: {largura:g}x{altura:g}pt ({caminho.name})"
        )

    caminho_json = caminho.with_suffix(".json")
    metadados_padrao = True

    # Valores default: v2 gerado automaticamente.
    config_padrao = criar_config_padrao(caminho.stem, largura, altura)
    versao: int = config_padrao["versao"]
    campos: dict[str, dict[str, Any]] = {}
    blocos: dict[str, dict[str, Any]] = {
        k: _normalizar_bloco(k, v) for k, v in config_padrao["blocos"].items()
    }

    if caminho_json.exists():
        dados = _carregar_json_config(caminho_json)
        metadados_padrao = False

        # O JSON tem prioridade sobre o DPI detectado no arquivo.
        dpi_json = dados.get("dpi_aproximado")
        if dpi_json is not None:
            dpi_detectado = _inteiro(dpi_json, 0)
            dpi = dpi_detectado if dpi_detectado > 0 else None

        versao_json = _inteiro(dados.get("versao", 0), 0)

        if versao_json == 2 and isinstance(dados.get("blocos"), dict):
            # Schema v2: carrega blocos.
            versao = 2
            campos = {}
            blocos = {
                chave: _normalizar_bloco(chave, cfg)
                for chave, cfg in dados["blocos"].items()
            }
        elif isinstance(dados.get("campos"), dict):
            # Schema v1: carrega campos posicionais.
            versao = 1
            # Para v1, cria base de campos padrão v1 a partir das posições absolutas.
            campos_base = _criar_campos_padrao_v1(largura, altura)
            campos = _mesclar_campos(campos_base, dados["campos"])
            blocos = {}
        else:
            # JSON sem 'campos' nem 'blocos' v2 reconhecidos: mantém v2 padrão.
            pass

    return Modelo(
        nome=caminho.stem,
        caminho=caminho,
        formato=caminho.suffix.lower().lstrip("."),
        largura=largura,
        altura=altura,
        paginas=paginas,
        campos=campos,
        dpi_aproximado=dpi,
        metadados_padrao=metadados_padrao,
        versao=versao,
        blocos=blocos,
    )


def trocar_modelo(nome_atual: "str | Modelo", nome_novo: str) -> "Modelo":
    """
    Troca o modelo ativo, validando a compatibilidade com o atual.

    A troca é conceitual: carrega o novo modelo e emite `AvisoModelo` quando
    houver incompatibilidade de proporção, dimensões ou conjunto de blocos/campos.
    NÃO levanta ValueError nesses casos — o objetivo é permitir forçar.

    Quando os modelos têm versões de schema diferentes (v1 vs v2), um aviso
    adicional é emitido sobre a mudança de estrutura de dados.

    Args:
        nome_atual: Modelo em uso (instância `Modelo` ou nome). Pode ser vazio.
        nome_novo: Nome, caminho ou prefixo único do novo modelo.

    Returns:
        Modelo: Novo modelo ativo, mesmo que tenha havido avisos.

    Raises:
        FileNotFoundError: Se o novo modelo não existir.
        ValueError: Se o nome do novo modelo for ambíguo ou o PDF for inválido.
    """
    # Modelo atual: instância pronta ou nome a carregar.
    modelo_atual: Modelo | None = None
    if isinstance(nome_atual, Modelo):
        modelo_atual = nome_atual
    elif nome_atual:
        try:
            modelo_atual = carregar_modelo(nome_atual)
        except (FileNotFoundError, ValueError):
            # Um modelo ativo inválido não deve impedir a troca.
            modelo_atual = None

    modelo_novo = carregar_modelo(nome_novo)

    avisos = _comparar_modelos(modelo_atual, modelo_novo)
    if avisos:
        _emitir_avisos(avisos)

    return modelo_novo


def salvar_config_modelo(modelo: "Modelo") -> str:
    """
    Persiste a configuração de renderização do modelo em um JSON ao lado do PDF.

    Detecta automaticamente a versão do schema e serializa no formato correto:
        - v2: serializa 'versao' e 'blocos'.
        - v1: serializa 'campos' (formato legado).

    Novo JSON gerado pela GUI é sempre v2.

    Grava em `basename.json` com `indent=2`, `ensure_ascii=False` e quebra de
    linha final POSIX (`\\n`). Antes de sobrescrever, o JSON anterior é movido
    para `.json.bak`.

    Args:
        modelo: Modelo cuja configuração será salva.

    Returns:
        str: Caminho absoluto do JSON gravado.

    Raises:
        ValueError: Se não for possível escrever o arquivo.
    """
    caminho_json = modelo.caminho_config
    caminho_json.parent.mkdir(parents=True, exist_ok=True)

    # Backup do JSON anterior antes de sobrescrever.
    caminho_bak = caminho_json.with_suffix(".json.bak")
    if caminho_json.exists():
        caminho_bak.unlink(missing_ok=True)
        caminho_json.replace(caminho_bak)

    if modelo.versao == 2:
        # Schema v2: serializa blocos.
        dados: dict[str, Any] = {
            "versao": 2,
            "blocos": modelo.blocos,
        }
    else:
        # Schema v1: serializa campos posicionais (retrocompatibilidade).
        dados = {"campos": modelo.campos}

    if modelo.dpi_aproximado:
        dados["dpi_aproximado"] = modelo.dpi_aproximado

    try:
        with caminho_json.open("w", encoding="utf-8", newline="\n") as arquivo:
            json.dump(dados, arquivo, indent=2, ensure_ascii=False)
            arquivo.write("\n")
    except OSError as erro:
        raise ValueError(f"Erro ao salvar as configurações do modelo: {caminho_json}\nDetalhe: {erro}") from erro

    return str(caminho_json)


def _calcular_dpi_preview(
    largura_pt: float,
    altura_pt: float,
    largura_max: int,
    altura_max: int | None = None,
) -> float:
    """
    Calcula o DPI que faz a página caber nos limites pedidos.

    O PDF é medido em PONTOS e `page.get_pixmap(dpi=...)` devolve pixels. Como
    **72 pt = 1 polegada**, a conversão entre as duas unidades passa por 72:
    a largura em pixels é `largura_pt * dpi / 72`. Para que a largura fique em
    `largura_max`, o DPI alvo é `largura_max * 72 / largura_pt` — ou seja,
    `(largura_max / largura_pt) * 72`. Sem esse `* 72`, o DPI sai ~1 em vez de
    ~72 e o preview vira um borrão de poucos pixels.

    Com `altura_max`, o DPI é reduzido na mesma proporção para que a altura
    também caiba. O resultado é limitado por um teto (memória) e um piso
    (legibilidade).

    Args:
        largura_pt: Largura da página em pontos.
        altura_pt: Altura da página em pontos.
        largura_max: Largura máxima desejada, em pixels.
        altura_max: Altura máxima desejada em pixels, ou None para não limite.

    Returns:
        float: DPI a ser repassado para `get_pixmap`.

    Raises:
        ValueError: Se `largura_pt` ou `altura_pt` não forem positivas.
    """
    if largura_pt <= 0 or altura_pt <= 0:
        raise ValueError(
            f"Página com dimensões inválidas: {largura_pt:g}x{altura_pt:g}pt"
        )

    dpi = (largura_max / largura_pt) * PONTOS_POR_POLEGADA

    if altura_max is not None:
        dpi = min(dpi, (altura_max / altura_pt) * PONTOS_POR_POLEGADA)

    return max(DPI_MINIMO_PREVIEW, min(DPI_MAXIMO_PREVIEW, dpi))


def gerar_preview(
    modelo: "Modelo",
    largura_max: int = 800,
    altura_max: int | None = None,
):
    """
    Gera uma miniatura do modelo em memória, para exibir na interface.

    Rasteriza a primeira página com `page.get_pixmap` e converte o resultado
    para `PIL.Image`. Nada é gravado em disco.

    O DPI é calculado para que a página caiba em `largura_max` (e em
    `altura_max`, quando informado), preservando a proporção. **72 pt = 1
    polegada**, então a fórmula multiplica a escala por 72 para converter os
    pontos da página em pixels na DPI alvo.

    Args:
        modelo: Modelo cujo preview será gerado.
        largura_max: Largura máxima (em pixels) do preview.
        altura_max: Altura máxima (em pixels) do preview, ou None para deixar a
            altura fluir a partir da largura.

    Returns:
        PIL.Image.Image: Imagem RGB com o preview do modelo.

    Raises:
        ValueError: Se `largura_max` não for positivo, se a página tiver
            dimensões inválidas, ou se o PDF não puder ser aberto/rasterizado.
        RuntimeError: Se a imagem resultante for estreita demais, o que indica
            que o cálculo do DPI quebrou.
    """
    # Import tardio: Pillow só é necessário para o preview.
    from PIL import Image  # pylint: disable=import-outside-toplevel

    if largura_max <= 0:
        raise ValueError(f"largura_max deve ser positiva, recebido: {largura_max}")

    if altura_max is not None and altura_max <= 0:
        raise ValueError(f"altura_max deve ser positiva, recebido: {altura_max}")

    try:
        with pymupdf.open(str(modelo.caminho)) as documento:
            pagina = documento.load_page(0)
            retangulo = pagina.rect

            # As dimensões reais da página têm precedence sobre as do modelo:
            # o PDF aberto é a fonte da verdade.
            largura_pt = float(retangulo.width)
            altura_pt = float(retangulo.height)

            dpi_calculado = _calcular_dpi_preview(largura_pt, altura_pt, largura_max, altura_max)

            # `get_pixmap` só aceita DPI inteira.
            dpi = int(round(dpi_calculado))

            pixmap = pagina.get_pixmap(dpi=dpi, alpha=False)

            # `Image.frombytes` evita passar por PNG e por `pixmap.pil_image()`.
            imagem = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)

    except ValueError:
        raise
    except Exception as erro:  # noqa: BLE001 - erro do arquivo, não do código
        raise ValueError(
            f"Erro ao gerar o preview do modelo: {modelo.caminho}\nDetalhe: {erro}"
        ) from erro

    # Guarda-corpo: uma miniatura de poucos pixels é sempre bug de cálculo, e
    # exibir isso na interface não ajuda ninguém a descobrir por quê.
    if imagem.width < LARGURA_MINIMA_PREVIEW:
        raise RuntimeError(
            f"Preview gerado com largura insuficiente: {imagem.width}x{imagem.height} px.\n"
            f"Parâmetros: largura_max={largura_max}, altura_max={altura_max}, "
            f"página={largura_pt:g}x{altura_pt:g}pt, dpi={dpi:g}."
        )

    return imagem


def resolver_fonte(nome_logico: str) -> str:
    """
    Resolve o campo `fonte` de um certificado para um valor utilizável.

    Aceita:
        - Nome interno do PyMuPDF ("helv", "tiro", "cour", "symb", "zadb"),
          devolvido como está (minúsculo).
        - Caminho absoluto `.ttf`/`.otf`/`.ttc`, validado quanto à existência.
        - Nome lógico de fonte ("arial", "DejaVuSans"), procurado primeiro na
          pasta `fontes/` da pasta de dados do usuário e depois nas fontes do
          sistema.

    Args:
        nome_logico: Valor do campo "fonte".

    Returns:
        str: Nome interno do PyMuPDF ou caminho absoluto do arquivo de fonte.

    Raises:
        FileNotFoundError: Se a fonte não for localizada, com a lista de
        locais tentados na mensagem.
    """
    nome = _limpar_texto(nome_logico)

    if not nome:
        raise FileNotFoundError("Nome de fonte não informado.")

    # 1) Fonte interna do PyMuPDF: devolvida como está.
    if nome.lower() in FONTES_INTERNAS_PYMUPDF:
        return nome.lower()

    # 2) Caminho absoluto informado direto.
    if Path(nome).suffix.lower() in EXTENSOES_FONTE and Path(nome).is_file():
        return str(Path(nome).resolve())

    caminho_relativo = Path(nome)
    if caminho_relativo.suffix.lower() in EXTENSOES_FONTE and caminho_relativo.is_file():
        return str(caminho_relativo.resolve())

    base = caminho_relativo.stem.lower()
    sufixo = caminho_relativo.suffix.lower()

    # 3) Pasta de fontes do usuário.
    pasta_fontes = obter_pasta_fontes()
    if pasta_fontes.is_dir():
        for arquivo in sorted(pasta_fontes.rglob("*")):
            if not arquivo.is_file():
                continue
            if arquivo.suffix.lower() not in EXTENSOES_FONTE:
                continue
            if arquivo.stem.lower() == base:
                return str(arquivo.resolve())

    # 4) Fontes do sistema.
    for pasta in _pastas_fontes_sistema():
        try:
            for arquivo in pasta.rglob("*"):
                if not arquivo.is_file() or arquivo.suffix.lower() not in EXTENSOES_FONTE:
                    continue

                nome_arquivo = arquivo.stem.lower()
                # Casamento exato primeiro; depois, porContainção do nome lógico.
                if nome_arquivo == base:
                    return str(arquivo.resolve())
                if sufixo and arquivo.name.lower() == f"{base}{sufixo}":
                    return str(arquivo.resolve())
                if base in nome_arquivo:
                    return str(arquivo.resolve())
        except (OSError, PermissionError):
            continue

    tentados = ", ".join(str(p) for p in _pastas_fontes_sistema())
    raise FileNotFoundError(
        f"Fonte não encontrada: '{nome}'\n"
        f"Tentado como fonte interna do PyMuPDF: {', '.join(sorted(FONTES_INTERNAS_PYMUPDF))}\n"
        f"Tentado como caminho relativo/absoluto: {nome}\n"
        f"Tentado na pasta de fontes do usuário: {pasta_fontes}\n"
        f"Tentado nas fontes do sistema: {tentados}"
    )


def detectar_retangulo_paragrafo(
    caminho_pdf: str | Path,
    trecho_inicio: str,
    trecho_fim: str | None = None,
) -> list[float]:
    """
    Detecta o retângulo delimitador de um parágrafo em um PDF.

    Usa `page.search_for(trecho_inicio)` para encontrar o início do trecho
    e, opcionalmente, `page.search_for(trecho_fim)` para o fim. O retângulo
    resultante é a união dos dois bbox com um padding de 2 pt.

    Útil para configurar o `retangulo` de um bloco 'paragrafo' no schema v2,
    apontando a ferramenta para a região exata do texto no template PDF.

    Args:
        caminho_pdf: Caminho do arquivo PDF a ser inspecionado.
        trecho_inicio: Trecho de texto que marca o início do parágrafo.
            Deve ser único na página ou ao menos o primeiro match é usado.
        trecho_fim: Trecho de texto que marca o fim do parágrafo.
            Se None, o retângulo é baseado apenas no trecho_inicio.

    Returns:
        list[float]: Retângulo ``[x0, y0, x1, y1]`` em pontos, com padding
        de 2 pt em cada borda.

    Raises:
        ValueError: Se `trecho_inicio` não for encontrado na primeira página,
            ou se `trecho_fim` for fornecido e não encontrado.
        FileNotFoundError: Se o arquivo PDF não existir.
    """
    caminho = Path(caminho_pdf)
    if not caminho.exists():
        raise FileNotFoundError(f"Arquivo PDF não encontrado: {caminho}")

    PADDING = 2.0

    try:
        with pymupdf.open(str(caminho)) as documento:
            pagina = documento.load_page(0)

            # --- Busca do trecho de início ---
            resultados_inicio = pagina.search_for(trecho_inicio)
            if not resultados_inicio:
                raise ValueError(
                    f"Trecho de início não encontrado na primeira página do PDF.\n"
                    f"Trecho buscado: {trecho_inicio!r}\n"
                    f"Arquivo: {caminho}"
                )

            rect_inicio = resultados_inicio[0]
            x0 = float(rect_inicio.x0)
            y0 = float(rect_inicio.y0)
            x1 = float(rect_inicio.x1)
            y1 = float(rect_inicio.y1)

            # --- Busca do trecho de fim (opcional) ---
            if trecho_fim is not None:
                resultados_fim = pagina.search_for(trecho_fim)
                if not resultados_fim:
                    raise ValueError(
                        f"Trecho de fim não encontrado na primeira página do PDF.\n"
                        f"Trecho buscado: {trecho_fim!r}\n"
                        f"Arquivo: {caminho}"
                    )

                rect_fim = resultados_fim[0]
                x0 = min(x0, float(rect_fim.x0))
                y0 = min(y0, float(rect_fim.y0))
                x1 = max(x1, float(rect_fim.x1))
                y1 = max(y1, float(rect_fim.y1))

    except (ValueError, FileNotFoundError):
        raise
    except Exception as erro:  # noqa: BLE001
        raise ValueError(
            f"Erro ao inspecionar o PDF: {caminho}\nDetalhe: {erro}"
        ) from erro

    return [x0 - PADDING, y0 - PADDING, x1 + PADDING, y1 + PADDING]


def _mapear_fonte_pdf(nome_pdf: str) -> str:
    """
    Mapeia nome de fonte extraído do PDF para nome interno do PyMuPDF.

    Args:
        nome_pdf: Nome da fonte conforme aparece em get_text("dict").

    Returns:
        str: Nome interno ("tiro", "helv", "cour", "symb", "zadb").
    """
    nome = (nome_pdf or "").strip()
    n = nome.lower()
    if any(k in n for k in ("times", "times-new", "timesroman", "nimbusrom", "liberationserif", "dejavuserif", "bookman")):
        return "tiro"
    if any(k in n for k in ("helvetica", "arial", "nimbus sans", "nimbussans", "liberationsans", "dejavusans", "verdana", "calibri", "lato", "inter", "roboto", "source sans", "opensans")):
        return "helv"
    if any(k in n for k in ("courier", "nimbus mono", "liberationmono", "dejavumono", "consola", "monaco")):
        return "cour"
    if any(k in n for k in ("symbol", "zapfdingbats", "dings", "wingding")):
        return "symb"
    print(f"[AVISO] Fonte do PDF não reconhecida: {nome_pdf!r}. Usando 'helv'.", file=sys.stderr)
    return "helv"


def detectar_estilo_em(pdf_path: str, retangulo: list[float]) -> dict:
    """
    Detecta estilo (fonte, tamanho, cor) a partir de spans no PDF que intersectam o retângulo.

    Args:
        pdf_path: Caminho do PDF a analisar.
        retangulo: [x0, y0, x1, y1] em pontos.

    Returns:
        dict: {"fonte": str, "tamanho": float, "cor": "#RRGGBB"} do PRIMEIRO span encontrado,
              ou {} se nenhum span for encontrado na região.
    """
    try:
        caminho = Path(pdf_path)
        if not caminho.is_file():
            return {}
        with pymupdf.open(str(caminho)) as doc:
            if doc.page_count == 0:
                return {}
            pg = doc.load_page(0)
            rect = pymupdf.Rect(*retangulo[:4])
            d = pg.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)
            for bl in d.get("blocks", []):
                for ln in bl.get("lines", []):
                    for sp in ln.get("spans", []):
                        bbox = sp.get("bbox")
                        if bbox is None or len(bbox) < 4:
                            continue
                        if pymupdf.Rect(bbox).intersects(rect):
                            fonte_interna = _mapear_fonte_pdf(sp.get("font", ""))
                            tam = float(sp.get("size", 14.0))
                            cor_int = sp.get("color", 0)
                            if isinstance(cor_int, (tuple, list)):
                                r, g, b = int(cor_int[0]*255+0.5), int(cor_int[1]*255+0.5), int(cor_int[2]*255+0.5)
                            else:
                                v = int(cor_int) & 0xFFFFFF
                                r = (v >> 16) & 0xFF
                                g = (v >> 8) & 0xFF
                                b = v & 0xFF
                            return {"fonte": fonte_interna, "tamanho": tam, "cor": f"#{r:02X}{g:02X}{b:02X}"}
        return {}
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# Helpers internos adicionais (não fazem parte da API pública)
# ---------------------------------------------------------------------------
def _criar_campos_padrao_v1(largura: float, altura: float) -> dict[str, dict[str, Any]]:
    """
    Cria campos posicionais v1 para uso como base em `_mesclar_campos`.

    Mantém compatibilidade com JSONs v1 antigos que usam `"campos"`.

    Args:
        largura: Largura da página em pontos.
        altura: Altura da página em pontos.

    Returns:
        dict[str, dict[str, Any]]: Campos normalizados no formato v1.
    """
    x_centro = largura / 2
    inicio = altura * 0.55
    espaco = max(12.0, altura * 0.045)

    campos: dict[str, dict[str, Any]] = {
        "nome": {
            "x": x_centro,
            "y": inicio,
            "ancora": "center",
            "fonte": FONTE_PADRAO,
            "tamanho": 36.0,
            "cor": "#212121",
            "negrito": False,
            "italico": False,
        },
        "palestra": {
            "x": x_centro,
            "y": inicio + espaco * 1.6,
            "ancora": "center",
            "fonte": FONTE_PADRAO,
            "tamanho": 18.0,
            "cor": "#333333",
            "negrito": False,
            "italico": False,
        },
        "data": {
            "x": x_centro,
            "y": inicio + espaco * 2.6,
            "ancora": "center",
            "fonte": FONTE_PADRAO,
            "tamanho": 16.0,
            "cor": "#333333",
            "negrito": False,
            "italico": False,
        },
        "carga_horaria": {
            "x": x_centro,
            "y": inicio + espaco * 3.4,
            "ancora": "center",
            "fonte": FONTE_PADRAO,
            "tamanho": 14.0,
            "cor": "#333333",
            "negrito": False,
            "italico": False,
        },
    }

    return {chave: _normalizar_campo(cfg) for chave, cfg in campos.items()}


# ---------------------------------------------------------------------------
# Teste manual
# ---------------------------------------------------------------------------
def _criar_pdf_de_teste(caminho: Path, largura: float = 842.0, altura: float = 595.0) -> None:
    """
    Cria um PDF sintético de uma página para os testes.

    Args:
        caminho: Caminho do arquivo a ser criado.
        largura: Largura da página em pontos (A4 paisagem = 842).
        altura: Altura da página em pontos (A4 paisagem = 595).
    """
    documento = pymupdf.open()
    try:
        pagina = documento.new_page(width=largura, height=altura)

        # Moldura para dar noção de "template".
        pagina.draw_rect(pymupdf.Rect(20, 20, largura - 20, altura - 20), color=(0.6, 0.6, 0.6), width=2)
        pagina.insert_text((largura / 2 - 60, 90), "CERTIFICADO", fontname="hebo", fontsize=28, color=(0.1, 0.1, 0.1))

        documento.save(str(caminho))
    finally:
        documento.close()


def _criar_pdf_com_texto(
    caminho: Path,
    texto: str,
    retangulo: list[float],
    largura: float = 842.0,
    altura: float = 595.0,
) -> None:
    """
    Cria um PDF sintético com um textbox inserido em um retângulo conhecido.

    Usado pelo bloco de teste para validar `detectar_retangulo_paragrafo`.

    Args:
        caminho: Caminho do arquivo a ser criado.
        texto: Texto a inserir via `insert_textbox`.
        retangulo: [x0, y0, x1, y1] do textbox em pontos.
        largura: Largura da página em pontos.
        altura: Altura da página em pontos.
    """
    documento = pymupdf.open()
    try:
        pagina = documento.new_page(width=largura, height=altura)
        rect = pymupdf.Rect(retangulo[0], retangulo[1], retangulo[2], retangulo[3])
        pagina.insert_textbox(rect, texto, fontname="tiro", fontsize=12, color=(0, 0, 0))
        documento.save(str(caminho))
    finally:
        documento.close()


def _main_de_teste() -> None:
    """Executa os testes das funções principais deste módulo."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    pasta_templates = obter_pasta_templates()
    caminho_pdf = pasta_templates / "_teste.pdf"
    caminho_json = pasta_templates / "_teste.json"
    caminho_bak = pasta_templates / "_teste.json.bak"
    caminho_pdf_rect = pasta_templates / "_teste_rect.pdf"

    try:
        _criar_pdf_de_teste(caminho_pdf)

        print("=" * 70)
        print("1) listar_modelos()")
        modelos = listar_modelos()
        print(f"   Encontrados: {modelos}")
        print("   (padrão: arquivos '_teste*' são ocultos por serem temporários)")

        modelos_com_temp = listar_modelos(ignorar_temporarios=False)
        print(f"   Incluindo temporários: {modelos_com_temp}")
        assert "_teste.pdf" in modelos_com_temp, "listar_modelos() deveria conter '_teste.pdf'"
        assert "_teste.pdf" not in modelos, "'_teste.pdf' deveria estar oculto por padrão"

        print("-" * 70)
        print("2) carregar_modelo('_teste') — sem JSON → deve gerar v2 padrão")
        modelo = carregar_modelo("_teste")
        print(f"   Modelo: {modelo}")
        print(f"   Dimensões: {modelo.largura:g}x{modelo.altura:g} pt")
        print(f"   Páginas: {modelo.paginas}")
        print(f"   DPI declarado: {modelo.dpi_aproximado}")
        print(f"   Metadados padrão: {modelo.metadados_padrao}")
        print(f"   Versão do schema: {modelo.versao}")
        print(f"   Blocos: {sorted(modelo.blocos)}")
        assert modelo.metadados_padrao is True
        assert modelo.versao == 2
        assert "corpo" in modelo.blocos
        assert abs(modelo.largura - 842) < 1 and abs(modelo.altura - 595) < 1

        bloco_corpo = modelo.blocos["corpo"]
        print(f"   Bloco 'corpo': tipo={bloco_corpo['tipo']} retangulo={bloco_corpo['retangulo']}")
        assert bloco_corpo["tipo"] == "paragrafo"
        assert bloco_corpo["alinhamento"] == "justify"
        assert bloco_corpo["fonte"] == "tiro"

        print("-" * 70)
        print("3) salvar_config_modelo() → deve serializar v2")
        caminho_gravado = salvar_config_modelo(modelo)
        print(f"   JSON: {caminho_gravado}")
        assert Path(caminho_gravado).exists()

        with open(caminho_gravado, "r", encoding="utf-8") as fj:
            dados_gravados = json.load(fj)
        assert dados_gravados.get("versao") == 2, "JSON salvo deve ter 'versao': 2"
        assert "blocos" in dados_gravados, "JSON salvo deve ter 'blocos'"
        print(f"   Chaves no JSON: {sorted(dados_gravados)}")

        print("-" * 70)
        print("4) carregar_modelo('_teste') — com JSON v2")
        modelo_json = carregar_modelo("_teste")
        print(f"   Modelo: {modelo_json}")
        print(f"   Metadados padrão: {modelo_json.metadados_padrao}")
        print(f"   Versão do schema: {modelo_json.versao}")
        print(f"   Lê o JSON: {modelo_json.tem_config_json}")
        assert modelo_json.metadados_padrao is False
        assert modelo_json.versao == 2

        print("-" * 70)
        print("5) gerar_preview()")
        preview = gerar_preview(modelo_json, largura_max=800)
        print(f"   Preview: {preview.mode} {preview.width}x{preview.height} px")
        assert preview.width <= 800, "o preview não deveria ultrapassar largura_max"

        # Regressão do DPI: a página tem 842x595 pt, então 400 px de largura
        # pedem dpi = (400/842)*72 ≈ 34. Sem o "* 72" o preview saía minúsculo.
        largura_400 = gerar_preview(modelo_json, largura_max=400)
        print(f"   Preview 400 px: {largura_400.width}x{largura_400.height} px")
        assert 380 <= largura_400.width <= 420, (
            f"largura fora da faixa esperada: {largura_400.width} px"
        )

        # Com altura_max, o DPI cai para que a altura também caiba.
        altura_300 = gerar_preview(modelo_json, largura_max=400, altura_max=300)
        print(f"   Preview 400x300: {altura_300.width}x{altura_300.height} px")
        assert altura_300.height <= 300, (
            f"altura ultrapassou altura_max: {altura_300.height} px"
        )
        assert altura_300.height < altura_300.width, "a proporção da página foi invertida"

        # Aqui a ALTURA é que aperta: 800 px de largura pediriam ~68 dpi (altura
        # de 562 px), mas 300 px de altura cortam para ~36 dpi (~421x297 px).
        altura_limite = gerar_preview(modelo_json, largura_max=800, altura_max=300)
        print(f"   Preview 800x300: {altura_limite.width}x{altura_limite.height} px")
        assert altura_limite.height <= 300, (
            f"altura ultrapassou altura_max: {altura_limite.height} px"
        )
        assert altura_limite.width < 800, "altura_max deveria ter reduzido a largura também"

        # O cálculo em si, isolado, para documentar a conta dos 72.
        assert math.isclose(
            _calcular_dpi_preview(842, 595, 400), (400 / 842) * 72
        ), "o DPI deveria ser (largura_max / largura_pt) * 72"
        assert math.isclose(
            _calcular_dpi_preview(842, 595, 400, altura_max=300),
            min(400 / 842, 300 / 595) * 72,
        )
        assert _calcular_dpi_preview(842, 595, 999_999) == DPI_MAXIMO_PREVIEW, "teto de DPI"
        assert _calcular_dpi_preview(842, 595, 1) == DPI_MINIMO_PREVIEW, "piso de DPI"

        # O guarda-corpo dispara quando o cálculo quebra de novo.
        try:
            _calcular_dpi_preview(0, 595, 400)
            assert False, "Deveria ter levantado ValueError para largura 0"
        except ValueError:
            print("   ValueError esperado para página de largura 0: OK")
        print("   DPI, teto, piso e proporção dentro do esperado.")

        print("-" * 70)
        print("6) trocar_modelo('_teste', '_teste')")
        with warnings.catch_warnings(record=True) as avisos:
            warnings.simplefilter("always")
            modelo_trocado = trocar_modelo("_teste", "_teste")
        print(f"   Modelo: {modelo_trocado}")
        print(f"   Avisos: {len(avisos)}")
        for aviso in avisos:
            print(f"     - {aviso.category.__name__}: {aviso.message}")
        assert not avisos, "trocar o modelo por ele mesmo não deveria gerar avisos"

        print("-" * 70)
        print("7) resolver_fonte()")
        for nome in ("helv", "tiro", "COUR", "arial", "fonte_inexistente_zzz"):
            try:
                print(f"   {nome!r:24} -> {resolver_fonte(nome)}")
            except FileNotFoundError:
                print(f"   {nome!r:24} -> FileNotFoundError")

        print("-" * 70)
        print("8) detectar_retangulo_paragrafo() — valida bbox")
        TOLERANCIA_PT = 3.0
        texto_inserido = "Certificamos a participacao no evento de teste"
        retangulo_original = [100.0, 150.0, 600.0, 220.0]

        _criar_pdf_com_texto(caminho_pdf_rect, texto_inserido, retangulo_original)

        # Busca apenas pela primeira palavra para garantir match.
        trecho_busca = "Certificamos"
        retangulo_detectado = detectar_retangulo_paragrafo(caminho_pdf_rect, trecho_busca)
        print(f"   Retângulo original  : {retangulo_original}")
        print(f"   Retângulo detectado : {retangulo_detectado}")

        # O bbox detectado deve estar dentro do retângulo original (com tolerância).
        assert retangulo_detectado[0] >= retangulo_original[0] - TOLERANCIA_PT, \
            f"x0 detectado ({retangulo_detectado[0]:.1f}) fora da tolerância"
        assert retangulo_detectado[1] >= retangulo_original[1] - TOLERANCIA_PT, \
            f"y0 detectado ({retangulo_detectado[1]:.1f}) fora da tolerância"
        assert retangulo_detectado[2] <= retangulo_original[2] + TOLERANCIA_PT, \
            f"x1 detectado ({retangulo_detectado[2]:.1f}) fora da tolerância"
        assert retangulo_detectado[3] <= retangulo_original[3] + TOLERANCIA_PT, \
            f"y1 detectado ({retangulo_detectado[3]:.1f}) fora da tolerância"

        print("   Coordenadas dentro da tolerância de 3 pt. OK!")

        # Teste com ValueError esperado.
        try:
            detectar_retangulo_paragrafo(caminho_pdf_rect, "trecho_inexistente_xyz_abc")
            assert False, "Deveria ter levantado ValueError"
        except ValueError as e:
            print(f"   ValueError esperado ao buscar trecho inexistente: OK")

        print("=" * 70)
        print("OK: todos os testes passaram.")
    finally:
        for arquivo in (caminho_pdf, caminho_json, caminho_bak, caminho_pdf_rect):
            arquivo.unlink(missing_ok=True)


if __name__ == "__main__":
    _main_de_teste()
