"""
exemplo.py
Modelo de exemplo embutido e texto de ajuda do gerador de certificados.

Por que este módulo existe
--------------------------
    Quem abre o programa pela primeira vez não tem nenhum PDF de certificado
    na pasta de modelos — e sem modelo não há prévia, não há geração, não há
    o que editar. Em vez de deixar o operador num beco sem saída, o programa
    desenha um certificado A4 paisagem do zero (puro PyMuPDF, sem arquivo
    externo) e grava ao lado o JSON de metadados no schema v2, com blocos que
    usam os mesmos placeholders que o gerador entende. O resultado é um modelo
    funcional: dá para gerar certificados reais com ele já no primeiro start.

    O texto IMPRESSO no PDF usa colchetes ("[NOME DO PARTICIPANTE]") para
    mostrar ao operador onde os dados entram; o JSON usa os placeholders de
    verdade (`{nome}`), porque é o que o gerador substitui na geração. O
    gerador apaga o texto impresso por baixo antes de escrever o valor novo
    (máscara automática dos blocos), então os colchetes nunca vazam para o
    certificado final.

Ajuda
-----
    `texto_ajuda()` devolve o texto exibido na janela "Ajuda". É função — e
    não constante de módulo — porque interpola os caminhos reais da máquina:
    a pasta de dados e a pasta de saída variam por sistema operacional.

Uso:
    from src import exemplo

    exemplo.criar_modelo_exemplo(destino_pdf, destino_json)
"""

from __future__ import annotations

import json
from pathlib import Path

import pymupdf

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------

# Página A4 em paisagem, em pontos (842 x 595 pt).
LARGURA_PAGINA = 842.0
ALTURA_PAGINA = 595.0

# Nomes dos arquivos gravados na pasta de modelos.
NOME_PDF_EXEMPLO = "modelo_exemplo.pdf"
NOME_JSON_EXEMPLO = "modelo_exemplo.json"

# Moldura dupla, no estilo de um certificado formal.
MOLDURA_EXTERNA = pymupdf.Rect(26, 26, 816, 569)
MOLDURA_INTERNA = pymupdf.Rect(34, 34, 808, 561)

# Caixa do corpo do certificado, idêntica no PDF e no JSON — assim o texto
# impresso cai exatamente dentro da região que o bloco mascara na geração.
RETANGULO_CORPO = [84.0, 240.0, 758.0, 380.0]

# Posição do rodapé (linha de base, centralizada na página).
Y_RODAPE = 490.0
X_CENTRO = LARGURA_PAGINA / 2  # 421.0

# Cores RGB (0.0–1.0) usadas no desenho.
COR_MOLDURA_EXTERNA = (0.29, 0.29, 0.29)  # #4A4A4A
COR_MOLDURA_INTERNA = (0.75, 0.75, 0.75)  # #BFBFBF
COR_TITULO = (0.10, 0.10, 0.10)  # #1A1A1A
COR_SUBTITULO = (0.47, 0.47, 0.47)  # #777777
COR_TEXTO = (0.20, 0.20, 0.20)  # #333333

# Texto impresso no PDF de exemplo (colchetes = ilustração dos campos).
TEXTO_CORPO_PDF = (
    "Certificamos que [NOME DO PARTICIPANTE] participou da palestra "
    "[TÍTULO DA PALESTRA], realizada no âmbito do projeto Educação "
    "Química em Debate, com carga horária de [CARGA HORÁRIA]."
)
RODAPE_PDF = "Local do evento, [DATA DE EMISSÃO]"

# Mesmo texto no JSON, com os placeholders que o gerador substitui.
TEXTO_CORPO_JSON = (
    "Certificamos que {nome} participou da palestra {palestra}, "
    "realizada no âmbito do projeto {projeto}, com carga horária de "
    "{carga_horaria}."
)


# ---------------------------------------------------------------------------
# Desenho do PDF
# ---------------------------------------------------------------------------
def _texto_centralizado(
    pagina: pymupdf.Page,
    texto: str,
    y: float,
    fonte: str,
    tamanho: float,
    cor: tuple[float, float, float],
) -> None:
    """
    Escreve um texto centralizado horizontalmente na página.

    `Page.insert_text` não tem alinhamento (só `insert_textbox` tem), então a
    posição X é calculada a partir da largura medida do texto.

    Args:
        pagina: Página de destino.
        texto: Texto a escrever.
        y: Altura da linha de base, em pontos.
        fonte: Nome interno da fonte do PyMuPDF ("helv", "hebo", "tiro"...).
        tamanho: Tamanho da fonte, em pontos.
        cor: Cor RGB, de 0.0 a 1.0.
    """
    largura = pymupdf.get_text_length(texto, fontname=fonte, fontsize=tamanho)
    pagina.insert_text(
        (X_CENTRO - largura / 2, y),
        texto,
        fontname=fonte,
        fontsize=tamanho,
        color=cor,
    )


def _desenhar_exemplo(pagina: pymupdf.Page) -> None:
    """
    Desenha o certificado de exemplo numa página em branco.

    Args:
        pagina: Página A4 paisagem recém-criada.
    """
    # Moldura dupla: externa grossa e fina, interna apenas contornando.
    pagina.draw_rect(MOLDURA_EXTERNA, color=COR_MOLDURA_EXTERNA, width=2)
    pagina.draw_rect(MOLDURA_INTERNA, color=COR_MOLDURA_INTERNA, width=0.7)

    _texto_centralizado(pagina, "CERTIFICADO", 118.0, "hebo", 30.0, COR_TITULO)
    _texto_centralizado(pagina, "Modelo de Exemplo", 148.0, "helv", 11.0, COR_SUBTITULO)

    # Corpo: `insert_textbox` faz a quebra de linha e aceita justificação.
    pagina.insert_textbox(
        pymupdf.Rect(*RETANGULO_CORPO),
        TEXTO_CORPO_PDF,
        fontname="tiro",
        fontsize=12.0,
        color=COR_TEXTO,
        align=pymupdf.TEXT_ALIGN_JUSTIFY,
    )

    _texto_centralizado(pagina, RODAPE_PDF, Y_RODAPE, "tiro", 11.0, COR_TEXTO)


# ---------------------------------------------------------------------------
# JSON de metadados (schema v2)
# ---------------------------------------------------------------------------
def _configuracao_exemplo() -> dict:
    """
    Monta a configuração do modelo de exemplo no schema v2.

    Dois blocos, alinhados ao desenho do PDF:

        corpo      parágrafo na mesma caixa do texto impresso — o gerador
                   mascara a caixa inteira antes de escrever, então os
                   colchetes do PDF não aparecem na saída;
        local_data linha no lugar do rodapé, com remoção automática do
                   texto impresso que colidir com ela.

    Returns:
        dict: Dicionário com "versao" e "blocos", pronto para `json.dump`.
    """
    return {
        "versao": 2,
        "blocos": {
            "corpo": {
                "tipo": "paragrafo",
                "retangulo": list(RETANGULO_CORPO),
                "texto": TEXTO_CORPO_JSON,
                "fonte": "tiro",
                "tamanho": 12.0,
                "cor": "#333333",
                "alinhamento": "justify",
                "espacamento_linhas": 1.3,
            },
            "local_data": {
                "tipo": "linha",
                "x": X_CENTRO,
                "y": Y_RODAPE,
                "ancora": "center",
                "texto": "{cidade}, {data_emissao}",
                "fonte": "tiro",
                "tamanho": 11.0,
                "cor": "#333333",
            },
        },
    }


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------
def criar_modelo_exemplo(destino_pdf: Path, destino_json: Path) -> None:
    """
    Cria o PDF do certificado de exemplo e o JSON de metadados ao lado dele.

    Os dois arquivos têm o mesmo nome-base, como todo modelo do programa
    (`modelo_exemplo.pdf` + `modelo_exemplo.json`). Quem decide SE isto é
    chamado é `armazenamento.garantir_modelo_exemplo()` — aqui só se cria.

    Args:
        destino_pdf: Caminho completo do PDF a gravar.
        destino_json: Caminho completo do JSON a gravar (mesmo nome-base).

    Raises:
        OSError: Se a pasta não existir/não puder gravar (o chamador trata).
        RuntimeError: Se o PyMuPDF não conseguir salvar o documento.
    """
    destino_pdf.parent.mkdir(parents=True, exist_ok=True)
    destino_json.parent.mkdir(parents=True, exist_ok=True)

    documento = pymupdf.open()
    try:
        pagina = documento.new_page(width=LARGURA_PAGINA, height=ALTURA_PAGINA)
        _desenhar_exemplo(pagina)
        documento.save(str(destino_pdf), garbage=3, deflate=True)
    finally:
        documento.close()

    with destino_json.open("w", encoding="utf-8", newline="\n") as arquivo:
        json.dump(_configuracao_exemplo(), arquivo, indent=2, ensure_ascii=False)
        arquivo.write("\n")


def texto_ajuda() -> str:
    """
    Devolve o texto completo exibido na janela "Ajuda".

    Os caminhos da pasta de dados e da saída entram por interpolação: a
    ajuda precisa apontar para os diretórios REAIS da máquina, que mudam
    entre Windows, macOS e Linux (ver `src.armazenamento`).

    Returns:
        str: Texto em português, com seções separadas por linha vazia.
    """
    # Import tardio: `armazenamento` importa `exemplo` (para criar o modelo
    # de exemplo), e o caminho inverso aqui dentro formaria um ciclo no
    # momento do import do módulo.
    from . import armazenamento

    pasta_dados = armazenamento.obter_pasta_dados()
    pasta_saida = armazenamento.obter_pasta_saida_padrao()

    return f"""\
GERADOR DE CERTIFICADOS — AJUDA

COMO FUNCIONA
  O programa tem três passos, nesta ordem:

  1. MODELO — um PDF de certificado (o "modelo") define o desenho e onde
     cada dado entra. Importe o seu com "Importar modelo..."; na primeira
     execução o programa já cria um "modelo_exemplo.pdf" na pasta de
     modelos, para você testar sem depender de arquivo nenhum.

  2. PLANILHA — a lista de participantes vem de um arquivo .csv (exportado
     do Google Forms) ou .xlsx (Excel), com colunas como "Nome completo",
     "E-mail", "Palestra" e a pergunta de presença.

  3. GERAÇÃO — preencha os dados do evento uma única vez, escolha o modelo
     e clique em "GERAR TODOS". Cada participante presente recebe um PDF
     na pasta de saída.

A PASTA DE DADOS
  Tudo o que é gravado fica numa pasta sua, fora da pasta do programa
  (reinstalar ou mover o .exe não apaga nada):

    {pasta_dados}

    modelos/        PDFs e JSONs dos modelos de certificado
    saida/          certificados gerados (pasta padrão)
    fontes/         fontes .ttf/.otf/.ttc importadas
    assinaturas/    imagem da assinatura da coordenadora
    config_evento.json   dados do evento, preenchidos no passo 3
    recentes.json   último arquivo escolhido para cada tipo

  A pasta de saída dos certificados é:

    {pasta_saida}

PLACEHOLDERS DO MODELO
  No JSON ao lado do PDF, o texto dos blocos aceita chaves que o gerador
  troca pelos dados reais na hora de gerar:

    {{nome}}           nome do participante (vem da planilha)
    {{email}}          e-mail do participante
    {{palestra}}       nome da palestra
    {{carga_horaria}}  carga horária (Bloco "Dados do evento")
    {{cidade}}         cidade (Bloco "Dados do evento")
    {{data_emissao}}   data da emissão (preenchida ou a de hoje)

DICA
  O botão "Copiar caminho da pasta de dados" ao lado copia o endereço
  para você colar no explorador de arquivos.
"""
