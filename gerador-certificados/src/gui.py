"""
gui.py
Interface gráfica em Tkinter do gerador de certificados.

Organização da janela
---------------------
    Notebook com três abas:
        1. "Gerar Certificados" — o fluxo do dia a dia: escolher a planilha,
           filtrar a palestra, preencher os dados do evento e gerar.
           A aba tém quatro blocos:
               A. "1. Fonte de dados" — escolha e carregamento da planilha.
               B. "2. Seleção" — palestra, modelo e filtro de presença. Em
                  planilha de palestra única (sem a coluna no CSV, o formato
                  de uma exportação do Google Forms), o seletor de palestra é
                  substituído por um aviso e o nome vem do Bloco C; o filtro de
                  presença é desabilitado quando a pergunta não veio no CSV.
               C. "3. Dados do evento" — formulário preenchido UMA VEZ por
                  palestra: nome, data, carga, projeto, cidade, emissão,
                  coordenador. Persistido em config_evento.json.
               D. "4. Geração" — pré-visualização, GERAR TODOS e pasta.
        2. "Importar modelo" — PDF com marcadores "[...]" vira modelo: um
           seletor de campo por marcador, JSON v2 salvo automaticamente
           (ver `src/gui_importar.py`).
        3. "Editar Template" — ajuste fino dos campos/blocos do modelo, com
           pré-visualização. Suporta schema v1 (campos) e v2 (blocos).

Filosofia de threading
----------------------
    A interface NUNCA espera por trabalho pesado. Tudo que pode demorar —
    ler a planilha, carregar um modelo, gerar um certificado, montar a prévia —
    roda em uma `threading.Thread` separada, que **não toca em nenhum widget**.

    A comunicação é sempre de um lado só:

        thread --(fila.put(...))--> queue.Queue --(self.after)--> thread da UI

    Isso evita a condição de corrida clássica do Tkinter, em que um widget é
    atualizado por uma thread que não é a do `mainloop`.

    A thread da interface só enxerga eventos já prontos, nunca o estado
    interno de um `ttk` qualquer.

Cancelamento
------------
    O gerador engole `Exception` levantadas pelo callback de progresso, para
    que um erro de interface nunca derrube o lote inteiro. Por isso o
    cancelamento usa `CancelarGeracao`, que deriva de `BaseException`: ela
    **atravessa** aquela proteção, interrompe o laço do gerador e é capturada
    aqui, na thread de trabalho.

Persistência dos dados do evento
---------------------------------
    Ao fechar a janela, os campos do Bloco C são gravados em
    ``config_evento.json`` na raiz do projeto. Ao abrir, se o arquivo
    existir, os valores são restaurados. Se o arquivo estiver corrompido,
    o erro é ignorado silenciosamente e registrado em stderr.

    **Atenção de privacidade**: o arquivo contém o nome do coordenador
    (dado pessoal básico). Ele fica local e nunca é enviado a lugar algum,
    mas o operador deve estar ciente de que o cache existe.

Primeira execução
-----------------
    Sem modelo de certificado não há o que gerar, então o `main.py` garante
    um `modelo_exemplo.pdf` embutido quando a pasta de modelos está vazia
    (ver `src.exemplo`), e a janela de boas-vindas com os três passos abre
    uma única vez — lembrada pelo marcador `bem_vindo_mostrado.json` na
    pasta de dados. Nenhuma das duas janelas é modal: nada de `grab_set`,
    o operador nunca é impedido de chegar na janela principal. A ajuda
    completa abre pelo botão "Ajuda" do cabeçalho.

Eventos da fila
---------------
    ("csv_pruto", caminho, dataframe)     -- planilha carregada e tratada
    ("modelo_pronto", nome, modelo, miniatura) -- modelo da aba 1
    ("modelo_edicao_pronto", modelo)      -- modelo carregado para a aba 2
    ("preview_pronta", imagem, nome, caminho, pasta, indice) -- prévia em Toplevel
    ("preview_falha", nome, contexto, detalhe) -- erro de prévia, na Toplevel
    ("preview_canonica", imagem, nome)    -- prévia redesenhada no Canvas
    ("progresso", atual, total, nome)     -- um certificado foi gerado
    ("concluido", resultado)              -- o lote terminou
    ("otimizado", resultado | None, erro) -- "Otimizar modelo" terminou
    ("cancelado", quantidade)             -- o usuário pediu para parar
    ("log", mensagem)                     -- linha de registro
    ("aviso", mensagem)                   -- aviso não bloqueante
    ("erro", mensagem)                    -- erro; a operação foi interrompida

Uso:
    python -m src.gui
"""

from __future__ import annotations

import json
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import tkinter as tk
from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk
from typing import Any

from . import armazenamento, dados, envio, exemplo, gerador, templates
from .gui_envio import AbaEnvio
from .gui_importar import AbaImportarModelo
from .gui_revisao import JanelaRevisao
from .dados import COLUNAS_PALESTRA_CANDIDATAS, PALESTRA_UNICA, Participante
from .templates import Modelo
from .trava_pdf import TRAVA_PDF

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------

# Dimensões da janela principal. A base tem folga para o Bloco C de duas
# colunas e a lista de blocos da aba de edição sem rolagem horizontal.
LARGURA_PADRAO = 1100
ALTURA_PADRAO = 850

# Tamanho mínimo: abaixo dele os rótulos do Bloco C se partem e o Canvas de
# prévia fica pequeno demais para julgar a calibração.
LARGURA_MINIMA = 950
ALTURA_MINIMA = 700

# Fonte base da interface. Um único ponto de entrada: o style "." aplica a
# fonte a todos os widgets ttk que não declaram a sua própria.
FONTE_BASE = ("Segoe UI", 11)
FONTE_TITULO = ("Segoe UI", 16, "bold")
FONTE_SUBTITULO = ("Segoe UI", 11)
FONTE_LOG = ("Consolas", 10)

# Título e subtítulo exibidos acima do Notebook.
TITULO_APLICACAO = "Gerador de Certificados"
SUBTITULO_APLICACAO = "Projeto Educação Química em Debate"

# Arquivo-marcador da janela de boas-vindas. Enquanto ele não existir, a
# janela abre em toda execução; o checkbutton "Mostrar esta janela na
# próxima vez" desmarcado (padrão) grava o marcador no fechamento e a
# janela não volta mais. Fica na pasta de dados, ao lado de recentes.json.
ARQUIVO_BEM_VINDO = "bem_vindo_mostrado.json"

# Ícones de status de cada bloco, exibidos no título do quadro do bloco.
#     ○ vazio      — sem conteúdo (texto em branco ou imagem sem arquivo)
#     ● alterado   — tem conteúdo, mas ainda não foi salvo no JSON
#     ✓ salvo      — idêntico ao que está gravado no JSON do modelo
#     ! problema    — imagem apontando para arquivo inexistente
ICONE_VAZIO = "○"
ICONE_ALTERADO = "●"
ICONE_SALVO = "✓"
ICONE_PROBLEMA = "!"

# Ícone e nível de cada linha do registro. O nível define a cor, aplicada
# como tag do Text — o widget é somente leitura, então a tag é gravada junto
# com a linha e nunca precisa ser reescrita.
NIVEIS_LOG: dict[str, str] = {
    "info": "ℹ",
    "sucesso": "✓",
    "aviso": "⚠",
    "erro": "✗",
}

# Cores das tags de registro, escolhidas para o tema claro do `clam`.
CORES_LOG: dict[str, str] = {
    "info": "#333333",
    "sucesso": "#1a7f37",
    "aviso": "#b45309",
    "erro": "#b91c1c",
}

# Intervalo entre as batidas do laço que consome a fila de eventos (ms).
INTERVALO_LOOP_EVENTOS = 100

# Filtros dos diálogos de arquivo.
TIPOS_PLANILHA = (
    ("Planilha de participantes", "*.csv *.xlsx"),
    ("Planilha do Google Forms", "*.csv"),
    ("Todos os arquivos", "*.*"),
)

# Só PDF: os modelos são documentos de página única, e não têm diálogo próprio
# — vêm da pasta de modelos do usuário, listados por
# `templates.listar_modelos()` e acrescentados com "Importar modelo...".

# Filtro do diálogo de importação de modelo.
TIPOS_MODELO = (
    ("Modelo de certificado em PDF", "*.pdf"),
    ("Todos os arquivos", "*.*"),
)

# Filtro do diálogo de escolha da assinatura (o que o Tkinter já sabe abrir).
TIPOS_ASSINATURA = (
    ("Imagem de assinatura", "*.png *.jpg *.jpeg *.gif *.bmp *.tif *.tiff"),
    ("Todos os arquivos", "*.*"),
)

# Tipo usado em `armazenamento.registrar_caminho_recente`.
TIPO_RECENTE_CSV = "csv"
TIPO_RECENTE_MODELO = "modelo"
TIPO_RECENTE_ASSINATURA = "assinatura"

# Extensões de planilha aceitas na entrada.
EXTENSOES_PLANILHA = (".csv", ".xlsx")

# Largura da miniatura do modelo, ao lado do seletor, na aba de geração.
LARGURA_MINIATURA = 150

# Área do Canvas de pré-visualização do template.
TAMANHO_CANVAS = (500, 600)

# Tamanho do Canvas dentro da Toplevel de pré-visualização do certificado.
TAMANHO_CANVAS_PREVIEW = (800, 600)

# Deslocamento em pixels de cada Toplevel em relação à anterior, para que o
# operador veja as várias prévias empilhadas em cascata.
CASCATA_PREVIEW = 20

# Quantos participantes a prévia aleatória sorteia.
QUANTIDADE_PREVIEW_ALEATORIO = 5

# Pasta, dentro da pasta de saída, usada para os PDFs temporários de
# pré-visualização.
PASTA_PREVIEW = "_pre-visualizacao"

# Faixa dos controles numéricos da aba de edição.
TAMANHO_FONTE_MINIMO = 8.0
TAMANHO_FONTE_MAXIMO = 120.0
PASSO_COORDENADA = 1.0

# Variação mínima do Canvas que justifica redesenhar a prévia.
TOLERANCIA_REDESENHO = 8

# Âncoras horizontalmente aceitas.
ANCORAS = ("center", "left", "right")

# Alinhamentos aceitos para blocos do tipo "paragrafo" (schema v2).
ALINHAMENTOS_V2 = ("justify", "left", "center", "right")

# Nome de bloco aceito na aba de edição: minúscula, começando por letra, com
# dígitos e underscore. O JSON v2 usa o nome do bloco como chave, então um nome
# com espaço ou acento atrapalharia tanto a digitação quanto a leitura do
# arquivo por qualquer script.
REGEX_NOME_BLOCO = re.compile(r"^[a-z][a-z0-9_]*$")

# Altura, em linhas, do campo de texto de cada tipo de bloco. Um parágrafo
# ocupa várias linhas mesmo com o texto quebrado; uma linha costuma caber em
# uma ou duas (o campo aceita `\n`, usado pelo rodapé de assinatura).
ALTURA_TEXTO_PARAGRAFO = 4
ALTURA_TEXTO_LINHA = 2

# Geometria PADRÃO da máscara de um bloco "linha", em pontos, derivada do
# ponto de ancoragem (x, y): uma faixa horizontal generosa o suficiente para
# cobrir um placeholder impresso como "[Nome e Cargo do Coordenador]", sem
# invadir a arte vizinha. O operador ajusta pelos Spinboxes depois.
MASCARA_LARGURA_PADRAO = 150.0  # cada lado de x
MASCARA_TOPO_PADRAO = 4.0       # acima de y (y é a baseline da linha)
MASCARA_BASE_PADRAO = 40.0      # abaixo de y, cobrindo a altura da letra

# Texto de ajuda exibido no topo da área de controles da aba "Editar
# Template". Ele existe porque texto duplicado é o sintoma mais comum de um
# modelo com placeholder impresso — e a solução (a máscara) não é óbvia.
# O gerador já remove sozinho o placeholder que colidir com a escrita do
# bloco; a máscara manual é o complemento para apagar uma área maior.
TEXTO_AJUDA_MASCARA = (
    "Texto duplicado (o original do template aparecendo junto com o novo)? "
    "O gerador já apaga sozinho o texto antigo que colidir com o novo. Para "
    "apagar uma área maior, marque 'Apagar texto original' e ajuste o "
    "retângulo da máscara."
)

# Nomes dos blocos do rodapé criados pelo preset de assinatura.
NOME_BLOCO_LOCAL_DATA = "local_data"
NOME_BLOCO_COORDENADOR = "coordenador"

# Nome do bloco de imagem da assinatura do coordenador. É o nome que liga o
# campo "Assinatura (imagem)" do Bloco C ao bloco do modelo: o caminho
# escolhido ali é aplicado somente nos blocos com este nome.
NOME_BLOCO_ASSINATURA = "assinatura"

# Fração da altura da página onde o preset de rodapé posiciona cada linha.
# Os valores são proporcionais para servir a qualquer tamanho de página, e
# servem de ponto de partida — o operador ajusta fino depois na interface.
# A do local_data é a posição da linha "cidade, data" impressa no EQD
# (topo ~590.4 pt numa página de 842.25 pt de altura).
FRACAO_Y_LOCAL_DATA = 0.701
FRACAO_Y_COORDENADOR = 0.82

# Zona do rodapé em que a TINTA da assinatura (bbox do canal alfa) deve
# caber: entre o pé do texto da data e a linha impressa. As três frações são
# proporcionais à altura da página e foram calibradas no EQD
# (1190.25 x 842.25 pt): teto 0.735 ≈ 619 pt (logo abaixo do texto da data,
# que termina em ~615), pé 0.791 ≈ 666 pt (logo acima da linha impressa em
# ~668) e altura máxima 0.055 ≈ 46 pt (o vão tem ~47 pt de altura).
FRACAO_Y_TETO_ASSINATURA = 0.735
FRACAO_Y_PE_ASSINATURA = 0.788
FRACAO_ALTURA_MAX_ASSINATURA = 0.055

# Margem entre a base do texto da data e o topo da tinta da assinatura, em
# pontos. O teto da zona é a base descendente da data mais esta margem.
MARGEM_ABAIXO_DA_DATA = 3.0

# Largura máxima da TINTA da assinatura, em pontos. Uma tinta muito larga
# pede uma imagem alta demais para o vão do rodapé; o limite evita reescalar
# para uma largura absurda quando a imagem é proporcionalmente alta.
LARGURA_MAX_TINTA_ASSINATURA = 260.0

# Fração da altura da página usada como TOPO DE PARTIDA do bloco de
# assinatura quando o posicionamento automático ainda não pode rodar (sem
# arquivo escolhido, ou imagem ilegível). Com o arquivo conhecido, largura e
# y são calculados pela zona do rodapé — ver
# `_posicionar_assinatura_acima_da_data`.
FRACAO_Y_ASSINATURA = 0.68

# Largura inicial, em pontos, do bloco de assinatura criado pelo preset e
# pelo botão "Adicionar assinatura". A altura sai da proporção do arquivo.
LARGURA_ASSINATURA_PADRAO = 150.0

# Tamanho de fonte do rodapé de assinatura, em pontos.
#
# O gerador herda do PDF original a FONTE e a COR de um bloco que não as
# declara (ver `gerador._estilo_herdado`), mas o TAMANHO nunca é herdado: um
# bloco sem `tamanho` renderiza com o padrão de 14 pt, que em certificado fica
# pequeno demais. Por isso o preset declara o tamanho explicitamente. O valor
# acompanha a escala de um A3 paisagem deitado — o EQD é 1190 x 842 pt, com o
# rodapé em ~19,4 pt.
TAMANHO_RODAPE_PADRAO = 19.0

# Fonte do rodapé. O EQD usa a Nourd, que não é distribuída com o projeto e
# portanto não pode ser carregada; `tiro` é o substituto serifado mais próximo
# do que o gerador já usa nos certificados.
FONTE_RODAPE_PADRAO = "tiro"

# Título padrão do certificado, usado quando o modelo tem o campo "titulo".
TITULO_PADRAO = "CERTIFICADO"

# Textos usados na pré-visualização do template, para cada campo conhecido.
NOMES_DE_EXEMPLO: dict[str, str] = {
    "nome": "Fulano de Tal",
    "email": "fulano@exemplo.com",
    "palestra": "Palestra de Exemplo",
    "data": "12/08/2026",
    "carga_horaria": "1h30min",
    "local": "Local do evento",
    "evento": "Evento de Exemplo",
    "titulo": TITULO_PADRAO,
    "palestrante": "Palestrante do Evento",
}

# Formato obrigatório da data do evento.
REGEX_DATA = re.compile(r"^\d{2}/\d{2}/\d{4}$")

# Aviso mostrado no lugar do seletor quando a planilha não tem coluna de
# palestra: cada exportação do Google Forms é de UMA palestra só, e a lista de
# presença é do evento inteiro. Nesse caso o nome da palestra vem do Bloco C.
TEXTO_SEM_COLUNA_PALESTRA = (
    "Planilha sem coluna de palestra — a palestra será a informada em 'Dados do evento'."
)

# Aviso mostrado ao lado da caixa de presença quando a pergunta não veio no CSV.
TEXTO_SEM_COLUNA_PRESENCA = "(sem coluna de presença na planilha)"


class CancelarGeracao(BaseException):
    """
    Sinal de cancelamento usado para interromper o gerador em andamento.

    Deriva de `BaseException` de propósito: o gerador protege o callback de
    progresso com `except Exception`, justamente para que um erro de interface
    não derrube o lote. Uma `Exception` seria absorvida ali e a geração
    continuaria até o fim. `BaseException` atravessa essa proteção.
    """

    pass


# ---------------------------------------------------------------------------
# Helpers de módulo
# ---------------------------------------------------------------------------
def _carregar_imagetk() -> Any:
    """
    Importa `PIL.ImageTk` sob demanda.

    Returns:
        módulo: O módulo `ImageTk` do Pillow.

    Raises:
        ImportError: Se o Pillow estiver instalado sem o suporte a Tkinter.
    """
    try:
        from PIL import ImageTk  # noqa: PLC0415 - import tardio é intencional
    except ImportError as erro:
        raise ImportError(
            "O Pillow está instalado sem o suporte a Tkinter (ImageTk).\n"
            "Rode: pip install --force-reinstall pillow"
        ) from erro

    return ImageTk


def _y_topo_do_canvas(caminho: Path, largura: float, y_base_tinta: float) -> float | None:
    """
    Y do topo do canvas para a tinta da imagem terminar em `y_base_tinta`.

    A "tinta" é a caixa dos pixels não transparentes (bbox do canal alfa),
    não a borda do canvas: assinaturas escaneadas costumam ter margens
    transparentes grandes, e ancorar pela borda criaria um vão falso entre
    a assinatura e a linha de data. Imagem sem transparência nenhuma usa a
    borda inteira. O caminho relativo é resolvido dentro da pasta de dados
    do usuário — a mesma regra de `gerador._resolver_caminho_imagem`.

    Args:
        caminho: Arquivo da imagem (absoluto, ou relativo à pasta de dados).
        largura: Largura do bloco em pontos (a altura sai da proporção).
        y_base_tinta: Y onde a base da tinta deve terminar.

    Returns:
        float | None: Y do topo do canvas, ou None quando o arquivo não
        existe, não pode ser aberto, não tem dimensões ou está inteiramente
        transparente — nesses casos quem chama mantém o y atual.
    """
    from PIL import Image  # noqa: PLC0415 - import tardio é intencional

    arquivo = caminho if caminho.is_absolute() else armazenamento.obter_pasta_dados() / caminho
    try:
        with Image.open(arquivo) as imagem:
            largura_px, altura_px = imagem.size
            if largura_px <= 0 or altura_px <= 0:
                return None
            altura_canvas = largura * (altura_px / largura_px)
            caixa_tinta = imagem.convert("RGBA").getchannel("A").getbbox()
    except Exception:  # noqa: BLE001 - imagem ilegível não pode derrubar a interface
        return None

    if caixa_tinta is None:
        return None

    # A base da tinta, medida a partir do topo do canvas, em fração da altura.
    fracao_base = caixa_tinta[3] / altura_px
    return y_base_tinta - fracao_base * altura_canvas


def _carimbo_de_arquivo(caminho: Path) -> tuple[int, int] | None:
    """
    Carimbo de conteúdo de um arquivo: tamanho e instante da última mudança.

    A assinatura é SEMPRE copiada para o mesmo nome canônico
    (`assinatura_coordenador.<ext>`), então o caminho sozinho não distingue
    "escolher o mesmo arquivo de novo" de "escolher uma assinatura nova que
    sobrescreveu o arquivo" — e só o segundo caso exige reposicionar o bloco.

    Args:
        caminho: Arquivo a medir (pode não existir).

    Returns:
        tuple[int, int] | None: `(tamanho, mtime_ns)`, ou None quando o
        arquivo não existe ou não pode ser lido.
    """
    try:
        info = caminho.stat()
    except OSError:
        return None
    return (info.st_size, info.st_mtime_ns)


def _truncar(texto: str, limite: int = 70) -> str:
    """
    Encurta um texto longo preservando o começo e o fim.

    Caminhos de arquivo são o principal caso: o nome da pasta é o que o
    usuário reconhece, e o final do caminho é o que o distingue.

    Args:
        texto: Texto a exibir.
        limite: Tamanho máximo desejado.

    Returns:
        str: O texto original, ou abreviado com reticências no meio.
    """
    limpo = str(texto)
    if len(limpo) <= limite:
        return limpo

    folga = limite - 3
    corte = folga // 2
    return f"{limpo[:corte]}...{limpo[len(limpo) - (folga - corte):]}"


def _pasta_do_ultimo_arquivo(tipo: str) -> str | None:
    """
    Devolve a pasta do último arquivo escolhido para um tipo, como `initialdir`.

    É o que faz o diálogo de arquivos abrir onde o operador trabalhou da
    última vez, em vez de na raiz do computador. Devolve None quando não há
    registro ou quando a pasta registrada não existe mais — nesses casos o
    Tkinter escolhe um padrão razoável.

    Args:
        tipo: Identificador do uso ("csv", "modelo", "assinatura").

    Returns:
        str | None: Caminho da pasta, ou None para não informar nada.
    """
    try:
        caminho = armazenamento.obter_caminho_recente(tipo)
    except OSError:
        return None

    if caminho is None:
        return None

    pasta = caminho if caminho.is_dir() else caminho.parent
    return str(pasta) if pasta.is_dir() else None


def _mensagem_de_erro(erro: BaseException, contexto: str) -> str:
    """
    Converte uma exceção em uma frase apresentável ao usuário.

    Os módulos do projeto já levantam mensagens escritas para humanos
    ("Identifique a coluna de presença..."), então basta prefixar o contexto.
    O rastreamento de pilha nunca chega ao usuário: ele vai para o console.

    Args:
        erro: Exceção capturada.
        contexto: O que a aplicação estava fazendo.

    Returns:
        str: Mensagem final para o `messagebox`.
    """
    return f"{contexto}\n\n{erro}"


# Quantas linhas do rastreamento entram no detalhe exibido na Toplevel de erro.
LINHAS_DO_TRACEBACK = 12


def _detalhar_erro(erro: BaseException) -> str:
    """
    Monta o texto de erro exibido dentro da Toplevel de pré-visualização.

    A mensagem do gerador já é escrita para humanos (é ela que diz, por
    exemplo, que o texto não coube no retângulo). O rastreamento entra depois,
    limitado às últimas linhas: quem investigates um problema de calibração
    precisa do arquivo e a linha, não da pilha inteira.

    Args:
        erro: Exceção capturada na thread de trabalho.

    Returns:
        str: Mensagem e rastreamento resumido, prontos para o `Text`.
    """
    try:
        linhas = traceback.format_exception(type(erro), erro, erro.__traceback__)
    except Exception:  # noqa: BLE001 - formatar o erro não pode falhar
        return f"{type(erro).__name__}: {erro}"

    # Exceção montada à mão, longe de um `except`, não tem rastreamento: o
    # formatador devolve só a própria mensagem, que já está no cabeçalho.
    if len(linhas) < 2:
        return f"{type(erro).__name__}: {erro}"

    # As últimas linhas são as que citeiam o arquivo do projeto; o topo é o
    # encadeamento interno da biblioteca.
    resumo = "".join(linhas[-LINHAS_DO_TRACEBACK:]).rstrip()
    return f"{type(erro).__name__}: {erro}\n\n{resumo}"


def _corrigir_csv_com_ponto_e_virgula(caminho: Path, dataframe: Any) -> Any:
    """
    Refaz a leitura quando o CSV veio separado por ponto e vírgula.

    Uma exportação do Google Forms em português costuma sair com `;`. Nela, a
    leitura por vírgula não levanta erro: o pandas apenas cria uma coluna
    única, cujo nome é a linha inteira. É esse detalhe — uma coluna só, com `;`
    no rótulo — que denuncia o separador errado.

    Args:
        caminho: Caminho do CSV já lido.
        dataframe: DataFrame devolvido por `dados.carregar_csv`.

    Returns:
        pandas.DataFrame: O mesmo DataFrame, ou a releitura com `;`.
    """
    colunas = list(dataframe.columns)
    if len(colunas) != 1 or ";" not in colunas[0]:
        return dataframe

    import pandas as pd  # import tardio: só quem usa separador ponto e vírgula

    try:
        return pd.read_csv(caminho, sep=";", encoding="utf-8-sig")
    except (pd.errors.EmptyDataError, pd.errors.ParserError, UnicodeDecodeError):
        # Devolve o DataFrame original para a validação explicar o problema.
        return dataframe


def _criar_pasta_preview() -> Path:
    """
    Cria uma pasta exclusiva para uma pré-visualização, dentro da pasta de saída.

    Cada prévia usa a sua própria pasta porque duas podem andar juntas — trocar
    de modelo e redimensionar a janela disparam novas prévias antes de a
    anterior terminar. Com uma pasta única, uma delas apagaria o PDF que a
    outra ainda está rasterizando.

    Returns:
        Path: Pasta exclusiva, já criada.
    """
    raiz = gerador.obter_pasta_saida() / PASTA_PREVIEW
    raiz.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="preview-", dir=str(raiz)))


def _descartar_pasta_preview(pasta: Path) -> None:
    """
    Apaga a pasta de uma prévia e a pasta compartilhada, se ficou vazia.

    Args:
        pasta: Pasta devolvida por `_criar_pasta_preview`.
    """
    shutil.rmtree(pasta, ignore_errors=True)
    try:
        pasta.parent.rmdir()
    except OSError:
        # Ainda há outra prévia em andamento; a pasta sai junto com ela.
        pass


def _fechar_preview(
    janela: tk.Toplevel,
    pasta: Path | None,
    foto: Any,
    fotos: list[Any],
    pastas: set[Path],
) -> None:
    """
    Fecha uma Toplevel de prévia e descarta o PDF temporário do certificado.

    Args:
        janela: Janela a fechar.
        pasta: Pasta do PDF temporário, ou None quando não há arquivo.
        foto: `PhotoImage` exibida pela janela, para soltar a referência.
        fotos: Lista da aplicação onde as referências ficam guardadas.
        pastas: Registro das pastas temporárias ainda em uso.
    """
    if foto is not None and foto in fotos:
        fotos.remove(foto)

    if pasta is not None:
        pastas.discard(pasta)
        _descartar_pasta_preview(pasta)

    janela.destroy()


def _abrir_pasta(caminho: Path) -> None:
    """
    Abre uma pasta no gerador de arquivos do sistema operacional.

    Args:
        caminho: Pasta a abrir.

    Raises:
        OSError: Se o sistema não conseguir abrir a pasta.
    """
    if sys.platform.startswith("win"):
        os.startfile(str(caminho))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(caminho)])
    else:
        subprocess.Popen(["xdg-open", str(caminho)])


def _abrir_arquivo(caminho: Path) -> None:
    """
    Abre um arquivo no leitor padrão do sistema operacional.

    Mesmo mecanismo de `_abrir_pasta()`, mas para o arquivo: o objetivo é o
    operador conferir o certificado no leitor de PDF, não na miniatura.

    Args:
        caminho: Arquivo a abrir.

    Raises:
        OSError: Se o sistema não conseguir abrir o arquivo.
    """
    if sys.platform.startswith("win"):
        os.startfile(str(caminho))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(caminho)])
    else:
        subprocess.Popen(["xdg-open", str(caminho)])


def _abrir_arquivo_com_protecao(caminho: Path) -> None:
    """
    Abre o certificado no leitor padrão sem deixar a exceção escapar do botão.

    Um leitor ausente ou um PDF já apagado não são motivo para derrubar a
    interface: a falha vira aviso, e a prévia continua aberta.

    Args:
        caminho: Arquivo a abrir.
    """
    if not caminho.exists():
        messagebox.showwarning(
            "Arquivo indisponível",
            "O arquivo temporário da prévia não existe mais.\n\n"
            "Feche e abra a pré-visualização novamente.",
        )
        return

    try:
        _abrir_arquivo(caminho)
    except OSError as erro:
        messagebox.showwarning(
            "Não foi possível abrir o leitor",
            _mensagem_de_erro(erro, "O sistema não conseguiu abrir o certificado."),
        )


def _ler_numero(widget: ttk.Spinbox, rotulo: str) -> float:
    """
    Lê um Spinbox como número, com mensagem de erro utilizável.

    Aceita vírgula ou ponto como separador decimal, já que o Windows pt-BR
    mostra ponto e o padrão do Tkinter é ponto.

    Args:
        widget: Spinbox a ler.
        rotulo: Nome do campo, para a mensagem de erro.

    Returns:
        float: Valor convertido.

    Raises:
        ValueError: Se o conteúdo não for numérico.
    """
    bruto = widget.get().strip().replace(",", ".")
    try:
        return float(bruto)
    except ValueError:
        raise ValueError(
            f"O campo '{rotulo}' deveria conter um número, mas tem '{widget.get()}'."
        ) from None


def _serializar_bloco(bloco: dict[str, Any]) -> str:
    """
    Serializa um bloco para comparar estados.

    É a base do indicador ✓/●: dois blocos são "iguais" quando as suas
    representações JSON idênticas. `sort_keys` é o que garante que a ordem
    de construção do dicionário não vire uma diferença falsa.

    Args:
        bloco: Dicionário do bloco.

    Returns:
        str: Representação JSON compacta, com chaves ordenadas.
    """
    return json.dumps(bloco, ensure_ascii=False, sort_keys=True)


class _Tooltip:
    """
    Balão de ajuda mostrado ao passar o mouse sobre um widget.

    Feito com `<Enter>`/`<Leave>` e uma `Toplevel` sem decoração, de propósito:
    o projeto não depende de biblioteca nenhuma para isso, e `overrideredirect`
    mantém o balão sem barra de título, sem botão de fechar e sem entrar na
    barra de tarefas.

    O balão é destruído ao sair do widget e ao clicar em qualquer lugar, para
    não ficar pendurado sobre a interface quando o mouse sai rápido demais.

    Args:
        widget: Widget que recebe o balão.
        texto: Texto de ajuda, exibido em uma ou mais linhas.
        atraso_ms: Quanto tempo o mouse precisa ficar em cima (anti-ressalva:
            sem atraso, o balão aparece toda vez que o mouse atravessa o botão).
    """

    def __init__(self, widget: tk.Misc, texto: str, atraso_ms: int = 400) -> None:
        self._widget = widget
        self._texto = texto
        self._atraso_ms = atraso_ms
        self._janela: tk.Toplevel | None = None
        self._agendado: str | None = None

        widget.bind("<Enter>", self._ao_entrar, add="+")
        widget.bind("<Leave>", self._ao_sair, add="+")
        widget.bind("<ButtonPress>", self._fechar, add="+")

    def _ao_entrar(self, _evento: Any = None) -> None:
        """Agenda a abertura do balão depois do atraso anti-ressalva."""
        try:
            self._agendado = self._widget.after(self._atraso_ms, self._abrir)
        except tk.TclError:
            self._agendado = None

    def _ao_sair(self, _evento: Any = None) -> None:
        """Cancela a abertura pendente e fecha o balão, se houver."""
        if self._agendado is not None:
            try:
                self._widget.after_cancel(self._agendado)
            except tk.TclError:
                pass
            self._agendado = None
        self._fechar()

    def _abrir(self) -> None:
        """Cria e posiciona a Toplevel com o texto de ajuda."""
        self._agendado = None
        if self._janela is not None or not str(self._widget.winfo_exists()):
            return

        janela = tk.Toplevel(self._widget)
        janela.wm_overrideredirect(True)

        rotulo = tk.Label(
            janela,
            text=self._texto,
            justify="left",
            background="#ffffe1",
            foreground="#222222",
            relief="solid",
            borderwidth=1,
            font=FONTE_BASE,
            padx=8,
            pady=4,
        )
        rotulo.pack()

        # Logo abaixo e à esquerda do widget: é a posição que menos cobre os
        # campos vizinhos num formulário denso como o Bloco C.
        janela.update_idletasks()
        x = self._widget.winfo_rootx()
        y = self._widget.winfo_rooty() + self._widget.winfo_height() + 2
        largura = janela.winfo_reqwidth()
        altura = janela.winfo_reqheight()

        # Sai pela direita da tela quando o widget está no fim da linha.
        if x + largura > self._widget.winfo_screenwidth():
            x = max(0, self._widget.winfo_screenwidth() - largura - 4)
        if y + altura > self._widget.winfo_screenheight():
            y = max(0, self._widget.winfo_rooty() - altura - 2)

        janela.geometry(f"+{x}+{y}")
        self._janela = janela

    def _fechar(self, _evento: Any = None) -> None:
        """Destrói a Toplevel, se ela estiver aberta."""
        janela, self._janela = self._janela, None
        if janela is not None:
            try:
                janela.destroy()
            except tk.TclError:
                pass


def _criar_tooltip(widget: tk.Misc, texto: str, atraso_ms: int = 400) -> None:
    """
    Atrela um balão de ajuda a um widget.

    Args:
        widget: Widget que recebe o balão.
        texto: Texto de ajuda.
        atraso_ms: Atraso antes de exibir, em milissegundos.
    """
    _Tooltip(widget, texto, atraso_ms)


# ---------------------------------------------------------------------------
# Aplicação
# ---------------------------------------------------------------------------
class Aplicacao(tk.Tk):
    """
    Janela principal do gerador de certificados.

    Atributos de estado:
        dados_state: Estado compartilhado entre os blocos da interface
            (`caminho_csv` e `modelo`). A lista de participantes não mora
            aqui: é recalculada a cada filtro, em `_participantes_filtrados`.
        fila_eventos: Ponte entre as threads de trabalho e a thread da interface.

    Atributos de controle:
        _carregando_planilha: True enquanto a planilha é lida em segundo plano.
        _gerando: True enquanto o lote de certificados é produzido.
        _cancelar: Sinaliza ao gerador que o usuário pediu para parar.
        _fechar_ao_terminar: Encerra a janela assim que a geração acabar, em
            vez de matar a thread no meio de uma escrita.
        _destruida: True depois que a janela foi derrubada; impede o laço de
            eventos de encostar em widgets que não existem mais.
    """

    def __init__(self) -> None:
        super().__init__()

        self.title(TITULO_APLICACAO)
        self.geometry(f"{LARGURA_PADRAO}x{ALTURA_PADRAO}")
        self.minsize(LARGURA_MINIMA, ALTURA_MINIMA)

        # `clam` é o tema mais previsível entre Windows, macOS e Linux: os
        # demais herdam do sistema e o resultado muda de máquina para máquina.
        self.style = ttk.Style(self)
        if "clam" in self.style.theme_names():
            self.style.theme_use("clam")

        # Estado compartilhado entre os blocos da interface.
        self.dados_state: dict[str, Any] = {
            "caminho_csv": None,
            "participantes": [],
            "modelo": None,
            "configuracao": gerador.ConfiguracaoGeracao(),
        }

        # Ponte de comunicação: thread de trabalho -> thread da interface.
        self.fila_eventos: queue.Queue = queue.Queue()

        # Flags de controle (detalhadas na docstring da classe).
        self._carregando_planilha = False
        self._gerando = False
        self._cancelar = False
        self._fechar_ao_terminar = False

        # True depois que a janela foi derrubada: o laço de eventos para de
        # encostar em widgets que não existem mais.
        self._destruida = False

        # Quantos certificados saíram antes de um cancelamento. É um inteiro
        # simples, então a thread de trabalho pode mantê-lo sem risco.
        self._gerados: int = 0

        # DataFrame tratado da planilha (fonte de verdade do filtro).
        self._dados: Any = None

        # Referências de imagem do Tk. Sem elas, o coletor de lixo descarta a
        # imagem enquanto o widget ainda a exibe (aparece um retângulo vazio).
        self._foto_preview: Any = None
        self._foto_miniatura: Any = None

        # Uma entrada por Toplevel de prévia aberta. Uma referência só não dá
        # conta das cinco: ao abrir a segunda, a primeira perderia a imagem e o
        # Canvas dela viraria um retângulo vazio.
        self._fotos_toplevel: list[Any] = []

        # Pastas temporárias de prévia ainda em uso por alguma janela aberta.
        # Sem este registro, fechar a janela principal deixaria os PDFs para
        # trás na pasta de pré-visualização da pasta de saída.
        self._pastas_de_preview: set[Path] = set()

        # Quantas janelas de prévia já foram abertas nesta sessão, para a
        # cascata não repetir a mesma posição quando uma falha ocupa a janela
        # que "preview_pronta" esperava abrir.
        self._janelas_preview: int = 0

        # Modelo em edição na aba 2.
        self._modelo_em_edicao: Modelo | None = None

        # Controles de edição de cada campo, indexados pelo nome do campo.
        self._controles_campos: dict[str, dict[str, Any]] = {}

        # Quadro (LabelFrame) de cada bloco da aba de edição, para o ícone de
        # status ser atualizado no título do bloco sem manter uma lista paralela
        # de rótulos soltos.
        self._quadros_blocos: dict[str, ttk.LabelFrame] = {}

        # Rótulo de status (○ ● ✓ !) de cada bloco, um por quadro do bloco.
        self._indicadores: dict[str, ttk.Label] = {}

        # Serialização de cada bloco tal como está gravado no JSON do modelo.
        # É a referência dos indicadores: igual = ✓ salvo, diferente = ● alterado.
        self._referencia_blocos: dict[str, str] = {}

        # Entry de cada campo obrigatório do Bloco C, indexado pelo rótulo do
        # campo (o mesmo texto usado na validação). O rótulo é texto: dá para
        # usar como chave, coisa que a `StringVar` não é (sem `__hash__`).
        self._entradas_por_rotulo: dict[str, ttk.Entry] = {}

        # Último PDF gerado com sucesso no lote, para o rótulo de atalho do
        # Bloco D. Guarda o `Path` (e não o texto exibido) porque o rótulo é
        # truncado para caber na largura da janela.
        self._ultimo_arquivo: Path | None = None
        # Pasta da última execução em lote (saida/AAAA-MM-DD_HHMM_<evento>/).
        self._ultima_pasta_execucao: Path | None = None
        # Escolha da caixa "Padronizar nomes" da revisão, lembrada na sessão.
        self._padronizar_nomes = True
        self._otimizando = False
        # Configuração do último lote: a palestra do e-mail segue a do certificado.
        self._config_ultima_geracao: gerador.ConfiguracaoGeracao | None = None

        # Quantas palestras a planilha tem, para o rótulo do bloco 1.
        self._total_palestras = 0

        # Tamanho do Canvas no último desenho, para não gerar PDF a cada pixel.
        self._tamanho_preview: tuple[int, int] = (0, 0)

        self._criar_variaveis()
        # Os estilos vêm antes dos widgets: assim a fonte base e os estilos de
        # título/link já estão registrados quando os primeiros widgets nascem.
        self._criar_estilos()
        self._montar_widgets()
        # Boas-vindas do primeiro uso: só AGENDA (after de 500 ms), nunca abre
        # dentro do __init__ — a janela principal precisa aparecer primeiro.
        self._verificar_primeira_execucao()
        self._iniciar_loop_eventos()

        # Os modelos são carregados em segundo plano; a interface já aparece.
        self.after(50, self._recarregar_modelos)
        self._atualizar_estado_da_interface()

    # ------------------------------------------------------------------
    # Variáveis de estado
    # ------------------------------------------------------------------
    def _criar_variaveis(self) -> None:
        """Cria as variáveis do tkinter que refletem o estado dos controles."""
        self._var_caminho = tk.StringVar(value="Nenhum arquivo selecionado")
        self._var_contagem = tk.StringVar(value="")
        self._var_status = tk.StringVar(value="Pronto")
        self._var_carregando = tk.StringVar(value="")
        self._var_palestra = tk.StringVar()
        self._var_palestra_contagem = tk.StringVar(value="")
        self._var_modelo = tk.StringVar()
        self._var_modelo_edicao = tk.StringVar()
        self._var_apenas_presentes = tk.BooleanVar(value=True)
        self._var_progresso = tk.DoubleVar(value=0.0)

        # Bloco C — Dados do evento
        self._var_nome_palestra = tk.StringVar(value="")
        self._var_data_evento = tk.StringVar(value="")
        self._var_carga_horaria = tk.StringVar(value="2 horas")
        self._var_projeto = tk.StringVar(value="Educação Química em Debate (EQD)")
        self._var_cidade = tk.StringVar(value="Salvador - BA")
        self._var_data_emissao = tk.StringVar(value="")
        self._var_coordenador = tk.StringVar(value="")
        self._var_cargo_coordenador = tk.StringVar(value="Coordenador(a) do Evento")

        # Assinatura do coordenador: caminho absoluto do arquivo copiado para
        # a pasta de assinaturas da pasta de dados (ou "" quando não há).
        self._var_assinatura = tk.StringVar(value="")

        # Guarda o último valor selecionado no combo de palestras,
        # para decidir se o nome_palestra deve ser auto-preenchido.
        self._ultima_palestra_combo: str = ""

    # ------------------------------------------------------------------
    # Montagem da interface
    # ------------------------------------------------------------------
    def _montar_widgets(self) -> None:
        """Cria e posiciona todos os widgets da janela principal."""
        container = ttk.Frame(self, padding=(10, 10, 10, 6))
        container.pack(fill="both", expand=True)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(1, weight=1)

        # Cabeçalho: título e subtítulo acima do Notebook. O título identifica
        # a ferramenta num `.exe` (sem barra de janela com o nome do script),
        # e o subtítulo fixa qual projeto o certificado está servindo.
        cabecalho = ttk.Frame(container)
        cabecalho.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        cabecalho.columnconfigure(0, weight=1)
        ttk.Label(cabecalho, text=TITULO_APLICACAO, style="Titulo.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(cabecalho, text=SUBTITULO_APLICACAO, style="Subtitulo.TLabel").grid(
            row=1, column=0, sticky="w"
        )
        # Ajuda sempre à mão, no canto direito do cabeçalho: quem travou no
        # fluxo não precisa procurar menu nenhum.
        ttk.Button(cabecalho, text="Ajuda", command=self._mostrar_ajuda).grid(
            row=0, column=1, rowspan=2, sticky="ne", padx=(12, 0)
        )

        abas = ttk.Notebook(container)
        abas.grid(row=1, column=0, sticky="nsew")
        self._abas = abas

        aba_gerar = ttk.Frame(abas, padding=10)
        aba_editar = ttk.Frame(abas, padding=10)
        self._aba_gerar = aba_gerar
        self._aba_editar = aba_editar
        # Aba "Importar modelo": PDF com marcadores [..] vira modelo sem
        # calibração manual (ver src/gui_importar.py e src/marcadores.py).
        self._aba_importar = AbaImportarModelo(
            abas,
            ao_modelo_salvo=self._ao_modelo_importado,
            ao_sem_marcadores=self._ao_modelo_sem_marcadores,
            registrar=lambda mensagem, nivel="info": self._log(mensagem, nivel=nivel),
            ao_usar=self._usar_modelo_importado,
        )
        # Aba "Enviar por e-mail": Gmail API, escopo só de envio (src/envio.py).
        self._aba_envio = AbaEnvio(
            abas, registrar=lambda mensagem, nivel="info": self._log(mensagem, nivel=nivel)
        )
        abas.add(aba_gerar, text="Gerar Certificados")
        abas.add(self._aba_envio, text="Enviar por e-mail")
        abas.add(self._aba_importar, text="Importar modelo")
        abas.add(aba_editar, text="Editar Template")

        self._criar_bloco_dados(aba_gerar)      # A — Fonte de dados
        self._criar_bloco_selecao(aba_gerar)    # B — Seleção
        self._criar_bloco_evento(aba_gerar)     # C — Dados do evento
        self._criar_bloco_geracao(aba_gerar)    # D — Geração
        self._criar_bloco_registro(aba_gerar)
        self._criar_aba_template(aba_editar)

        # Carrega os valores persistidos (silencia erros de arquivo corrompido).
        self._carregar_config_evento()

    def _criar_estilos(self) -> None:
        """Registra os estilos ttk usados na interface."""
        # Fonte base: o style "." alcança todo widget ttk que não declara a
        # sua própria fonte, e assim o 11 pt vale para os rótulos, botões,
        # entradas e combos sem repetir a família em cada chamada.
        self.style.configure(".", font=FONTE_BASE)
        self.style.configure("Primario.TButton", font=("Segoe UI", 12, "bold"), padding=(18, 10))
        self.style.configure("CampoRotulo.TLabel", font=("Segoe UI", 9, "bold"))
        self.style.configure("Miniatura.TLabel", relief="solid", borderwidth=1)
        self.style.configure("Secundario.TLabel", foreground="#666666")
        # Ajuda contextual da aba de edição: cinza e 9 pt, para orientar sem
        # competir com os rótulos dos campos.
        self.style.configure("Ajuda.TLabel", font=("Segoe UI", 9), foreground="#666666")
        self.style.configure("Titulo.TLabel", font=FONTE_TITULO, foreground="#1f3b63")
        self.style.configure("Subtitulo.TLabel", font=FONTE_SUBTITULO, foreground="#666666")
        self.style.configure("Link.TLabel", font=("Segoe UI", 11, "underline"), foreground="#0b57d0")

        # Campo obrigatório em falta, realçado pela validação. O fundo amarelado
        # é o mesmo tom do tooltip: é o sinal que o Tk usa para "preste atenção
        # aqui" sem depender de bordas coloridas que o tema pudesse sobrescrever.
        self.style.configure("Destaque.TEntry", fieldbackground="#ffe9a3")
        self.style.map(
            "Destaque.TEntry",
            fieldbackground=[("focus", "#fff3cd")],
        )

        # Cartões numerados da janela de boas-vindas: fundo cinza-claro para
        # separar os passos do fundo da janela, sem borda pesada. O `clam`
        # honra o `background` nos Labelframe, e os rótulos dentro deles
        # precisam da mesma cor para o cartão não "furado" por um retângulo.
        self.style.configure("Cartao.TLabelframe", background="#F5F5F5", borderwidth=0)
        self.style.configure("Cartao.TLabelframe.Label", background="#F5F5F5")
        self.style.configure("Cartao.TLabel", background="#F5F5F5")

    # -- Primeira execução e ajuda --------------------------------------
    def _verificar_primeira_execucao(self) -> None:
        """
        Agenda a janela de boas-vindas quando ela nunca foi mostrada.

        O marcador `bem_vindo_mostrado.json` na pasta de dados é a única
        memória do primeiro uso. A janela não abre dentro do `__init__`:
        o `after(500, ...)` deixa a janela principal aparecer antes do
        convite, sem travar nada (não há `grab_set` em lugar nenhum).

        Falhas de leitura são registradas em stderr e engolidas: sem
        marcador legível o pior caso é ver a janela mais uma vez.
        """
        try:
            caminho = armazenamento.obter_pasta_dados() / ARQUIVO_BEM_VINDO
            if caminho.exists():
                return
        except OSError as erro:
            print(
                f"[gui] não foi possível checar a primeira execução: {erro}",
                file=sys.stderr,
            )
            return

        self.after(500, self._mostrar_bem_vindo)

    def _mostrar_bem_vindo(self) -> None:
        """
        Abre a janela de boas-vindas do primeiro uso (não modal).

        Três passos numerados na ordem real do fluxo — modelo, planilha,
        geração —, cada um com a rotina que o executaria na janela
        principal. A janela NÃO usa `grab_set`: o operador pode ignorá-la
        e trabalhar na janela principal por baixo; ela some sozinha quando
        o programa fecha.

        O marcador de "não mostrar de novo" é gravado no FECHAMENTO
        (ver `_fechar_bem_vindo`), nunca na abertura — abrir e matar o
        programa não pode contar como "o usuário concordou em não ver".
        """
        atual = getattr(self, "_janela_bem_vindo", None)
        if atual is not None:
            try:
                if atual.winfo_exists():
                    return
            except tk.TclError:
                pass

        janela = tk.Toplevel(self)
        self._janela_bem_vindo = janela
        janela.title("Bem-vindo")
        janela.resizable(False, False)
        janela.transient(self)
        janela.protocol("WM_DELETE_WINDOW", self._fechar_bem_vindo)

        # Centrada na janela principal (limitada à borda da tela): o convite
        # precisa ser a primeira coisa que os olhos encontram.
        largura, altura = 600, 500
        x = max(self.winfo_rootx() + (self.winfo_width() - largura) // 2, 0)
        y = max(self.winfo_rooty() + (self.winfo_height() - altura) // 2, 0)
        janela.geometry(f"{largura}x{altura}+{x}+{y}")

        # Estado do checkbutton: False (padrão) = grava marcador ao fechar.
        self._var_bem_vindo_mostrar = tk.BooleanVar(value=False)

        corpo = ttk.Frame(janela, padding=(24, 16, 24, 12))
        corpo.pack(fill="both", expand=True)

        ttk.Label(corpo, text="📜", font=("Segoe UI Emoji", 36)).pack(pady=(0, 2))
        ttk.Label(
            corpo, text="Bem-vindo ao Gerador de Certificados", font=FONTE_TITULO
        ).pack()
        ttk.Label(
            corpo, text="Três passos para começar", style="Secundario.TLabel"
        ).pack(pady=(2, 10))

        self._cartao_boas_vindas(
            corpo,
            "1. Importe seu modelo de certificado",
            "Clique em \"Importar modelo...\" na aba Gerar Certificados. "
            "Se ainda não tem um PDF, o programa já criou um modelo de "
            "exemplo para você começar.",
            "Importar agora",
            lambda: self._fechar_bem_vindo(self._importar_modelo),
        )
        self._cartao_boas_vindas(
            corpo,
            "2. Selecione a planilha de participantes",
            "Arquivo .csv ou .xlsx exportado do Google Forms.",
            "Selecionar planilha",
            lambda: self._fechar_bem_vindo(self.selecionar_csv),
        )
        self._cartao_boas_vindas(
            corpo,
            "3. Gere os certificados",
            "Preencha os dados do evento, escolha o modelo e clique em "
            "\"GERAR TODOS\". Os PDFs aparecem na pasta de saída.",
            None,
            None,
        )

        rodape = ttk.Frame(corpo)
        rodape.pack(fill="x", pady=(10, 0))
        ttk.Checkbutton(
            rodape,
            text="Mostrar esta janela na próxima vez",
            variable=self._var_bem_vindo_mostrar,
        ).pack(side="left")
        # `pack(side="right")` em ordem inversa: o último empacotado fica
        # mais à esquerda, então "Começar a usar" termina no canto direito.
        ttk.Button(
            rodape, text="Começar a usar", style="Primario.TButton",
            command=self._fechar_bem_vindo,
        ).pack(side="right")
        ttk.Button(
            rodape, text="Ver ajuda completa", command=self._mostrar_ajuda
        ).pack(side="right", padx=(0, 8))

    def _cartao_boas_vindas(
        self,
        pai: ttk.Frame,
        titulo: str,
        descricao: str,
        rotulo_botao: str | None,
        acao: Callable[[], None] | None,
    ) -> None:
        """
        Cria um cartão numerado da janela de boas-vindas.

        Args:
            pai: Frame onde o cartão é empacotado.
            titulo: Título em negrito ("1. Importe seu modelo...").
            descricao: Texto de orientação, quebrado em várias linhas.
            rotulo_botao: Rótulo do botão de ação, ou None sem botão
                (o passo 3 não tem ação isolada — ele é o fluxo inteiro).
            acao: Rotina do botão, ou None quando não há botão.
        """
        cartao = ttk.Labelframe(pai, text="", padding=(12, 8, 12, 8), style="Cartao.TLabelframe")
        cartao.pack(fill="x", pady=(0, 6))
        cartao.columnconfigure(0, weight=1)

        ttk.Label(cartao, text=titulo, font=("Segoe UI", 11, "bold"), style="Cartao.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(
            cartao, text=descricao, wraplength=500, justify="left", style="Cartao.TLabel"
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))

        if rotulo_botao is not None and acao is not None:
            ttk.Button(cartao, text=rotulo_botao, command=acao).grid(
                row=2, column=0, sticky="w", pady=(6, 0)
            )

    def _fechar_bem_vindo(self, acao: Callable[[], None] | None = None) -> None:
        """
        Fecha a janela de boas-vindas e grava a escolha do operador.

        Com o checkbutton desmarcado (padrão), cria o marcador
        `bem_vindo_mostrado.json` e a janela não abre mais; com ele
        marcado, nenhum arquivo é gravado e ela volta no próximo start.
        Fechar com o X da janela conta como desmarcada — quem não marcou
        "mostrar de novo" não deve ser punido com a janela para sempre.

        Args:
            acao: Rotina a executar em seguida (ex.: abrir o diálogo de
                importação). Roda via `after(100, ...)` para a janela
                se destruir antes de o diálogo abrir.
        """
        try:
            mostrar_de_novo = bool(
                getattr(self, "_var_bem_vindo_mostrar", None)
                and self._var_bem_vindo_mostrar.get()
            )
            if not mostrar_de_novo:
                caminho = armazenamento.obter_pasta_dados() / ARQUIVO_BEM_VINDO
                conteudo = {"versao": 1, "mostrado_em": time.strftime("%Y-%m-%d")}
                with caminho.open("w", encoding="utf-8", newline="\n") as arquivo:
                    json.dump(conteudo, arquivo, indent=2, ensure_ascii=False)
                    arquivo.write("\n")
        except (OSError, tk.TclError) as erro:
            print(
                f"[gui] não foi possível gravar o marcador da boas-vindas: {erro}",
                file=sys.stderr,
            )

        janela = getattr(self, "_janela_bem_vindo", None)
        if janela is not None:
            try:
                janela.destroy()
            except tk.TclError:
                pass
            self._janela_bem_vindo = None

        if acao is not None:
            self.after(100, acao)

    def _mostrar_ajuda(self) -> None:
        """
        Abre a janela de ajuda completa (não modal).

        O texto vem de `exemplo.texto_ajuda()`, que interpola os caminhos
        reais da máquina. O widget é somente leitura: dá para selecionar e
        copiar, mas não editar. Um botão copia o caminho da pasta de dados
        para a área de transferência — o atalho mais pedido de quem está
        começando.
        """
        atual = getattr(self, "_janela_ajuda", None)
        if atual is not None:
            try:
                if atual.winfo_exists():
                    atual.lift()
                    return
            except tk.TclError:
                pass

        janela = tk.Toplevel(self)
        self._janela_ajuda = janela
        janela.title("Ajuda")
        janela.geometry("720x620")
        janela.minsize(560, 420)
        janela.transient(self)
        janela.protocol("WM_DELETE_WINDOW", janela.destroy)

        moldura = ttk.Frame(janela, padding=(12, 10, 12, 8))
        moldura.pack(fill="both", expand=True)

        # Barra empacotada antes da caixa: a caixa ocupa a coluna que sobra
        # (mesmo truque da janela de erro de prévia, em `_abrir_erro_preview`).
        barra = ttk.Scrollbar(moldura, orient="vertical")
        barra.pack(side="right", fill="y")

        caixa = tk.Text(
            moldura,
            wrap="word",
            font=FONTE_BASE,
            yscrollcommand=barra.set,
            relief="solid",
            borderwidth=1,
            padx=10,
            pady=8,
        )
        caixa.pack(side="left", fill="both", expand=True)
        barra.configure(command=caixa.yview)

        caixa.insert("1.0", exemplo.texto_ajuda())
        caixa.configure(state="disabled")

        rodape = ttk.Frame(janela, padding=(12, 8, 12, 10))
        rodape.pack(fill="x")

        def copiar_pasta_dados() -> None:
            """Copia o caminho da pasta de dados para a área de transferência."""
            try:
                caminho = str(armazenamento.obter_pasta_dados())
            except OSError as erro:
                messagebox.showerror(
                    "Ajuda",
                    f"Não foi possível obter a pasta de dados:\n{erro}",
                    parent=janela,
                )
                return
            self.clipboard_clear()
            self.clipboard_append(caminho)
            messagebox.showinfo(
                "Ajuda",
                "Caminho copiado para a área de transferência:\n" + caminho,
                parent=janela,
            )

        ttk.Button(rodape, text="Fechar", command=janela.destroy).pack(side="right")
        ttk.Button(
            rodape,
            text="Copiar caminho da pasta de dados",
            command=copiar_pasta_dados,
        ).pack(side="right", padx=(0, 8))

    # -- Aba 1: blocos -------------------------------------------------
    def _criar_bloco_dados(self, pai: ttk.Frame) -> None:
        """
        Bloco A — "1. Fonte de dados": escolher e carregar a planilha.

        Args:
            pai: Frame da aba de geração.
        """
        quadro = ttk.LabelFrame(pai, text="1. Fonte de dados", padding=10)
        quadro.pack(fill="x", pady=(0, 6))
        quadro.columnconfigure(1, weight=1)

        self._botao_selecionar_csv = ttk.Button(
            quadro,
            text="Selecionar CSV...",
            command=self.selecionar_csv,
            width=20,
        )
        self._botao_selecionar_csv.grid(row=0, column=0, sticky="w")
        _criar_tooltip(
            self._botao_selecionar_csv,
            "Escolhe a planilha de participantes.\n"
            "Aceita .csv (Google Forms) e .xlsx (Excel).",
        )

        ttk.Label(quadro, textvariable=self._var_caminho).grid(
            row=0, column=1, sticky="w", padx=(10, 0)
        )

        ttk.Label(quadro, textvariable=self._var_contagem).grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(8, 0)
        )
        ttk.Label(quadro, textvariable=self._var_carregando).grid(
            row=2, column=0, columnspan=2, sticky="w"
        )

    def _criar_bloco_selecao(self, pai: ttk.Frame) -> None:
        """
        Bloco B — "2. Seleção": palestra, modelo e filtro de presença.

        A linha 0 tem dois seletores com espaço de troca entre eles: o de
        palestra some quando a planilha não tem a coluna, e no lugar dele entra
        o aviso de que o nome vem do Bloco C.

        Args:
            pai: Frame da aba de geração.
        """
        quadro = ttk.LabelFrame(pai, text="2. Seleção", padding=10)
        quadro.pack(fill="x", pady=(0, 6))
        quadro.columnconfigure(1, weight=1)
        quadro.columnconfigure(3, weight=1)

        ttk.Label(quadro, text="Palestra no CSV:").grid(row=0, column=0, sticky="w")
        self._combo_palestra = ttk.Combobox(quadro, textvariable=self._var_palestra, state="readonly")
        self._combo_palestra.grid(row=0, column=1, sticky="ew", padx=(8, 12))
        self._combo_palestra.bind("<<ComboboxSelected>>", self._ao_trocar_palestra)

        # Só aparece quando a planilha não tem coluna de palestra: substitui o
        # combobox na mesma célula da grade.
        self._rotulo_sem_palestra = ttk.Label(
            quadro,
            text=TEXTO_SEM_COLUNA_PALESTRA,
            style="Secundario.TLabel",
            wraplength=420,
        )

        ttk.Label(quadro, text="Modelo:").grid(row=0, column=2, sticky="w")
        self._combo_modelo = ttk.Combobox(quadro, textvariable=self._var_modelo, state="readonly")
        self._combo_modelo.grid(row=0, column=3, sticky="ew", padx=(8, 12))
        self._combo_modelo.bind("<<ComboboxSelected>>", self._ao_trocar_modelo)

        # Importar e Atualizar ficam lado a lado: são as duas ações que mudam
        # a lista de modelos. A importação é o caminho principal num `.exe`,
        # onde o operador não tem acesso à pasta de instalação.
        self._botao_importar_modelo = ttk.Button(
            quadro, text="Importar modelo...", width=18, command=self._importar_modelo
        )
        self._botao_importar_modelo.grid(row=0, column=4, sticky="e")
        _criar_tooltip(
            self._botao_importar_modelo,
            "Copia um PDF (e o seu JSON, se houver) para\n"
            "a pasta de modelos deste usuário.",
        )

        self._botao_atualizar_modelos = ttk.Button(
            quadro, text="Atualizar", width=10, command=self._recarregar_modelos
        )
        self._botao_atualizar_modelos.grid(row=0, column=5, sticky="e", padx=(6, 0))

        self._botao_otimizar_modelo = ttk.Button(
            quadro, text="Otimizar modelo...", width=18, command=self.otimizar_modelo
        )
        self._botao_otimizar_modelo.grid(row=1, column=4, sticky="ne", pady=(6, 0))
        _criar_tooltip(
            self._botao_otimizar_modelo,
            "Reduz o tamanho do PDF do modelo (imagens a 150 dpi,\n"
            "recompressão JPEG). O original fica guardado como\n"
            "_original_<nome>.pdf na pasta de modelos.",
        )

        # Miniatura do modelo, preenchida ao selecionar.
        self._rotulo_miniatura = ttk.Label(quadro, style="Miniatura.TLabel", text="")
        self._rotulo_miniatura.grid(row=1, column=5, rowspan=2, sticky="ne", pady=(6, 0))

        ttk.Label(quadro, textvariable=self._var_palestra_contagem).grid(
            row=1, column=0, columnspan=4, sticky="w", pady=(4, 0)
        )

        self._caixa_apenas_presentes = ttk.Checkbutton(
            quadro,
            text="Gerar apenas para quem assistiu completo",
            variable=self._var_apenas_presentes,
            command=self._atualizar_contagem_participantes,
        )
        self._caixa_apenas_presentes.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))

        self._rotulo_sem_presenca = ttk.Label(
            quadro,
            text=TEXTO_SEM_COLUNA_PRESENCA,
            style="Secundario.TLabel",
        )

    def _criar_bloco_evento(self, pai: ttk.Frame) -> None:
        """
        Bloco C — "3. Dados do evento": formulário preenchido uma vez por
        palestra, persistido em config_evento.json.

        Todos os campos são obrigatórios EXCETO "Data de emissão" (que quando
        vazio faz o gerador usar a data de hoje).

        Args:
            pai: Frame da aba de geração.
        """
        quadro = ttk.LabelFrame(pai, text="3. Dados do evento", padding=10)
        quadro.pack(fill="x", pady=(0, 6))
        quadro.columnconfigure(1, weight=1)
        quadro.columnconfigure(3, weight=1)

        # Definição dos campos: (linha, col_label, col_entry, label, var, placeholder)
        campos_bloco_c = [
            (0, 0, 1, "Nome da palestra no certificado:", self._var_nome_palestra, ""),
            (1, 0, 1, "Data do evento:",                 self._var_data_evento,   "23 de setembro de 2026"),
            (2, 0, 1, "Carga horária:",                  self._var_carga_horaria, ""),
            (3, 0, 1, "Nome do projeto:",                self._var_projeto,       ""),
            (0, 2, 3, "Cidade / UF:",                   self._var_cidade,        ""),
            (1, 2, 3, "Data de emissão (vazio = hoje):", self._var_data_emissao,  "30 de setembro de 2026"),
            (2, 2, 3, "Nome do coordenador:",            self._var_coordenador,   ""),
            (3, 2, 3, "Cargo do coordenador:",           self._var_cargo_coordenador, ""),
        ]

        self._entradas_evento: dict[str, ttk.Entry] = {}
        for linha, cl, ce, label, var, placeholder in campos_bloco_c:
            ttk.Label(quadro, text=label).grid(
                row=linha, column=cl, sticky="w",
                padx=(12 if cl == 2 else 0, 4),
                pady=(0 if linha == 0 else 4, 0),
            )
            entrada = ttk.Entry(quadro, textvariable=var)
            entrada.grid(
                row=linha, column=ce, sticky="ew",
                padx=(0, 8 if ce == 1 else 0),
                pady=(0 if linha == 0 else 4, 0),
            )
            if placeholder:
                # Simula placeholder com fg cinza; remove ao ganhar foco.
                self._adicionar_placeholder(entrada, var, placeholder)
            chave = label.rstrip(":").lower().replace(" ", "_").replace("/", "").strip("_")
            self._entradas_evento[chave] = entrada
            # Mapa rótulo -> Entry: é ele que a validação usa para focar o
            # primeiro campo obrigatório em falta. O rótulo entra SEM os
            # dois-pontos finais, que são só pontuação do grid.
            self._entradas_por_rotulo[label.rstrip(":")] = entrada

        # Assinatura do coordenador — imagem opcional, escolhida por arquivo e
        # usada pelo bloco "assinatura" do modelo (schema v2). O Entry é
        # somente leitura: o caminho vem do diálogo, não é digitado, e o
        # arquivo é copiado para a pasta de assinaturas dos dados do usuário.
        ttk.Label(quadro, text="Assinatura (imagem):").grid(
            row=4, column=2, sticky="w", padx=(12, 4), pady=(6, 0)
        )
        entrada_assinatura = ttk.Entry(quadro, textvariable=self._var_assinatura, state="readonly")
        entrada_assinatura.grid(row=4, column=3, sticky="ew", pady=(6, 0))
        self._entrada_assinatura = entrada_assinatura

        self._botao_escolher_assinatura = ttk.Button(
            quadro, text="Escolher imagem...", command=self._escolher_assinatura
        )
        self._botao_escolher_assinatura.grid(row=4, column=4, sticky="w", padx=(6, 0), pady=(6, 0))

        self._botao_remover_assinatura = ttk.Button(
            quadro, text="Remover", command=self._remover_assinatura
        )
        self._botao_remover_assinatura.grid(row=4, column=5, sticky="w", padx=(6, 0), pady=(6, 0))

        _criar_tooltip(
            entrada_assinatura,
            "Caminho da imagem copiada para a pasta\nde assinaturas dos dados do usuário.",
        )
        _criar_tooltip(
            self._botao_escolher_assinatura,
            "Escolhe a imagem da assinatura. O arquivo é\n"
            "COPIADO para a pasta de assinaturas, e o\n"
            "caminho é aplicado no bloco 'assinatura' do modelo.",
        )
        _criar_tooltip(
            self._botao_remover_assinatura,
            "Apaga a assinatura dos dados do evento\n"
            "(o arquivo copiado fica na pasta).",
        )

    @staticmethod
    def _adicionar_placeholder(entrada: ttk.Entry, var: tk.StringVar, texto: str) -> None:
        """
        Adiciona comportamento de placeholder a um ttk.Entry.

        Quando o campo está vazio e perde o foco, mostra o texto em cinza.
        Ao receber o foco, apaga o placeholder.

        Args:
            entrada: Widget Entry.
            var: StringVar vinculada ao Entry.
            texto: Texto de placeholder.
        """
        COR_NORMAL = entrada.cget("foreground") or "black"
        COR_PLACEHOLDER = "#aaaaaa"

        def _mostrar():
            if not var.get():
                entrada.configure(foreground=COR_PLACEHOLDER)
                entrada.insert(0, texto)

        def _ao_focar(_e):
            if entrada.cget("foreground") == COR_PLACEHOLDER:
                entrada.delete(0, "end")
                entrada.configure(foreground=COR_NORMAL)

        def _ao_desfocar(_e):
            if not entrada.get().strip() or entrada.get() == texto:
                var.set("")
                entrada.delete(0, "end")
                entrada.configure(foreground=COR_PLACEHOLDER)
                entrada.insert(0, texto)
                entrada.configure(foreground=COR_PLACEHOLDER)

        entrada.bind("<FocusIn>", _ao_focar)
        entrada.bind("<FocusOut>", _ao_desfocar)
        # Exibe o placeholder na construção se o campo estiver vazio.
        entrada.after(10, _mostrar)

    def _criar_bloco_geracao(self, pai: ttk.Frame) -> None:
        """
        Bloco D — "4. Geração": pré-visualizar, gerar o lote e abrir a pasta.

        Args:
            pai: Frame da aba de geração.
        """
        quadro = ttk.LabelFrame(pai, text="4. Geração", padding=10)
        quadro.pack(fill="x", pady=(0, 6))
        # O peso fica na coluna 2, e não na 1: o espaço elástico precisa
        # empurrar "Abrir pasta de saída" para a direita, e não separar as duas
        # prévias dos botões de geração.
        quadro.columnconfigure(2, weight=1)

        self._botao_preview = ttk.Button(
            quadro, text="Pré-visualizar 1", command=self.previsualizar, width=18
        )
        self._botao_preview.grid(row=0, column=0, sticky="w")

        self._botao_preview_aleatorio = ttk.Button(
            quadro,
            text="Pré-visualizar 5 aleatórios",
            command=self.previsualizar_aleatorios,
            width=24,
        )
        self._botao_preview_aleatorio.grid(row=0, column=1, sticky="w", padx=(8, 0))

        self._botao_gerar = ttk.Button(
            quadro,
            text="GERAR TODOS",
            style="Primario.TButton",
            command=self.gerar_certificados,
        )
        self._botao_gerar.grid(row=0, column=2, sticky="w", padx=(12, 0))

        self._botao_pasta = ttk.Button(
            quadro, text="Abrir pasta de saída", command=self.abrir_pasta_saida, width=20
        )
        self._botao_pasta.grid(row=0, column=3, sticky="e")

        self._barra_progresso = ttk.Progressbar(
            quadro, variable=self._var_progresso, maximum=100.0, mode="determinate"
        )
        self._barra_progresso.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(12, 4))

        ttk.Label(quadro, textvariable=self._var_status).grid(
            row=2, column=0, columnspan=4, sticky="w"
        )

        # Rótulo do último certificado gerado. Fica oculto até o primeiro lote
        # terminar e vira atalho: um clique abre o PDF no leitor padrão, que é
        # a verificação natural depois de gerar.
        self._var_ultimo_arquivo = tk.StringVar(value="")
        self._rotulo_ultimo_arquivo = ttk.Label(
            quadro,
            textvariable=self._var_ultimo_arquivo,
            style="Link.TLabel",
            cursor="hand2",
        )
        self._rotulo_ultimo_arquivo.grid(row=3, column=0, columnspan=4, sticky="w", pady=(6, 0))
        self._rotulo_ultimo_arquivo.grid_remove()
        self._rotulo_ultimo_arquivo.bind("<Button-1>", self._abrir_ultimo_arquivo)
        _criar_tooltip(
            self._rotulo_ultimo_arquivo,
            "Último certificado gerado no lote.\nClique para abrir no leitor de PDF.",
        )

        _criar_tooltip(
            self._botao_gerar,
            "Gera um PDF por participante do filtro atual\n"
            "e grava na pasta de saída.",
        )
        _criar_tooltip(
            self._botao_preview,
            "Gera e abre o certificado do primeiro\nparticipante filtrado.",
        )
        _criar_tooltip(
            self._botao_preview_aleatorio,
            "Sorteia cinco participantes e abre os cinco:\n"
            "é a prévia do caso mais apertado (nome longo).",
        )
        _criar_tooltip(
            self._botao_pasta,
            "Abre a pasta onde os certificados\nsão gravados.",
        )

    def _criar_bloco_registro(self, pai: ttk.Frame) -> None:
        """
        Cria a área de registro no rodapé da aba de geração.

        O `Text` é somente leitura e recebe uma tag por nível (`log-info`,
        `log-sucesso`, `log-aviso`, `log-erro`): a cor é gravada junto com a
        linha, então rolar o histórico não altera nada. A fonte monoespaçada
        alinha os horários em coluna — é o que torna o registro legível quando
        há uma linha por certificado.

        Args:
            pai: Frame da aba de geração.
        """
        quadro = ttk.LabelFrame(pai, text="Registro", padding=6)
        quadro.pack(fill="both", expand=True)
        quadro.columnconfigure(0, weight=1)
        quadro.rowconfigure(0, weight=1)

        area = tk.Text(quadro, height=7, wrap="word", state="disabled", font=FONTE_LOG)
        area.grid(row=0, column=0, sticky="nsew")

        for nivel, cor in CORES_LOG.items():
            area.tag_configure(f"log-{nivel}", foreground=cor)

        rolagem = ttk.Scrollbar(quadro, orient="vertical", command=area.yview)
        rolagem.grid(row=0, column=1, sticky="ns")
        area.configure(yscrollcommand=rolagem.set)

        _criar_tooltip(
            area,
            "Registro da sessão.\n"
            "ℹ informação   ✓ sucesso   ⚠ aviso   ✗ erro",
        )

        self._registro = area

    # -- Aba 2: editor de template -------------------------------------
    def _criar_aba_template(self, pai: ttk.Frame) -> None:
        """
        Monta a aba de edição: preview à esquerda, controles à direita.

        Args:
            pai: Frame da aba de edição.
        """
        pai.columnconfigure(0, weight=1)
        pai.columnconfigure(1, weight=0)
        pai.rowconfigure(1, weight=1)

        # --- Coluna da esquerda: seletor + canvas ---------------------
        esquerda = ttk.Frame(pai)
        esquerda.grid(row=0, column=0, rowspan=2, sticky="nsew", padx=(0, 12))

        linha_modelo = ttk.Frame(esquerda)
        linha_modelo.pack(fill="x")
        ttk.Label(linha_modelo, text="Modelo:").pack(side="left")
        self._combo_modelo_edicao = ttk.Combobox(
            linha_modelo, textvariable=self._var_modelo_edicao, state="readonly"
        )
        self._combo_modelo_edicao.pack(side="left", fill="x", expand=True, padx=(8, 8))
        self._combo_modelo_edicao.bind("<<ComboboxSelected>>", self._ao_trocar_modelo_edicao)

        self._canvas_preview = tk.Canvas(
            esquerda,
            width=TAMANHO_CANVAS[0],
            height=TAMANHO_CANVAS[1],
            bg="#e8e8e8",
            highlightthickness=1,
            highlightbackground="#9a9a9a",
        )
        self._canvas_preview.pack(side="top", pady=(10, 0))
        self._canvas_preview.bind("<Configure>", self._ao_redimensionar_preview)

        self._rotulo_preview = ttk.Label(esquerda, text="", anchor="center")
        self._rotulo_preview.pack(side="top", fill="x", pady=(4, 0))

        # --- Coluna da direita: campos e botões -----------------------
        direita = ttk.Frame(pai)
        direita.grid(row=0, column=1, rowspan=2, sticky="ns")
        direita.columnconfigure(0, weight=1)
        direita.rowconfigure(1, weight=1)

        cabecalho = ttk.Frame(direita)
        cabecalho.grid(row=0, column=0, sticky="ew")
        cabecalho.columnconfigure(0, weight=1)
        ttk.Label(cabecalho, text="Campos do modelo", style="CampoRotulo.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Button(
            cabecalho, text="Recarregar do JSON", command=self._recarregar_campos
        ).grid(row=0, column=1, sticky="e")

        # Gestão dos blocos do schema v2: o conjunto de blocos é editável pela
        # mesma interface que edita cada bloco, para que a calibração não
        # dependa de editar o JSON à mão. Os três botões só fazem sentido no
        # schema v2 — em v1 eles avisam e não alteram nada.
        ttk.Button(
            cabecalho, text="Adicionar bloco...", command=self._adicionar_bloco
        ).grid(row=0, column=2, sticky="e", padx=(6, 0))

        ttk.Button(
            cabecalho, text="Remover bloco...", command=self._remover_bloco
        ).grid(row=0, column=3, sticky="e", padx=(6, 0))

        botao_preset = ttk.Button(
            cabecalho,
            text="Preset: rodapé de assinatura",
            command=self._aplicar_preset_rodape,
        )
        botao_preset.grid(row=0, column=4, sticky="e", padx=(6, 0))

        # Atalho do rodapé: cria SÓ o bloco de imagem da assinatura, para quem
        # já tem as linhas de nome e cidade calibradas e quer a imagem sem
        # refazer o preset inteiro.
        botao_adicionar_assinatura = ttk.Button(
            cabecalho,
            text="Adicionar assinatura",
            command=self._adicionar_assinatura,
        )
        botao_adicionar_assinatura.grid(row=0, column=5, sticky="e", padx=(6, 0))

        _criar_tooltip(
            botao_preset,
            "Cria (ou substitui) os três blocos do rodapé:\n"
            "assinatura, cidade/data e coordenador,\n"
            "nas posições relativas da página.",
        )
        _criar_tooltip(
            botao_adicionar_assinatura,
            "Cria só o bloco 'assinatura' (imagem),\n"
            "logo acima da linha do coordenador.",
        )

        # Área rolável: um modelo pode ter muitos campos.
        self._area_campos, _ = self._criar_area_rolavel(direita)
        self._area_campos.grid(row=1, column=0, sticky="nsew", pady=6)

        botoes = ttk.Frame(direita)
        botoes.grid(row=2, column=0, sticky="ew")
        ttk.Button(botoes, text="Aplicar alterações", command=self.aplicar_alteracoes).pack(
            side="left", padx=(0, 6)
        )
        ttk.Button(botoes, text="Salvar no JSON", command=self.salvar_no_json).pack(
            side="left", padx=(0, 6)
        )
        ttk.Button(botoes, text="Restaurar padrão", command=self.restaurar_padrao).pack(side="left")

    def _criar_area_rolavel(self, pai: ttk.Frame) -> tuple[ttk.Frame, tk.Canvas]:
        """
        Cria um Frame com barra de rolagem vertical.

        Args:
            pai: Frame que vai conter a área.

        Returns:
            tuple[ttk.Frame, tk.Canvas]: O Frame interno (onde os widgets são
            adicionados) e o Canvas que o hospeda.
        """
        container = ttk.Frame(pai)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(0, weight=1)

        canvas = tk.Canvas(container, highlightthickness=0, borderwidth=0)
        rolagem = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=rolagem.set)

        canvas.grid(row=0, column=0, sticky="nsew")
        rolagem.grid(row=0, column=1, sticky="ns")

        interno = ttk.Frame(canvas)
        janela = canvas.create_window((0, 0), window=interno, anchor="nw")

        def _ajustar_largura(evento: Any) -> None:
            """Mantém o Frame interno com a mesma largura do Canvas."""
            canvas.itemconfigure(janela, width=evento.width)

        interno.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", _ajustar_largura)

        return interno, canvas

    # ------------------------------------------------------------------
    # Threads
    # ------------------------------------------------------------------
    def _iniciar_thread(self, alvo: Callable[[], None], nome: str, trava_pdf: bool = True) -> None:
        """
        Inicia um trabalho em segundo plano.

        O alvo trata as próprias exceções e publica o resultado na fila; esta
        função existe para que nenhuma falha escape da thread e fique invisível.

        Args:
            alvo: Função sem argumentos a executar na thread.
            nome: Nome da thread, útil em depuração.
            trava_pdf: Segura `TRAVA_PDF` durante todo o trabalho (o PyMuPDF
                não aceita duas threads). False para quem não usa PDF e para
                a geração em lote, que segura a trava por certificado.
        """

        def envolvido() -> None:
            """Executa o alvo convertendo falhas em mensagens de erro."""
            try:
                if trava_pdf:
                    with TRAVA_PDF:
                        alvo()
                else:
                    alvo()
            except Exception as erro:  # noqa: BLE001
                self.fila_eventos.put(
                    ("erro", _mensagem_de_erro(erro, "Ocorreu um erro inesperado."))
                )

        threading.Thread(target=envolvido, name=nome, daemon=True).start()

    # ------------------------------------------------------------------
    # Ações: fonte de dados
    # ------------------------------------------------------------------
    def selecionar_csv(self) -> None:
        """Abre o diálogo para escolher a planilha de participantes."""
        caminho = filedialog.askopenfilename(
            title="Selecionar planilha de participantes",
            initialdir=_pasta_do_ultimo_arquivo(TIPO_RECENTE_CSV),
            filetypes=TIPOS_PLANILHA,
        )
        if not caminho:
            return

        # O caminho vira a pasta de origem da próxima vez que o diálogo abrir:
        # quem gera certificado evento após evento trabalha na mesma pasta.
        armazenamento.registrar_caminho_recente(TIPO_RECENTE_CSV, caminho)

        self._var_caminho.set(_truncar(caminho))
        self._var_carregando.set("Carregando a planilha...")
        self._var_contagem.set("")
        self._carregando_planilha = True
        self._botao_selecionar_csv.configure(state="disabled")

        self._iniciar_thread(
            lambda: self._worker_carregar_planilha(Path(caminho)), "carregar-planilha", trava_pdf=False
        )

    def _worker_carregar_planilha(self, caminho: Path) -> None:
        """
        Lê e trata a planilha. Roda fora da thread da interface.

        Args:
            caminho: Caminho do arquivo escolhido.
        """
        try:
            dados_brutos = self._ler_planilha(caminho)
            # Quem não tem e-mail continua na lista: a revisão antes do lote
            # mostra a pessoa como "sem e-mail" em vez de sumir com ela.
            tratados = dados.tratar_dados(dados_brutos, manter_sem_email=True)
        except Exception as erro:  # noqa: BLE001 - vira mensagem na interface
            self.fila_eventos.put(
                ("erro", _mensagem_de_erro(erro, "Não foi possível ler a planilha."))
            )
            return

        self.fila_eventos.put(("csv_pronto", caminho, tratados))

    def _ler_planilha(self, caminho: Path) -> Any:
        """
        Lê a planilha, seja `.csv` ou `.xlsx`.

        O CSV passa por `dados.carregar_csv`, que resolve os encodings do
        Google Forms. O Excel é lido direto pelo pandas e segue o mesmo
        `dados.tratar_dados` a jusante — o módulo de dados só reconhece `.csv`
        e levantaria um erro de extensão se recebesse o caminho do Excel.

        Args:
            caminho: Caminho da planilha.

        Returns:
            pandas.DataFrame: Dados brutos, ainda sem tratamento.

        Raises:
            ValueError: Se a extensão não for suportada.
            ImportError: Se faltar o pacote que lê planilhas Excel.
        """
        extensao = caminho.suffix.lower()

        if extensao == ".csv":
            return _corrigir_csv_com_ponto_e_virgula(caminho, dados.carregar_csv(caminho))

        if extensao in EXTENSOES_PLANILHA:
            import pandas as pd  # import tardio: só quem usa Excel precisa

            return pd.read_excel(caminho)

        raise ValueError(
            f"Formato de planilha não suportado: '{extensao}'.\n"
            f"Use um arquivo {', '.join(EXTENSOES_PLANILHA)}."
        )

    def _ao_carregar_planilha(self, caminho: Path, tratados: Any) -> None:
        """
        Recebe a planilha tratada e atualiza a interface.

        Args:
            caminho: Caminho do arquivo carregado.
            tratados: DataFrame devolvido por `dados.tratar_dados`.
        """
        self._carregando_planilha = False
        self._var_carregando.set("")
        self._botao_selecionar_csv.configure(state="normal")

        self._dados = tratados
        self.dados_state["caminho_csv"] = str(caminho)

        self._popular_palestras()
        self._atualizar_contagem_participantes()
        self._atualizar_estado_da_interface()
        self._log(f"Planilha carregada: {caminho.name}.", nivel="sucesso")
        repetidas = int(getattr(tratados, "attrs", {}).get("duplicatas_removidas", 0) or 0)
        if repetidas:
            self._log(
                f"{repetidas} linha(s) repetida(s) ignorada(s): mesmo nome, mesmo e-mail "
                "e mesma palestra de outra linha.",
                nivel="aviso",
            )
        # O usuário pode ter pedido para sair enquanto o arquivo era lido.
        self._encerrar_se_pendente()

    def _popular_palestras(self) -> None:
        """
        Repopula o seletor de palestras e ajusta os filtros do Bloco B.

        Duas formas de planilha chegam aqui:

            - Com coluna de palestra: o combobox é preenchido e a primeira
              palestra vem pré-selecionada.
            - Sem coluna de palestra (`dados.listar_palestras` devolve
              `["__UNICA__"]`): o combobox é escondido e, no lugar dele, aparece
              o aviso de que o nome vem do Bloco C. É o caso de uma exportação
              do Google Forms, que é sempre de UMA palestra só.

        O filtro de presença segue a mesma lógica: sem a pergunta na planilha, a
        caixa é desabilitada e vale como "não" — `validar_participantes` devolve
        todo mundo.
        """
        valores = dados.listar_palestras(self._dados) if self._dados is not None else []

        if valores == [PALESTRA_UNICA]:
            self._combo_palestra.grid_remove()
            self._rotulo_sem_palestra.grid(row=0, column=1, sticky="w", padx=(8, 12))
            self._var_palestra.set(PALESTRA_UNICA)
            self._total_palestras = 1
            self._log(
                "Planilha sem coluna de palestra: use 'Nome da palestra no "
                "certificado' no bloco 3.",
                nivel="aviso",
            )
        else:
            self._rotulo_sem_palestra.grid_remove()
            self._combo_palestra.grid()
            self._combo_palestra["values"] = valores
            self._var_palestra.set(valores[0] if valores else "")
            self._total_palestras = len(valores)
            self._log(f"{self._total_palestras} palestra(s) encontrada(s).")
            if valores:
                self._ao_trocar_palestra()

        self._ajustar_filtro_de_presenca()

    def _tem_coluna_palestra(self) -> bool:
        """
        Informa se a planilha carregada tem uma coluna de palestra de verdade.

        `tratar_dados` sempre devolve a coluna interna `_palestra`, então o que
        distingue os dois casos é o valor dela: `__UNICA__` significa que o CSV
        não trazia a coluna e todas as linhas são da mesma palestra.

        Returns:
            bool: True quando há mais de uma palestra possível na planilha.
        """
        if self._dados is None:
            return False
        return dados.listar_palestras(self._dados) != [PALESTRA_UNICA]

    def _ajustar_filtro_de_presenca(self) -> None:
        """
        Habilita ou desabilita a caixa "apenas quem assistiu completo".

        Sem a pergunta de presença na planilha não há o que filtrar, então a
        caixa é desabilitada e desmarcada. O gerador continua recebendo
        `apenas_completos=False` e devolve todos os inscritos.
        """
        tem_presenca = self._dados is not None and dados.tem_coluna_presenca(self._dados)

        self._var_apenas_presentes.set(tem_presenca)

        if tem_presenca:
            self._caixa_apenas_presentes.configure(state="normal")
            self._rotulo_sem_presenca.grid_remove()
        else:
            self._caixa_apenas_presentes.configure(state="disabled")
            self._rotulo_sem_presenca.grid(
                row=2, column=2, columnspan=3, sticky="w", padx=(8, 0), pady=(6, 0)
            )

    def _ao_trocar_palestra(self, _evento: Any = None) -> None:
        """
        Ao selecionar uma palestra no combo:
          1. Recalcula a contagem de participantes;
          2. Auto-preenche o campo "Nome da palestra no certificado" do Bloco C
             se ele estiver vazio OU se ainda contiver o valor da seleção
             anterior.
        """
        nova = self._var_palestra.get()
        atual_cert = self._var_nome_palestra.get().strip()

        # Preenche automaticamente se vazio ou igual à seleção anterior.
        if not atual_cert or atual_cert == self._ultima_palestra_combo:
            self._var_nome_palestra.set(nova)

        self._ultima_palestra_combo = nova
        self._atualizar_contagem_participantes()

    # ------------------------------------------------------------------
    # Ações: modelos
    # ------------------------------------------------------------------
    def _importar_modelo(self) -> None:
        """
        Importa um modelo em PDF: abre a aba "Importar modelo" e pede o arquivo.

        O PDF (e um JSON de mesmo nome ao lado dele, se houver) é COPIADO para
        a pasta de modelos do usuário. Se o PDF tiver marcadores "[...]", a
        aba monta o modelo sozinha; se não tiver, o editor manual abre.
        """
        self._abas.select(self._aba_importar)
        self._aba_importar.escolher_pdf()

    def _selecionar_modelo(self, nome: str) -> None:
        """Seleciona `nome` nos seletores das duas abas e recarrega a lista."""
        self._var_modelo.set(nome)
        self._var_modelo_edicao.set(nome)
        self._recarregar_modelos()

    def _ao_modelo_importado(self, nome: str) -> None:
        """Callback da aba de importação: JSON salvo, modelo pronto para uso."""
        self._selecionar_modelo(nome)

    def _usar_modelo_importado(self, nome: str) -> None:
        """Botão "Usar este modelo na geração": seleciona e volta à aba de geração."""
        self._selecionar_modelo(nome)
        self._abas.select(self._aba_gerar)

    def _ao_modelo_sem_marcadores(self, nome: str) -> None:
        """PDF sem marcadores: abre o editor manual com o modelo selecionado."""
        self._selecionar_modelo(nome)
        self._abas.select(self._aba_editar)
        self._log(
            f"'{nome}' não tem marcadores [..]: posicione os campos no editor.", nivel="aviso"
        )

    def _recarregar_modelos(self) -> None:
        """Repopula os seletores de modelo das duas abas."""
        try:
            # Pode criar o modelo de exemplo (PyMuPDF) com outra tarefa rodando.
            with TRAVA_PDF:
                nomes = templates.listar_modelos()
        except Exception as erro:  # noqa: BLE001
            messagebox.showerror(
                "Erro ao listar modelos",
                _mensagem_de_erro(erro, "Falha ao ler a pasta de modelos."),
            )
            return

        self._combo_modelo["values"] = nomes
        self._combo_modelo_edicao["values"] = nomes

        if not nomes:
            self._var_status.set("Nenhum modelo importado ainda")
            self._log(
                "Nenhum modelo disponível. Use 'Importar modelo...' para trazer "
                "um PDF de certificado.",
                nivel="aviso",
            )
            return

        # Seleciona o primeiro apenas se nada estiver escolhido ainda.
        if not self._var_modelo.get():
            self._var_modelo.set(nomes[0])
        if not self._var_modelo_edicao.get():
            self._var_modelo_edicao.set(self._var_modelo.get() or nomes[0])

        self._carregar_modelo(self._var_modelo.get())
        self._carregar_modelo_para_edicao(self._var_modelo_edicao.get())
        self._atualizar_estado_da_interface()

    def _ao_trocar_modelo(self, _evento: Any = None) -> None:
        """Carrega o modelo escolhido no seletor da aba de geração."""
        nome = self._var_modelo.get()
        if nome:
            self._carregar_modelo(nome)

    def _ao_trocar_modelo_edicao(self, _evento: Any = None) -> None:
        """Carrega, na aba de edição, o modelo escolhido."""
        nome = self._var_modelo_edicao.get()
        if nome:
            self._carregar_modelo_para_edicao(nome)

    def _carregar_modelo(self, nome: str) -> None:
        """
        Carrega um modelo para a aba de geração, com miniatura.

        A leitura do PDF e a rasterização acontecem em segundo plano: um
        template com imagens pesadas pode demorar o bastante para travar a
        janela.

        Args:
            nome: Nome (ou caminho) do modelo.
        """

        def trabalho() -> None:
            """Carrega o modelo e pede a miniatura."""
            try:
                modelo = templates.carregar_modelo(nome)
            except Exception as erro:  # noqa: BLE001
                self.fila_eventos.put(
                    ("erro", _mensagem_de_erro(erro, f"Falha ao carregar o modelo '{nome}'."))
                )
                return

            try:
                miniatura = templates.gerar_preview(modelo, largura_max=LARGURA_MINIATURA)
            except Exception:  # noqa: BLE001 - miniatura é um extra, não requisito
                miniatura = None

            # O modelo em si volta pelo mesmo evento: a thread de trabalho não
            # escreve no estado compartilhado, que pertence à interface.
            self.fila_eventos.put(("modelo_pronto", nome, modelo, miniatura))

        self._iniciar_thread(trabalho, "carregar-modelo")

    def _carregar_modelo_para_edicao(self, nome: str) -> None:
        """
        Carrega um modelo na aba de edição e repopula os controles.

        Args:
            nome: Nome (ou caminho) do modelo.
        """

        def trabalho() -> None:
            """Carrega o modelo para edição."""
            try:
                modelo = templates.carregar_modelo(nome)
            except Exception as erro:  # noqa: BLE001
                self.fila_eventos.put(
                    ("erro", _mensagem_de_erro(erro, f"Falha ao carregar o modelo '{nome}'."))
                )
                return

            self.fila_eventos.put(("modelo_edicao_pronto", modelo))

        self._iniciar_thread(trabalho, "carregar-modelo-edicao")

    # ------------------------------------------------------------------
    # Ações: configuração e filtro
    # ------------------------------------------------------------------
    def _configuracao_atual(self) -> gerador.ConfiguracaoGeracao:
        """
        Monta a configuração de geração a partir dos controles da interface.

        Lê todos os campos do Bloco C e os empacota em `dados_evento` para
        o schema v2. Para o schema v1, os campos continuam sendo lidos via
        atributos diretos (data_evento, carga_horaria_padrao).

        Returns:
            gerador.ConfiguracaoGeracao: Configuração pronta para o gerador.
        """
        nome_palestra = self._var_nome_palestra.get().strip()
        data_evento   = self._var_data_evento.get().strip()
        carga         = self._var_carga_horaria.get().strip()
        projeto       = self._var_projeto.get().strip()
        cidade        = self._var_cidade.get().strip()
        data_emissao  = self._var_data_emissao.get().strip()
        coordenador   = self._var_coordenador.get().strip()
        cargo         = self._var_cargo_coordenador.get().strip()

        dados_evento: dict[str, str] = {
            "palestra":          nome_palestra,
            "data_evento":       data_evento,
            "carga_horaria":     carga,
            "projeto":           projeto,
            "cidade":            cidade,
            "coordenador":       coordenador,
            "cargo_coordenador": cargo,
        }
        if data_emissao:
            dados_evento["data_emissao"] = data_emissao

        return gerador.ConfiguracaoGeracao(
            titulo_evento=TITULO_PADRAO,
            data_evento=data_evento,
            carga_horaria_padrao=carga,
            # O padrão "saida/" é resolvido para a pasta de dados do usuário.
            pasta_saida="saida/",
            sobrescrever=False,
            dados_evento=dados_evento,
        )

    def _participantes_filtrados(self) -> list[Participante]:
        """
        Aplica o filtro da interface e devolve os participantes selecionados.

        O filtro tem duas partes: a palestra escolhida no seletor e a caixa
        "apenas quem assistiu completo". Planilhas de palestra única (sem a
        coluna) não têm o que filtrar na primeira parte, e planilhas sem a
        pergunta de presença desabilitam a segunda.

        Returns:
            list[Participante]: Participantes que satisfazem o filtro atual.
        """
        if self._dados is None:
            return []

        selecionados = self._dados

        # A caixa já vem desmarcada quando falta a coluna de presença, mas o
        # `and` garante o comportamento mesmo que o valor persista de outro CSV.
        if self._var_apenas_presentes.get() and dados.tem_coluna_presenca(selecionados):
            selecionados, _ = dados.validar_participantes(
                selecionados, apenas_completos=True
            )

        if not self._tem_coluna_palestra():
            return [Participante.from_row(linha) for _, linha in selecionados.iterrows()]

        coluna = dados.localizar_coluna(selecionados, COLUNAS_PALESTRA_CANDIDATAS)
        palestra = self._var_palestra.get().strip()

        if coluna and palestra:
            selecionados = selecionados[selecionados[coluna] == palestra]

        return [Participante.from_row(linha) for _, linha in selecionados.iterrows()]

    def _atualizar_contagem_participantes(self) -> None:
        """Atualiza os rótulos de contagem de participantes."""
        if self._dados is None:
            self._var_contagem.set("")
            self._var_palestra_contagem.set("")
            return

        self._var_contagem.set(
            f"{len(self._dados)} participante(s) | {self._total_palestras} palestra(s)"
        )
        self._var_palestra_contagem.set(
            f"{len(self._participantes_filtrados())} participante(s) nesta palestra"
        )

    def _validar_antes_de_gerar(self) -> str | None:
        """
        Verifica se há tudo o que é preciso para gerar (ou pré-visualizar).

        A validação é COMPLETA: ela não pára no primeiro problema. Corrigir um
        campo por vez, fechar a caixa, tentar de novo e descobrir outro é o
        ciclo mais lento que existe; aqui todos os itens entram na mesma
        mensagem, numerados, e o operador resolve tudo de uma vez.

        Além de listar, o PRIMEIRO problema recebe o foco: um campo obrigatório
        em falta do Bloco C ganha foco e realce amarelo por alguns segundos, e
        um problema anterior (planilha, modelo, palestra) leva o foco ao
        controle correspondente do bloco em que ele está. A frase "O campo foi
        destacado na tela." só entra na mensagem quando foi um campo de texto
        que recebeu o realce — prometer um destaque que não existe confunde
        mais do que ajuda.

        O único campo opcional é "Data de emissão" (vazio → o gerador usa a
        data de hoje).

        Returns:
            str | None: Mensagem com todos os problemas, ou None quando está
            tudo certo.
        """
        problemas: list[str] = []
        # Controle do primeiro problema NÃO-campo (planilha/modelo/palestra) e
        # Entry do primeiro campo em falta. Só um dos dois recebe foco: o foco
        # acompanha a ordem dos problemas listados.
        foco: tk.Widget | None = None
        primeiro_campo: ttk.Entry | None = None

        if self.dados_state.get("caminho_csv") is None:
            problemas.append("Selecione uma planilha de participantes no bloco 1.")
            foco = self._botao_selecionar_csv

        if self.dados_state.get("modelo") is None:
            problemas.append("Selecione um modelo de certificado no bloco 2 (Seleção).")
            if foco is None:
                foco = self._combo_modelo

        # Escolher palestra no Bloco B só é exigido quando a planilha tem a
        # coluna. Sem ela, quem diz o nome é o Bloco C, exigido logo abaixo.
        if self._tem_coluna_palestra() and not self._var_palestra.get().strip():
            problemas.append("Escolha a palestra no bloco 2 (Seleção).")
            if foco is None:
                foco = self._combo_palestra

        # Só vale falar de filtro quando a planilha já foi carregada: sem ela a
        # lista é vazia por construção, e a mensagem de "sem participantes"
        # viraria ruído ao lado da de "selecione a planilha".
        if self._dados is not None and not self._participantes_filtrados():
            problemas.append(
                "Nenhum participante corresponde ao filtro atual. Verifique a "
                "palestra escolhida e a opção 'apenas quem assistiu completo'."
            )
            if foco is None:
                foco = self._caixa_apenas_presentes

        # Bloco C — campos obrigatórios (em ordem de leitura do formulário).
        campos_obrigatorios = [
            (self._var_nome_palestra,     "Nome da palestra no certificado"),
            (self._var_data_evento,       "Data do evento"),
            (self._var_carga_horaria,     "Carga horária"),
            (self._var_projeto,           "Nome do projeto"),
            (self._var_cidade,            "Cidade / UF"),
            # data_emissao é OPCIONAL — omitida aqui
            (self._var_coordenador,       "Nome do coordenador"),
            (self._var_cargo_coordenador, "Cargo do coordenador"),
        ]
        for var, rotulo in campos_obrigatorios:
            if var.get().strip():
                continue
            problemas.append(f"Preencha o campo '{rotulo}' no bloco 3 (Dados do evento).")
            # O realce só acontece quando o campo é o primeiro problema: dois
            # lugares marcados de uma vez é o mesmo que nenhum.
            if foco is not None or primeiro_campo is not None:
                continue
            entrada = self._entradas_por_rotulo.get(rotulo)
            if entrada is not None:
                primeiro_campo = entrada

        if not problemas:
            return None

        # O foco vem antes da caixa de mensagem, para que o realce já esteja
        # visível quando ela abrir.
        if primeiro_campo is not None:
            self._focar_campo_invalido(primeiro_campo)
        elif foco is not None:
            try:
                foco.focus_set()
            except tk.TclError:
                pass

        mensagem = "Antes de gerar, corrija o seguinte:\n" + "\n".join(
            f"{indice}. {problema}"
            for indice, problema in enumerate(problemas, start=1)
        )
        if primeiro_campo is not None:
            mensagem += "\n\nO campo foi destacado na tela."
        return mensagem

    def _focar_campo_invalido(self, entrada: ttk.Entry) -> None:
        """
        Leva o foco ao campo vazio e o realça por alguns segundos.

        O realce é o style "Destaque.TEntry" (fundo amarelo) aplicado por
        tempo limitado: um campo permanentemente marcado deixa de chamar
        atenção assim que todos os outros forem preenchidos.

        Args:
            entrada: Entry do campo em falta.
        """
        try:
            entrada.configure(style="Destaque.TEntry")
            entrada.focus_set()
            entrada.icursor("end")
        except tk.TclError:
            # Widget derrubado entre a validação e o destaque: o foco é um
            # conforto, não um requisito — a mensagem já foi montada.
            return

        entrada.after(4000, lambda alvo=entrada: self._reverter_destaque(alvo))

    @staticmethod
    def _reverter_destaque(entrada: ttk.Entry) -> None:
        """
        Devolve o campo ao style padrão depois do realce temporário.

        Args:
            entrada: Entry realçado.
        """
        try:
            if entrada.winfo_exists():
                entrada.configure(style="TEntry")
        except tk.TclError:
            pass

    def _atualizar_estado_da_interface(self) -> None:
        """Habilita ou desabilita os controles conforme o estado da aplicação."""
        self._botao_gerar.configure(state="disabled" if self._gerando else "normal")

        dados_prontos = self.dados_state.get("caminho_csv") is not None
        modelo_pronto = self.dados_state.get("modelo") is not None

        # As duas prévias seguem a mesma regra: sem planilha e modelo não há o
        # que gerar, e durante um lote a thread de trabalho está ocupada.
        pode_previsualizar = dados_prontos and modelo_pronto and not self._gerando
        estado_preview = "normal" if pode_previsualizar else "disabled"
        self._botao_preview.configure(state=estado_preview)
        self._botao_preview_aleatorio.configure(state=estado_preview)
        # A caixa de presença só fica habilitada se a planilha tiver a pergunta:
        # `_ajustar_filtro_de_presenca` foi quem a desligou nesse caso.
        self._caixa_apenas_presentes.configure(
            state="normal" if dados_prontos and not self._gerando
            and self._dados is not None and dados.tem_coluna_presenca(self._dados)
            else "disabled"
        )
        self._combo_palestra.configure(
            state="readonly" if dados_prontos and not self._gerando else "disabled"
        )
        self._combo_modelo.configure(state="readonly" if not self._gerando else "disabled")
        self._botao_atualizar_modelos.configure(
            state="normal" if not self._gerando else "disabled"
        )

        # "Remover" assinatura só faz sentido quando há uma escolhida; os
        # botões do Bloco C param durante um lote, quando o snapshot dos
        # StringVars já foi tirado.
        tem_assinatura = bool(self._var_assinatura.get().strip())
        estado_assinatura = "disabled" if self._gerando else "normal"
        self._botao_remover_assinatura.configure(
            state="normal" if tem_assinatura and not self._gerando else "disabled"
        )
        self._botao_escolher_assinatura.configure(state=estado_assinatura)

    # ------------------------------------------------------------------
    # Ações: geração
    # ------------------------------------------------------------------
    def gerar_certificados(self) -> None:
        """
        Valida os dados e abre a conferência antes do lote.

        Nada é gravado em `saida/` antes de o operador confirmar na janela
        "Conferir antes de gerar" (ver `gui_revisao`).
        """
        problema = self._validar_antes_de_gerar()
        if problema is not None:
            messagebox.showwarning("Antes de gerar", problema)
            return
        if self._otimizando:
            # A otimização troca o PDF do modelo no disco no fim: gerar ao
            # mesmo tempo leria o arquivo que está sendo substituído.
            messagebox.showinfo("Antes de gerar", "Aguarde a otimização do modelo terminar.")
            return

        participantes = self._participantes_filtrados()
        modelo = self.dados_state.get("modelo")
        if not participantes or modelo is None:
            return

        # Snapshot dos StringVars ANTES da revisão — inclui Bloco C. O mesmo
        # modelo e a mesma configuração servem ao exemplo e ao lote.
        config = self._configuracao_atual()
        modelo_para_gerar = deepcopy(modelo)
        self._reparar_assinatura_que_cobre_data(modelo_para_gerar)
        self._aplicar_assinatura_no_modelo(modelo_para_gerar)

        try:
            image_tk = _carregar_imagetk()
        except ImportError as erro:
            messagebox.showerror("Pillow incompleto", str(erro))
            return

        def ao_confirmar(confirmados: list[Participante], padronizar: bool) -> None:
            self._padronizar_nomes = padronizar
            self._iniciar_geracao(confirmados, modelo_para_gerar, config)

        JanelaRevisao(
            self,
            participantes,
            modelo_para_gerar,
            config,
            self._padronizar_nomes,
            ao_confirmar,
            _criar_pasta_preview,
            _descartar_pasta_preview,
            image_tk,
        )

    def _iniciar_geracao(
        self,
        participantes: list[Participante],
        modelo_para_gerar: Modelo,
        config: gerador.ConfiguracaoGeracao,
    ) -> None:
        """
        Dispara o lote já conferido em segundo plano.

        Args:
            participantes: Participantes confirmados na revisão.
            modelo_para_gerar: Modelo já preparado (assinatura aplicada).
            config: Configuração congelada no momento da revisão.
        """
        if self._gerando or not participantes:
            return

        self._config_ultima_geracao = config
        self._gerando = True
        self._cancelar = False
        self._gerados = 0
        self._var_progresso.set(0.0)
        self._var_status.set(f"Gerando 0/{len(participantes)}...")
        # O atalho do último arquivo só volta quando houver um lote novo.
        self._rotulo_ultimo_arquivo.grid_remove()
        self._atualizar_estado_da_interface()
        self._log(f"Iniciando a geração de {len(participantes)} certificado(s).")

        self._iniciar_thread(
            lambda: self._worker_gerar(participantes, modelo_para_gerar, config),
            "gerar-certificados",
            trava_pdf=False,  # o gerador segura a trava por certificado
        )

    def otimizar_modelo(self) -> None:
        """Pergunta e reamostra as imagens do modelo selecionado (uma vez)."""
        nome = self._var_modelo.get()
        if not nome or self._otimizando or self._gerando:
            return
        if not messagebox.askyesno(
            "Otimizar modelo",
            f"Reduzir o tamanho de '{nome}'?\n\n"
            "As imagens acima de 150 dpi são reamostradas e recomprimidas. "
            "Se o arquivo não ficar menor, ou se a aparência mudar além do "
            "tolerável, o original é mantido.\n\n"
            "O original fica guardado na pasta de modelos.",
        ):
            return
        self._otimizando = True
        self._botao_otimizar_modelo.configure(state="disabled")
        self._var_status.set(f"Otimizando {nome}...")

        def trabalho() -> None:
            try:
                resultado = templates.otimizar_modelo(nome)
            except Exception as erro:  # noqa: BLE001 - vira mensagem na interface
                self.fila_eventos.put(("otimizado", None, _mensagem_de_erro(erro, "Falha ao otimizar.")))
                return
            self.fila_eventos.put(("otimizado", resultado, ""))

        self._iniciar_thread(trabalho, "otimizar-modelo")

    def _ao_otimizar_modelo(self, resultado: Any, erro: str) -> None:
        """Mostra o antes/depois da otimização e recarrega o modelo."""
        self._otimizando = False
        self._botao_otimizar_modelo.configure(state="normal")
        self._var_status.set("Pronto")
        if resultado is None:
            messagebox.showerror("Otimizar modelo", erro)
            return
        mb = 1024 * 1024
        medidas = (
            f"Antes: {resultado.antes / mb:.2f} MB\n"
            f"Depois: {resultado.depois / mb:.2f} MB ({resultado.reducao:.0%} menor)\n"
            f"Imagens reamostradas: {resultado.imagens_reamostradas}\n"
            f"Diferença visual média: {resultado.diferenca_media:.2f} de 255"
        )
        if resultado.backup is None:
            self._log(f"Modelo mantido sem mudança. {medidas.replace(chr(10), ' | ')}", nivel="aviso")
            messagebox.showinfo("Otimizar modelo", f"O modelo foi mantido como estava.\n\n{medidas}")
            return
        self._log(f"Modelo otimizado. {medidas.replace(chr(10), ' | ')}", nivel="sucesso")
        messagebox.showinfo(
            "Otimizar modelo",
            f"{medidas}\n\nO original foi guardado como '{Path(resultado.backup).name}'.",
        )
        self._recarregar_modelos()

    def _worker_gerar(
        self,
        participantes: list[Participante],
        modelo: Modelo,
        config: gerador.ConfiguracaoGeracao,
    ) -> None:
        """
        Produz os certificados. Roda fora da thread da interface.

        Args:
            participantes: Participantes a processar.
            modelo: Modelo (template) dos certificados.
            config: Configuração da geração.
        """
        try:
            resultado = gerador.gerar_certificados(
                participantes,
                modelo,
                config,
                callback_progresso=self._notificar_progresso,
            )
        except CancelarGeracao as sinal:
            # O que saiu antes do cancelamento também pode ser enviado.
            parcial = getattr(sinal, "resultado_parcial", None)
            self.fila_eventos.put(("cancelado", self._gerados, parcial))
            return
        except Exception as erro:  # noqa: BLE001 - vira mensagem na interface
            self.fila_eventos.put(
                ("erro", _mensagem_de_erro(erro, "A geração foi interrompida."))
            )
            return

        self.fila_eventos.put(("concluido", resultado))

    def _notificar_progresso(self, atual: int, total: int, nome: str) -> None:
        """
        Callback do gerador: publica o progresso e verifica o cancelamento.

        Roda na thread de trabalho, por isso só toca na fila e num contador
        próprio — nunca em um widget.

        Args:
            atual: Quantidade já processada.
            total: Total de participantes.
            nome: Nome do participante recém-processado.

        Raises:
            CancelarGeracao: Se o usuário pediu para interromper.
        """
        self._gerados = atual
        self.fila_eventos.put(("progresso", atual, total, nome))

        if self._cancelar:
            raise CancelarGeracao()

    def previsualizar(self) -> None:
        """Gera o certificado do primeiro participante filtrado e mostra o resultado."""
        self._previsualizar_participantes(1)

    def previsualizar_aleatorios(self) -> None:
        """
        Gera e mostra a prévia de cinco participantes sorteados.

        Sorteia sem repetir quando o filtro tem menos de cinco pessoas, e
        ordena os escolhidos por tamanho de nome: assim a cascata mostra o
        caso mais apertado (nome mais longo) por último, que é o que costuma
        estourar o retângulo.
        """
        self._previsualizar_participantes(QUANTIDADE_PREVIEW_ALEATORIO)

    def _previsualizar_participantes(self, quantidade: int) -> None:
        """
        Gera e mostra a prévia de `quantidade` participantes do filtro atual.

        Cada participante vira uma Toplevel própria, com o certificado real
        gerado em arquivo dentro da pasta de pré-visualização. O PDF só é
        apagado quando a janela fecha, para que o botão "Abrir no leitor
        padrão" tenha o que abrir.

        Args:
            quantidade: Quantos participantes pré-visualizar (1 ou 5).
        """
        participantes = self._participantes_filtrados()

        # O filtro vazio é tratado antes da validação geral, para ter a sua
        # própria mensagem: quem troca a palestra e esvazia a lista precisa
        # saber disso, e não receber a validação de Bloco C junto. A condição
        # evita a mensagem errada quando nem chegou a carregar planilha.
        if self._dados is not None and not participantes:
            messagebox.showwarning(
                "Sem participantes", "Nenhum participante atende ao filtro atual."
            )
            return

        problema = self._validar_antes_de_gerar()
        if problema is not None:
            messagebox.showwarning("Antes de pré-visualizar", problema)
            return

        modelo = self.dados_state.get("modelo")
        if modelo is None:
            return

        if quantidade >= len(participantes):
            escolhidos = list(participantes)
        else:
            escolhidos = sorted(
                random.sample(participantes, quantidade),
                key=lambda p: len(p.nome),
            )

        # Snapshot na thread principal: a configuração e o modelo saem daqui
        # congelados, e não podem mudar enquanto a thread trabalha.
        config = self._configuracao_atual()
        modelo_para_previa = deepcopy(modelo)
        self._reparar_assinatura_que_cobre_data(modelo_para_previa)
        self._aplicar_assinatura_no_modelo(modelo_para_previa)

        self._var_status.set(f"Gerando {len(escolhidos)} prévia(s)...")

        def trabalho() -> None:
            """Gera e rasteriza um certificado por participante."""
            for participante in escolhidos:
                # A criação da pasta entra no `try`: uma pasta que não abre
                # (disco cheio, antivírus segurando) é falha da mesma prévia,
                # e não um erro inesperado que derrubaria o laço inteiro.
                pasta_preview: Path | None = None
                try:
                    pasta_preview = _criar_pasta_preview()
                    config_local = replace(
                        config, pasta_saida=str(pasta_preview), sobrescrever=True
                    )
                    caminho = Path(
                        gerador.gerar_certificado(
                            participante, modelo_para_previa, config_local
                        )
                    )
                    # O preview é o certificado já preenchido: um `Modelo`
                    # apontando para o arquivo gerado é a forma de reaproveitar
                    # o rasterizador.
                    imagem = templates.gerar_preview(
                        replace(modelo_para_previa, caminho=caminho),
                        largura_max=TAMANHO_CANVAS_PREVIEW[0],
                    )
                except Exception as erro:  # noqa: BLE001
                    # A pasta é descartada aqui: sem PDF gerado, não há o que
                    # abrir no leitor, e a Toplevel vai mostrar só o erro.
                    if pasta_preview is not None:
                        _descartar_pasta_preview(pasta_preview)
                    self.fila_eventos.put(
                        (
                            "preview_falha",
                            participante.nome,
                            "Não foi possível gerar a prévia.",
                            _detalhar_erro(erro),
                        )
                    )
                    continue

                # O arquivo fica em disco: só a Toplevel, ao fechar, o apaga.
                self.fila_eventos.put(
                    ("preview_pronta", imagem, participante.nome, caminho, pasta_preview)
                )

        self._iniciar_thread(trabalho, "pre-visualizar")

    def abrir_pasta_saida(self) -> None:
        """Abre a pasta de saída no explorador de arquivos.

        Depois de um lote, abre a pasta daquela execução
        (`saida/AAAA-MM-DD_HHMM_<evento>/`); antes disso, a `saida/` dentro da
        pasta de dados do usuário.
        """
        pasta = self._ultima_pasta_execucao
        if pasta is None or not Path(pasta).is_dir():
            pasta = armazenamento.obter_pasta_saida_padrao()
        try:
            _abrir_pasta(pasta)
        except OSError as erro:
            messagebox.showerror(
                "Não foi possível abrir a pasta",
                _mensagem_de_erro(erro, "Erro ao abrir a pasta de saída."),
            )

    # ------------------------------------------------------------------
    # Ações: assinatura do coordenador
    # ------------------------------------------------------------------
    def _abrir_ultimo_arquivo(self, _evento: Any = None) -> None:
        """Abre o último certificado gerado no leitor padrão, sem lançar erro."""
        if self._ultimo_arquivo is None:
            return
        _abrir_arquivo_com_protecao(self._ultimo_arquivo)

    def _escolher_assinatura(self) -> None:
        """
        Escolhe a imagem da assinatura e a copia para a pasta de assinaturas.

        O arquivo é COPIADO (e não apenas referenciado) para a pasta
        `assinaturas/` da pasta de dados, com o nome fixo
        `assinatura_coordenador.<ext>`. Assim o caminho gravado em
        `config_evento.json` continua válido quando o programa é movido ou
        reinstalado, e um `.exe` não depende de um arquivo solto no desktop.

        O caminho escolhido é gravado em `config_evento.json` imediatamente,
        e é ele que o bloco "assinatura" do modelo recebe na geração.
        """
        origem = filedialog.askopenfilename(
            title="Escolher imagem da assinatura",
            initialdir=_pasta_do_ultimo_arquivo(TIPO_RECENTE_ASSINATURA),
            filetypes=TIPOS_ASSINATURA,
        )
        if not origem:
            return

        caminho_origem = Path(origem)

        try:
            pasta_assinaturas = armazenamento.obter_pasta_assinaturas()
        except OSError as erro:
            messagebox.showerror(
                "Não foi possível usar a assinatura",
                _mensagem_de_erro(erro, "Falha ao acessar a pasta de assinaturas."),
            )
            return

        destino = pasta_assinaturas / f"assinatura_coordenador{caminho_origem.suffix.lower()}"
        # O carimbo é capturado ANTES da cópia: o arquivo é sempre gravado
        # sob o mesmo nome canônico, e só a comparação de conteúdo diz se a
        # assinatura mudou de verdade (ver `_carimbo_de_arquivo`).
        carimbo_antes = _carimbo_de_arquivo(destino)
        # Escolher de novo o arquivo que já está na pasta não é erro: é só
        # uma seleção. Sem esta checagem, o `shutil.copy2` levantaria
        # `SameFileError` ao copiar um arquivo para cima dele mesmo.
        mesmo_arquivo = destino.exists() and destino.resolve() == caminho_origem.resolve()

        if destino.exists() and not mesmo_arquivo:
            substituir = messagebox.askyesno(
                "Assinatura já existe",
                f"Já existe uma assinatura chamada '{destino.name}'.\n\n"
                "Substituir pelo arquivo escolhido?",
            )
            if not substituir:
                return

        if not mesmo_arquivo:
            try:
                shutil.copy2(caminho_origem, destino)
            except OSError as erro:
                messagebox.showerror(
                    "Não foi possível usar a assinatura",
                    _mensagem_de_erro(erro, "Falha ao copiar o arquivo."),
                )
                return

        armazenamento.registrar_caminho_recente(TIPO_RECENTE_ASSINATURA, destino)
        self._var_assinatura.set(str(destino))
        self._salvar_config_evento()
        self._atualizar_estado_da_interface()

        # Se a aba de edição já tem um bloco "assinatura", ele passa a apontar
        # para o arquivo novo: o que o operador vê na prévia é o que sai.
        if self._modelo_em_edicao is not None and self._modelo_em_edicao.versao == 2:
            bloco = self._modelo_em_edicao.blocos.get(NOME_BLOCO_ASSINATURA)
            if bloco is not None and bloco.get("tipo") == "imagem":
                arquivo_mudou = (
                    str(bloco.get("caminho", "")) != str(destino)
                    or carimbo_antes != _carimbo_de_arquivo(destino)
                )
                bloco["caminho"] = str(destino)
                if arquivo_mudou and self._posicionar_assinatura_acima_da_data(
                    self._modelo_em_edicao, bloco
                ):
                    self._log(
                        "Assinatura ajustada na zona do rodapé "
                        "(entre data e linha impressa)."
                    )
                self._redesenhar_preview()

        self._log(f"Assinatura selecionada: {destino.name}.", nivel="sucesso")

    def _remover_assinatura(self) -> None:
        """Limpa a assinatura escolhida e apaga o registro em config_evento.json."""
        if not self._var_assinatura.get().strip():
            return

        self._var_assinatura.set("")
        self._salvar_config_evento()
        self._atualizar_estado_da_interface()
        self._log("Assinatura removida dos dados do evento.")

    def _aplicar_assinatura_no_modelo(self, modelo: Modelo) -> None:
        """
        Escreve a assinatura do Bloco C nos blocos "assinatura" do modelo.

        Só os blocos cujo nome é `assinatura` são tocados: um bloco de imagem
        com outro nome (logotipo, brasão) tem o seu próprio caminho e não pode
        ser sobrescrito pela assinatura do coordenador.

        Quando o caminho muda (arquivo novo, ou bloco que nasceu vazio), o
        bloco é reposicionado na zona do rodapé entre a data e a linha
        impressa: a altura da imagem mudou junto, e a posição antiga valia
        para a proporção antiga. Caminho igual deixa a geometria intacta,
        preservando o ajuste fino manual do operador.

        Args:
            modelo: Cópia do modelo que será usada na geração/na prévia.
        """
        caminho = self._var_assinatura.get().strip()
        if not caminho or modelo.versao != 2:
            return

        bloco = modelo.blocos.get(NOME_BLOCO_ASSINATURA)
        if bloco is not None and bloco.get("tipo") == "imagem":
            if str(bloco.get("caminho", "")) != caminho:
                bloco["caminho"] = caminho
                self._posicionar_assinatura_acima_da_data(modelo, bloco)

    def _y_da_linha_de_data(self, modelo: Modelo) -> float:
        """
        Y da linha "cidade, data" do modelo em edição.

        É o y do bloco `local_data` quando existe (o operador pode ter
        calibrado a linha em outro lugar), ou a fração padrão do preset
        quando não existe — a mesma que `FRACAO_Y_LOCAL_DATA` descreve.
        Em bloco "paragrafo" o topo é `retangulo[1]`; em bloco "linha" é a
        própria chave `y`.

        Args:
            modelo: Modelo em edição (schema v2).

        Returns:
            float: Y da linha de data, em pontos.
        """
        bloco = modelo.blocos.get(NOME_BLOCO_LOCAL_DATA)
        if isinstance(bloco, dict):
            try:
                if bloco.get("tipo") == "paragrafo":
                    return float(bloco.get("retangulo", [0.0, 0.0, 0.0, 0.0])[1])
                if bloco.get("tipo") == "linha":
                    return float(bloco.get("y", modelo.altura * FRACAO_Y_LOCAL_DATA))
            except (TypeError, ValueError):
                pass
        return modelo.altura * FRACAO_Y_LOCAL_DATA

    def _posicionar_assinatura_acima_da_data(
        self,
        modelo: Modelo,
        bloco: dict[str, Any],
        somente_se_cobrir: bool = False,
    ) -> bool:
        caminho = str(bloco.get("caminho", "")).strip()
        if not caminho:
            return False

        arquivo = Path(caminho)
        if not arquivo.is_absolute():
            arquivo = armazenamento.obter_pasta_dados() / arquivo

        from PIL import Image  # noqa: PLC0415 - import tardio é intencional

        try:
            with Image.open(arquivo) as imagem:
                largura_px, altura_px = imagem.size
                if largura_px <= 0 or altura_px <= 0:
                    return False
                rgba = imagem.convert("RGBA")
                a = rgba.getchannel("A")
                caixa_tinta = a.point(lambda v: 255 if v > 30 else 0).getbbox()
        except Exception:  # noqa: BLE001
            return False

        if caixa_tinta is None:
            return False
        t0, v0, t1, v1 = caixa_tinta

        altura_pagina = float(modelo.altura)
        pe_alvo = altura_pagina * FRACAO_Y_PE_ASSINATURA

        bloco_local = modelo.blocos.get(NOME_BLOCO_LOCAL_DATA)
        if isinstance(bloco_local, dict) and bloco_local.get("tipo") == "linha":
            y_topo_data = float(bloco_local.get("y", 0.0))
            tamanho_data = float(bloco_local.get("tamanho", 19.0))
            teto = y_topo_data + tamanho_data * 1.334 + MARGEM_ABAIXO_DA_DATA
        else:
            teto = altura_pagina * FRACAO_Y_TETO_ASSINATURA

        max_altura = pe_alvo - teto
        if max_altura < 1.0:
            max_altura = altura_pagina * FRACAO_ALTURA_MAX_ASSINATURA

        largura = float(bloco.get("largura", LARGURA_ASSINATURA_PADRAO))
        try:
            y_atual = float(bloco.get("y", 0.0))
        except (TypeError, ValueError):
            y_atual = 0.0

        fator = largura / largura_px if largura_px > 0 else 1.0
        altura_tinta = (v1 - v0) * fator
        topo_tinta = y_atual + v0 * fator
        pe_tinta = y_atual + v1 * fator

        fora_da_zona = (
            topo_tinta < teto - 0.5
            or pe_tinta > pe_alvo + 0.5
            or altura_tinta > max_altura + 0.5
        )
        if somente_se_cobrir and not fora_da_zona:
            return False

        largura_nova = largura
        if altura_tinta > max_altura:
            if altura_tinta > 0:
                largura_nova = largura * max_altura / altura_tinta
            else:
                largura_nova = largura

        largura_nova = max(1.0, largura_nova)
        y_novo = pe_alvo - v1 * (largura_nova / largura_px) if largura_px > 0 else y_atual
        if y_novo < 0.0:
            y_novo = 0.0

        bloco["largura"] = round(largura_nova, 1)
        bloco["y"] = round(y_novo, 1)

        controles = self._controles_campos.get(NOME_BLOCO_ASSINATURA)
        if controles is not None:
            if "y" in controles:
                controles["y"].set(f"{bloco['y']:.1f}")
            if "largura" in controles:
                controles["largura"].set(f"{bloco['largura']:.1f}")
        return True

    def _reparar_assinatura_que_cobre_data(self, modelo: Modelo) -> None:
        """
        Corrige, em memória, uma assinatura que não cabe na zona do rodapé.
        Reposiciona SOMENTE se a tinta sair da zona [teto, pé] ou ultrapassar
        a altura máxima. Se já estiver dentro, NÃO mexe (preserva ajuste manual).
        A assinatura NUNCA pode ser movida para acima do teto.
        """
        if modelo.versao != 2:
            return
        bloco = modelo.blocos.get(NOME_BLOCO_ASSINATURA)
        if not isinstance(bloco, dict) or bloco.get("tipo") != "imagem":
            return
        if self._posicionar_assinatura_acima_da_data(modelo, bloco, somente_se_cobrir=True):
            self._log(
                "Assinatura reposicionada: a tinta saiu da zona do rodapé "
                "(entre o texto da data e a linha impressa)."
            )

    # ------------------------------------------------------------------
    # Persistência: Bloco C — Dados do evento
    # ------------------------------------------------------------------
    def _salvar_config_evento(self) -> None:
        """
        Grava os valores do Bloco C em ``config_evento.json``, na pasta de
        dados do usuário.

        AVISO DE PRIVACIDADE: o arquivo contém o nome do coordenador
        (dado pessoal básico). Ele é local e nunca enviado a lugar algum;
        o README documenta a existência desse cache.
        """
        dados_json = {
            "nome_palestra":      self._var_nome_palestra.get(),
            "data_evento":        self._var_data_evento.get(),
            "carga_horaria":      self._var_carga_horaria.get(),
            "projeto":            self._var_projeto.get(),
            "cidade":             self._var_cidade.get(),
            "data_emissao":       self._var_data_emissao.get(),
            "coordenador":        self._var_coordenador.get(),
            "cargo_coordenador":  self._var_cargo_coordenador.get(),
            "assinatura":         self._var_assinatura.get(),
        }
        caminho = armazenamento.obter_caminho_config_evento()
        try:
            caminho.write_text(
                json.dumps(dados_json, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as err:
            print(f"[gui] Não foi possível salvar config_evento.json: {err}", file=sys.stderr)

    def _carregar_config_evento(self) -> None:
        """
        Restaura os valores do Bloco C a partir de ``config_evento.json``.

        Na primeira execução depois da mudança para a pasta de dados, o
        arquivo que ficou na raiz do projeto é importado automaticamente, para
        que a migração não apague um cadastro já preenchido.

        Erros de I/O ou JSON corrompido são ignorados silenciosamente e
        registrados em stderr, para não impedir a abertura da janela.
        """
        try:
            armazenamento.importar_config_evento_do_projeto()
        except OSError as err:
            print(f"[gui] Não foi possível importar config_evento.json: {err}", file=sys.stderr)

        caminho = armazenamento.obter_caminho_config_evento()
        if not caminho.is_file():
            return
        try:
            dados_json = json.loads(caminho.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as err:
            print(
                f"[gui] config_evento.json ignorado (arquivo corrompido): {err}",
                file=sys.stderr,
            )
            return

        mapa = {
            "nome_palestra":     self._var_nome_palestra,
            "data_evento":       self._var_data_evento,
            "carga_horaria":     self._var_carga_horaria,
            "projeto":           self._var_projeto,
            "cidade":            self._var_cidade,
            "data_emissao":      self._var_data_emissao,
            "coordenador":       self._var_coordenador,
            "cargo_coordenador": self._var_cargo_coordenador,
            "assinatura":        self._var_assinatura,
        }
        for chave, var in mapa.items():
            valor = dados_json.get(chave)
            if isinstance(valor, str):
                var.set(valor)

    # ------------------------------------------------------------------
    # Ações: edição de template
    # ------------------------------------------------------------------
    def _recarregar_campos(self) -> None:
        """Relê os campos do modelo em edição a partir do JSON em disco."""
        if self._modelo_em_edicao is None:
            return
        self._carregar_modelo_para_edicao(self._var_modelo_edicao.get())

    def _modelo_v2_em_edicao(self) -> Modelo | None:
        """
        Devolve o modelo em edição quando ele usa o schema v2 (blocos).

        Os botões de adicionar/remover bloco e o preset de rodapé só fazem
        sentido no schema v2: em v1 a renderização é feita por campos
        posicionais, e não existe um conjunto de blocos para gerenciar. Centralizar
        a verificação aqui evita repetir a mesma mensagem de aviso em cada ação.

        Returns:
            Modelo | None: O modelo em edição, ou None quando não há modelo ou
            ele é v1 (neste caso o aviso já foi exibido).
        """
        modelo = self._modelo_em_edicao
        if modelo is None:
            messagebox.showwarning(
                "Editar template", "Escolha um modelo primeiro.", parent=self
            )
            return None

        if modelo.versao != 2:
            messagebox.showwarning(
                "Editar template",
                f"O modelo '{modelo.nome}' usa o schema v1 (campos posicionais).\n\n"
                "Adicionar, remover blocos e o preset de rodapé só existem no "
                "schema v2.",
                parent=self,
            )
            return None

        return modelo

    def _adicionar_bloco(self) -> None:
        """
        Cria um bloco novo no modelo em edição, com valores neutros.

        O bloco nasce no meio da página e com um texto de exemplo, para que
        apareça logo na prévia. O operador ajusta o conteúdo, o tipo e a
        posição pelos controles; nada é gravado no JSON até "Salvar no JSON".
        """
        modelo = self._modelo_v2_em_edicao()
        if modelo is None:
            return

        nome = simpledialog.askstring(
            "Adicionar bloco",
            "Nome do novo bloco:\n\n"
            "Use apenas minúsculas, dígitos e underscore.\n"
            "Exemplos: corpo, local_data, assinatura",
            initialvalue="",
            parent=self,
        )
        if nome is None:
            return  # cancelado

        nome = nome.strip()
        if not REGEX_NOME_BLOCO.match(nome):
            messagebox.showerror(
                "Nome inválido",
                f"'{nome}' não é um nome de bloco válido.\n\n"
                "A regra é: começa por letra minúscula e só usa letras "
                "minúsculas, dígitos e underscore.",
                parent=self,
            )
            return

        if nome in modelo.blocos:
            messagebox.showwarning(
                "Bloco já existe",
                f"O modelo já tem um bloco chamado '{nome}'.\n\n"
                "Escolha outro nome.",
                parent=self,
            )
            return

        tipo = simpledialog.askstring(
            "Adicionar bloco",
            f"Tipo do bloco '{nome}':\n\n"
            "  1 - linha      (uma ou mais linhas com âncora)\n"
            "  2 - paragrafo  (texto corrido com quebra automática)\n"
            "  3 - imagem     (assinatura ou logotipo)\n\n"
            "Digite 1, 2, 3, linha, paragrafo ou imagem:",
            initialvalue="1",
            parent=self,
        )
        if tipo is None:
            return  # cancelado

        tipo = tipo.strip().lower()
        if tipo in ("1", "linha"):
            tipo = "linha"
        elif tipo in ("2", "paragrafo"):
            tipo = "paragrafo"
        elif tipo in ("3", "imagem"):
            tipo = "imagem"
        else:
            messagebox.showerror(
                "Tipo inválido",
                f"'{tipo}' não é um tipo válido.\n\n"
                "Use '1'/'linha', '2'/'paragrafo' ou '3'/'imagem'.",
                parent=self,
            )
            return

        modelo.blocos[nome] = self._bloco_neutro(tipo, modelo.largura, modelo.altura)

        self._montar_controles_campos(modelo)
        self._redesenhar_preview()
        self._log(f"Bloco '{nome}' ({tipo}) adicionado ao modelo '{modelo.nome}'.")

    @staticmethod
    def _bloco_neutro(tipo: str, largura: float, altura: float) -> dict[str, Any]:
        """
        Monta um bloco v2 novo, com valores neutros e centralizados.

        Serve tanto para "Adicionar bloco" quanto para o preset de rodapé, que
        só muda texto, tamanho e posição. Os valores de fonte e cor são os
        neutros do projeto (os mesmos de `templates.criar_config_padrao`):
        quem quiser o texto novo com a cara do template apaga essas duas
        chaves do JSON e deixa o gerador herdar o estilo do PDF original.

        Args:
            tipo: `"linha"`, `"paragrafo"` ou `"imagem"`.
            largura: Largura da página do modelo, em pontos.
            altura: Altura da página do modelo, em pontos.

        Returns:
            dict[str, Any]: Dicionário do bloco, no schema v2.
        """
        if tipo == "imagem":
            return {
                "tipo": "imagem",
                "caminho": "",
                "x": largura / 2,
                "y": altura * FRACAO_Y_ASSINATURA,
                "largura": LARGURA_ASSINATURA_PADRAO,
                "ancora": "center",
                "opacidade": 1.0,
            }

        if tipo == "linha":
            return {
                "tipo": "linha",
                "x": largura / 2,
                "y": altura * 0.5,
                "ancora": "center",
                "texto": "{nome}",
                "fonte": FONTE_RODAPE_PADRAO,
                "tamanho": TAMANHO_RODAPE_PADRAO,
                "cor": "#000000",
            }

        return {
            "tipo": "paragrafo",
            "retangulo": [largura * 0.10, altura * 0.40, largura * 0.90, altura * 0.60],
            "texto": "Texto do bloco {nome}",
            "fonte": FONTE_RODAPE_PADRAO,
            "tamanho": TAMANHO_RODAPE_PADRAO,
            "cor": "#000000",
            "alinhamento": "center",
            "espacamento_linhas": 1.3,
        }

    def _remover_bloco(self) -> None:
        """
        Remove um bloco do modelo em edição, depois de confirmar.

        Não grava nada no JSON: quem decide é o botão "Salvar no JSON", e assim
        dá para voltar atrás com "Recarregar do JSON". Um modelo sem nenhum
        bloco é recusado — sem nenhum bloco não há nada para renderizar, e a
        prévia sairia em branco sem deixar claro que houve um engano.
        """
        modelo = self._modelo_v2_em_edicao()
        if modelo is None:
            return

        if len(modelo.blocos) <= 1:
            messagebox.showwarning(
                "Remover bloco",
                f"O modelo '{modelo.nome}' tem um único bloco.\n\n"
                "Não é possível ficar sem nenhum: um modelo sem blocos gera um "
                "certificado em branco.",
                parent=self,
            )
            return

        nome = simpledialog.askstring(
            "Remover bloco",
            "Nome do bloco a remover:\n\n"
            f"Blocos atuais: {', '.join(modelo.blocos)}",
            initialvalue="",
            parent=self,
        )
        if nome is None:
            return  # cancelado

        nome = nome.strip()
        if nome not in modelo.blocos:
            messagebox.showwarning(
                "Bloco não encontrado",
                f"Não existe um bloco chamado '{nome}'.\n\n"
                f"Blocos atuais: {', '.join(modelo.blocos)}",
                parent=self,
            )
            return

        if not messagebox.askyesno(
            "Remover bloco",
            f"Remover o bloco '{nome}' do modelo '{modelo.nome}'?\n\n"
            "O JSON em disco não muda até você clicar em 'Salvar no JSON'.",
            parent=self,
        ):
            return

        del modelo.blocos[nome]

        self._montar_controles_campos(modelo)
        self._redesenhar_preview()
        self._log(f"Bloco '{nome}' removido do modelo '{modelo.nome}'.")

    def _adicionar_assinatura(self) -> None:
        """
        Cria (ou reposiciona) o bloco de imagem da assinatura no modelo.

        Atalho do preset de rodapé: monta somente o bloco `"assinatura"`, com
        a largura padrão e o pé da tinta ancorado logo acima da linha de
        data (quando já há assinatura escolhida; sem arquivo, o posicionamento
        automático acontece na hora em que a assinatura for escolhida).
        Quando o Bloco C já tem uma assinatura escolhida, o caminho dela vem
        junto — e, se ainda não houver nenhuma, o diálogo de escolha é aberto
        em seguida, porque um bloco de imagem sem arquivo não imprime nada.

        Os blocos existentes com o mesmo nome são substituídos apenas depois
        de confirmação: um rodapé já calibrado não pode sumir sem aviso.
        """
        modelo = self._modelo_v2_em_edicao()
        if modelo is None:
            return

        existente = modelo.blocos.get(NOME_BLOCO_ASSINATURA)
        if existente is not None and existente.get("tipo") != "imagem":
            messagebox.showwarning(
                "Nome já usado",
                f"O modelo '{modelo.nome}' já tem um bloco chamado "
                f"'{NOME_BLOCO_ASSINATURA}' que não é do tipo imagem.\n\n"
                "Renomeie ou remova esse bloco antes de adicionar a assinatura.",
                parent=self,
            )
            return

        if existente is not None and not messagebox.askyesno(
            "Assinatura já existe",
            f"O modelo '{modelo.nome}' já tem o bloco '{NOME_BLOCO_ASSINATURA}'.\n\n"
            "Recriá-lo zera a posição e a largura atuais (o arquivo da "
            "assinatura escolhido é mantido).\n\nDeseja continuar?",
            parent=self,
        ):
            return

        bloco = self._bloco_neutro("imagem", modelo.largura, modelo.altura)
        caminho = self._var_assinatura.get().strip()
        if caminho:
            bloco["caminho"] = caminho
        self._posicionar_assinatura_acima_da_data(modelo, bloco)

        modelo.blocos[NOME_BLOCO_ASSINATURA] = bloco

        self._montar_controles_campos(modelo)
        self._redesenhar_preview()
        self._log(f"Bloco '{NOME_BLOCO_ASSINATURA}' (imagem) adicionado ao modelo '{modelo.nome}'.")

        if not caminho:
            # Sem arquivo não há o que desenhar: aproveita para perguntar.
            self._escolher_assinatura()

    def _aplicar_preset_rodape(self) -> None:
        """
        Cria (ou substitui) os blocos do rodapé de assinatura.

        Rodapé de certificado é um conjunto só: a linha "cidade, data", a
        IMAGEM da assinatura e a linha de nome/cargo do coordenador. Escrever
        os três à mão — nome, âncora, texto, posição — é repetitivo e propenso
        a erro, então o preset monta os três de uma vez, centralizados e nas
        posições relativas.

        As posições das linhas são frações da altura da página: servem de
        ponto de partida para qualquer tamanho, e o operador ajusta o Y
        fino pelos controles. A imagem da assinatura não fica numa fração
        fixa — com o arquivo conhecido, o pé da tinta é ancorado logo
        acima da linha "cidade, data" recém-criada, para a assinatura
        nunca descer por cima do número da data.

        A COR das linhas é de propósito deixada de fora do dicionário: sem
        `cor` declarada, o gerador lê a cor do span do PDF original naquela
        região e escreve o texto novo na mesma cor do rodapé impresso. Fixar
        `#000000` aqui faria o rodapé sair preto num certificado roxo. Já o
        TAMANHO é declarado, porque tamanho — ao contrário de fonte e cor —
        não é herdado. A imagem não herda nada: ela é inserida como está.

        O arquivo da assinatura vem do Bloco C quando já houver um escolhido;
        caso contrário o bloco nasce sem caminho e a prévia deixa de desenhá-lo
        (o gerador avisa em stderr e não falha o lote).

        Os blocos existentes com esses nomes são substituídos, e não mesclados:
        um preset precisa dar um resultado previsível, senão a segunda aplicação
        acumularia sobre a primeira.
        """
        modelo = self._modelo_v2_em_edicao()
        if modelo is None:
            return

        nomes_preset = (
            NOME_BLOCO_ASSINATURA,
            NOME_BLOCO_LOCAL_DATA,
            NOME_BLOCO_COORDENADOR,
        )
        substitui = [
            nome
            for nome in nomes_preset
            if nome in modelo.blocos
        ]
        aviso = (
            "Isto cria (ou substitui) os blocos "
            f"'{NOME_BLOCO_ASSINATURA}', '{NOME_BLOCO_LOCAL_DATA}' e "
            f"'{NOME_BLOCO_COORDENADOR}' no modelo '{modelo.nome}'."
        )
        if substitui:
            aviso += f"\n\nJá existem e serão substituídos: {', '.join(substitui)}."
        aviso += (
            "\n\nA cor das linhas é herdada do PDF original; o tamanho é "
            f"{TAMANHO_RODAPE_PADRAO:g} pt e pode ser ajustado aqui mesmo."
        )
        if not self._var_assinatura.get().strip():
            aviso += (
                "\n\nAinda não há assinatura escolhida no bloco 3: o bloco de "
                "imagem entra vazio e você escolhe a imagem pelo botão "
                "'Escolher imagem...'."
            )
        aviso += "\n\nO JSON em disco não muda até você clicar em 'Salvar no JSON'."

        if not messagebox.askyesno("Preset: rodapé de assinatura", aviso, parent=self):
            return

        largura, altura = modelo.largura, modelo.altura

        def linha_rodape(y: float, texto: str) -> dict[str, Any]:
            """Monta uma linha de rodapé centralizada, sem cor declarada."""
            bloco = self._bloco_neutro("linha", largura, altura)
            bloco["y"] = y
            bloco["texto"] = texto
            # A cor do rodapé vem do PDF; só o gerador decide onde lê-la.
            bloco.pop("cor", None)
            return bloco

        # Assinatura: imagem centralizada, acima da linha do coordenador.
        bloco_assinatura = self._bloco_neutro("imagem", largura, altura)
        anterior = modelo.blocos.get(NOME_BLOCO_ASSINATURA)
        if isinstance(anterior, dict) and anterior.get("tipo") == "imagem":
            # Um caminho já calibrado não é perdido pelo preset.
            bloco_assinatura["caminho"] = str(anterior.get("caminho", ""))
        if not bloco_assinatura["caminho"]:
            bloco_assinatura["caminho"] = self._var_assinatura.get().strip()

        modelo.blocos[NOME_BLOCO_ASSINATURA] = bloco_assinatura
        modelo.blocos[NOME_BLOCO_LOCAL_DATA] = linha_rodape(
            altura * FRACAO_Y_LOCAL_DATA, "{cidade}, {data_emissao}"
        )
        modelo.blocos[NOME_BLOCO_COORDENADOR] = linha_rodape(
            altura * FRACAO_Y_COORDENADOR, "{coordenador}\n{cargo_coordenador}"
        )
        # Chamado depois das linhas para que a ancoragem leia o local_data
        # recém-criado; sem arquivo o bloco mantém o y de partida e o
        # posicionamento acontece quando a assinatura for escolhida.
        self._posicionar_assinatura_acima_da_data(modelo, bloco_assinatura)

        self._montar_controles_campos(modelo)
        self._redesenhar_preview()
        self._log(f"Preset de rodapé aplicado ao modelo '{modelo.nome}'.")

    def aplicar_alteracoes(self) -> bool:
        """
        Escreve os valores dos controles de edição em `modelo.campos` (v1)
        ou `modelo.blocos` (v2).

        Em v2 a máscara entra ou sai do bloco conforme a Checkbutton: marcada
        grava `bloco["mascara"]`, desmarcada remove a chave (ver
        `_aplicar_mascara`).

        A prévia é redesenhada em seguida, para que o efeito da alteração
        fique visível imediatamente.

        Returns:
            bool: True quando os valores foram aplicados; False se algum
            controle estava inválido ou ainda não há modelo em edição.
        """
        modelo = self._modelo_em_edicao
        if modelo is None:
            messagebox.showwarning("Editar template", "Escolha um modelo primeiro.")
            return False

        try:
            if modelo.versao == 2:
                for nome, controles in self._controles_campos.items():
                    bloco = modelo.blocos.get(nome)
                    if bloco is None:
                        continue
                    tipo = bloco.get("tipo", "linha")
                    if tipo == "paragrafo":
                        bloco["texto"] = controles["texto"].get("1.0", "end-1c").rstrip("\n")
                        bloco["retangulo"] = [
                            _ler_numero(controles["x0"], f"{nome} — X0"),
                            _ler_numero(controles["y0"], f"{nome} — Y0"),
                            _ler_numero(controles["x1"], f"{nome} — X1"),
                            _ler_numero(controles["y1"], f"{nome} — Y1"),
                        ]
                        bloco["tamanho"]            = _ler_numero(controles["tamanho"], f"{nome} — Tamanho")
                        bloco["cor"]                = controles["cor"].get()
                        bloco["alinhamento"]        = controles["alinhamento"].get()
                        bloco["espacamento_linhas"] = _ler_numero(
                            controles["espacamento_linhas"], f"{nome} — Espaçamento"
                        )
                        self._aplicar_mascara(nome, controles, bloco, "paragrafo")
                    elif tipo == "imagem":
                        # O caminho não vem dos controles: ele só muda pelo
                        # botão "Escolher imagem...", que já grava no bloco.
                        bloco["x"]         = _ler_numero(controles["x"], f"{nome} — X")
                        bloco["y"]         = _ler_numero(controles["y"], f"{nome} — Y")
                        bloco["largura"]   = _ler_numero(controles["largura"], f"{nome} — Largura")
                        bloco["ancora"]    = controles["ancora"].get()
                        bloco["opacidade"] = _ler_numero(
                            controles["opacidade"], f"{nome} — Opacidade"
                        )
                    else:  # "linha"
                        bloco["texto"]  = controles["texto"].get("1.0", "end-1c").rstrip("\n")
                        bloco["x"]      = _ler_numero(controles["x"], f"{nome} — X")
                        bloco["y"]      = _ler_numero(controles["y"], f"{nome} — Y")
                        bloco["tamanho"]= _ler_numero(controles["tamanho"], f"{nome} — Tamanho")
                        bloco["ancora"] = controles["ancora"].get()
                        bloco["cor"]    = controles["cor"].get()
                        self._aplicar_mascara(nome, controles, bloco, "linha")
            else:
                for nome, controles in self._controles_campos.items():
                    campo = modelo.campos.get(nome)
                    if campo is None:
                        continue
                    campo["x"]      = _ler_numero(controles["x"], f"{nome} — X")
                    campo["y"]      = _ler_numero(controles["y"], f"{nome} — Y")
                    campo["tamanho"]= _ler_numero(controles["tamanho"], f"{nome} — Tamanho")
                    campo["ancora"] = controles["ancora"].get()
                    campo["cor"]    = controles["cor"].get()
        except ValueError as erro:
            messagebox.showerror("Valores inválidos", str(erro))
            return False

        self._log(f"Alterações aplicadas ao modelo '{modelo.nome}'.")
        # Aplicar não grava no JSON: os blocos mudaram de ●/✓ para ●, exceto
        # os que continuam iguais à referência salva.
        self._atualizar_indicadores()
        self._redesenhar_preview()
        return True

    def salvar_no_json(self) -> None:
        """Grava os campos do modelo em edição no JSON ao lado do PDF."""
        modelo = self._modelo_em_edicao
        if modelo is None:
            messagebox.showwarning("Editar template", "Escolha um modelo primeiro.")
            return

        # Gravar o que está na tela é o que se espera deste botão — mas um
        # controle inválido cancela a gravação, em vez de salvar meio ajustado.
        if not self.aplicar_alteracoes():
            return

        try:
            caminho = templates.salvar_config_modelo(modelo)
        except Exception as erro:  # noqa: BLE001
            messagebox.showerror(
                "Não foi possível salvar", _mensagem_de_erro(erro, "Erro ao gravar o JSON.")
            )
            return

        # A referência dos indicadores passa a ser o arquivo gravado: os blocos
        # recém-salvos viram ✓, e o próximo ajuste volta a marcar ●.
        self._atualizar_referencia_blocos()
        self._atualizar_indicadores()

        self._log(f"Configuração salva em {caminho}", nivel="sucesso")
        messagebox.showinfo(
            "Configuração salva",
            f"As posições dos campos foram gravadas em:\n\n{caminho}\n\n"
            "Os próximos certificados já usarão esses valores.",
        )

    def restaurar_padrao(self) -> None:
        """Descarta as alterações e repopula os controles com o layout padrão."""
        modelo = self._modelo_em_edicao
        if modelo is None:
            messagebox.showwarning("Editar template", "Escolha um modelo primeiro.")
            return

        confirmado = messagebox.askyesno(
            "Restaurar padrão",
            f"Isto descarta as posições atuais do modelo '{modelo.nome}' e volta "
            "ao layout automático.\n\nO JSON em disco não é alterado até você "
            "clicar em 'Salvar no JSON'.\n\nDeseja continuar?",
        )
        if not confirmado:
            return

        campos_padrao = templates.criar_config_padrao(
            modelo.nome, modelo.largura, modelo.altura
        )

        if modelo.versao == 2:
            modelo.blocos = campos_padrao.get("blocos", {})
        else:
            # Em v1, usa um dicionário com formato v1 genérico para não quebrar o schema
            modelo.campos = {
                "nome": {
                    "x": modelo.largura / 2, "y": modelo.altura / 2,
                    "ancora": "center", "fonte": "helv", "tamanho": 36.0, "cor": "#212121",
                    "negrito": False, "italico": False
                }
            }
        self._montar_controles_campos(modelo)
        self._redesenhar_preview()
        self._log(f"Layout padrão restaurado para '{modelo.nome}'.")

    def _montar_controles_campos(self, modelo: Modelo) -> None:
        """
        (Re)constrói os controles de edição dos campos/blocos do modelo.

        Detecta a versão do schema:
            - v1 (`modelo.versao != 2`): campos posicionais com X, Y, Tamanho,
              Âncora e Cor (comportamento original).
            - v2 (`modelo.versao == 2`): coloca a ajuda de máscara no topo da
              área e itera `modelo.blocos`;
                * tipo "paragrafo": exibe Retângulo (4 Spinboxes x0/y0/x1/y1),
                  Tamanho, Cor, Alinhamento, Espaçamento de linhas e o
                  controle opcional de máscara;
                * tipo "linha": exibe os mesmos controles do v1, mais o
                  controle opcional de máscara;
                * tipo "imagem": exibe X, Y, Largura, Âncora, Opacidade e o
                  botão "Escolher imagem..." (sem campo de texto).
              Ao encontrar pelo menos um bloco "paragrafo", mostra o botão
              "Detectar parágrafo automaticamente".

        Args:
            modelo: Modelo em edição.
        """
        for filho in self._area_campos.winfo_children():
            filho.destroy()

        self._controles_campos.clear()
        # Os rótulos dos blocos antigos morreram com os quadros: manter as
        # referências faria `_atualizar_indicadores` escrever em widgets
        # destruídos (TclError em "bad window path name").
        self._indicadores.clear()
        self._quadros_blocos.clear()

        # O botão de detecção é um filho da área, então o `destroy` acima já o
        # derrubou. A referência guardada na instância precisa ir junto: um
        # widget destruído não pode ser reempacotado (o Tcl levanta "bad window
        # path name"), e esta área é remontada toda vez que um bloco é
        # adicionado ou removido.
        if hasattr(self, "_botao_detectar_paragrafo"):
            del self._botao_detectar_paragrafo

        if modelo.versao == 2:
            # Ajuda no TOPO da área: é a primeira coisa lida antes de mexer
            # nos Spinboxes, e faz sentido só para v2 — o schema v1 não tem
            # máscara (nem bloco de imagem), então o texto apontaria para uma
            # opção que não existe.
            ttk.Label(
                self._area_campos,
                text=TEXTO_AJUDA_MASCARA,
                style="Ajuda.TLabel",
                wraplength=620,
                justify="left",
            ).pack(fill="x", pady=(0, 8))
            self._montar_controles_v2(modelo)
        else:
            self._montar_controles_v1(modelo)

    def _criar_indicador_bloco(
        self, quadro: ttk.LabelFrame, nome: str, tipo: str
    ) -> None:
        """
        Cria o rótulo de status (○ ● ✓ !) de um bloco da aba de edição.

        O ícone fica na linha do rótulo do bloco, na última coluna, e é a
        resposta imediata a "esse bloco já está no JSON?": o operador ajusta
        dez Spinboxes por bloco, e sem o indicador não há como saber entre o
        que foi salvo e o que só foi mexido na tela.

        Args:
            quadro: `LabelFrame` do bloco.
            nome: Chave do bloco em `modelo.blocos`.
            tipo: Tipo do bloco, para escolher a coluna livre do ícone.
        """
        # O bloco de imagem ocupa a coluna 4 com o botão "Escolher imagem...";
        # os de texto a usam, mais abaixo, com a entrada de cor.
        coluna = 5 if tipo == "imagem" else 4

        rotulo = ttk.Label(quadro, text="", width=2, anchor="e")
        rotulo.grid(row=0, column=coluna, sticky="e", padx=(6, 0))
        _criar_tooltip(
            rotulo,
            "Status do bloco:\n"
            f"{ICONE_VAZIO} vazio — sem conteúdo\n"
            f"{ICONE_ALTERADO} alterado — ainda não salvo no JSON\n"
            f"{ICONE_SALVO} salvo — igual ao JSON do modelo\n"
            f"{ICONE_PROBLEMA} problema — arquivo da imagem não encontrado",
        )

        self._indicadores[nome] = rotulo
        self._atualizar_indicador(nome)

    def _atualizar_indicador(self, nome: str) -> None:
        """
        Recalcula e escreve o ícone de status de um bloco.

        Args:
            nome: Chave do bloco em `modelo.blocos`.
        """
        rotulo = self._indicadores.get(nome)
        modelo = self._modelo_em_edicao
        if rotulo is None or modelo is None or modelo.versao != 2:
            return
        if not str(rotulo.winfo_exists()):
            return

        bloco = modelo.blocos.get(nome)
        if bloco is None:
            rotulo.configure(text="")
            return
        rotulo.configure(text=self._status_do_bloco(nome, bloco))

    def _status_do_bloco(self, nome: str, bloco: dict[str, Any]) -> str:
        """
        Classifica o bloco em um dos quatro status de interface.

        Regras, em ordem de precedência:

            1. Sem conteúdo (texto em branco, ou imagem sem arquivo) → ○.
            2. Imagem apontando para arquivo inexistente → ! (o gerador só
               avisa em stderr e pula o bloco; aqui o aviso é visível antes).
            3. Igual ao que está gravado no JSON → ✓.
            4. Em qualquer outro caso → ●.

        Args:
            nome: Chave do bloco, usada para comparar com a referência salva.
            bloco: Dicionário do bloco.

        Returns:
            str: Um dos ícones `ICONE_*`.
        """
        tipo = bloco.get("tipo", "linha")

        if tipo == "imagem":
            caminho = str(bloco.get("caminho", "")).strip()
            if not caminho:
                return ICONE_VAZIO
            if not Path(os.path.expandvars(caminho)).expanduser().exists():
                return ICONE_PROBLEMA
        elif not str(bloco.get("texto", "")).strip():
            return ICONE_VAZIO

        if self._referencia_blocos.get(nome) == _serializar_bloco(bloco):
            return ICONE_SALVO
        return ICONE_ALTERADO

    def _atualizar_indicadores(self) -> None:
        """Recalcula o ícone de todos os blocos com rótulo na tela."""
        for nome in list(self._indicadores):
            self._atualizar_indicador(nome)

    def _atualizar_referencia_blocos(self) -> None:
        """
        Regrava a referência dos indicadores a partir do modelo em edição.

        Chamada quando o JSON em disco passa a ser a fonte da verdade: ao
        carregar o modelo e ao salvar. Depois dissa, blocos iguais a esta
        referência aparecem como ✓ salvo.
        """
        modelo = self._modelo_em_edicao
        if modelo is None or modelo.versao != 2:
            self._referencia_blocos = {}
            return
        self._referencia_blocos = {
            nome: _serializar_bloco(bloco) for nome, bloco in modelo.blocos.items()
        }

    def _montar_controles_v1(self, modelo: Modelo) -> None:
        """
        Constrói controles para o schema v1 (campos posicionais).

        Args:
            modelo: Modelo em edição (schema v1).
        """
        for nome, campo in modelo.campos.items():
            linha = ttk.LabelFrame(self._area_campos, text=nome, padding=8)
            linha.pack(fill="x", pady=(0, 8))
            linha.columnconfigure(1, weight=1)
            linha.columnconfigure(3, weight=1)
            linha.columnconfigure(4, weight=1)

            entrada_x = ttk.Spinbox(
                linha, from_=0, to=round(modelo.largura, 1), increment=PASSO_COORDENADA, width=9
            )
            entrada_x.set(f"{float(campo.get('x', 0)):.1f}")
            entrada_x.grid(row=0, column=1, sticky="ew", padx=(4, 10))
            ttk.Label(linha, text="X:").grid(row=0, column=0, sticky="w")

            entrada_y = ttk.Spinbox(
                linha, from_=0, to=round(modelo.altura, 1), increment=PASSO_COORDENADA, width=9
            )
            entrada_y.set(f"{float(campo.get('y', 0)):.1f}")
            entrada_y.grid(row=0, column=3, sticky="ew", padx=(4, 10))
            ttk.Label(linha, text="Y:").grid(row=0, column=2, sticky="w")

            entrada_tamanho = ttk.Spinbox(
                linha,
                from_=TAMANHO_FONTE_MINIMO,
                to=TAMANHO_FONTE_MAXIMO,
                increment=1.0,
                width=9,
            )
            entrada_tamanho.set(f"{float(campo.get('tamanho', 14)):.1f}")
            entrada_tamanho.grid(row=1, column=1, sticky="ew", padx=(4, 10), pady=(6, 0))
            ttk.Label(linha, text="Tamanho:").grid(row=1, column=0, sticky="w", pady=(6, 0))

            ttk.Label(linha, text="Cor:").grid(row=1, column=2, sticky="e", padx=(0, 4), pady=(6, 0))
            botao_cor = tk.Button(
                linha, width=3, relief="raised", borderwidth=2,
                command=lambda n=nome: self._escolher_cor(n),
            )
            botao_cor.grid(row=1, column=3, sticky="w", padx=(0, 6), pady=(6, 0))

            entrada_cor = ttk.Entry(linha, width=12)
            cor = str(campo.get("cor", "#212121"))
            entrada_cor.insert(0, cor)
            entrada_cor.grid(row=1, column=4, sticky="ew", pady=(6, 0))

            entrada_ancora = ttk.Combobox(linha, values=list(ANCORAS), state="readonly", width=8)
            entrada_ancora.set(str(campo.get("ancora", "center")))
            entrada_ancora.grid(row=2, column=1, sticky="w", padx=(4, 10), pady=(6, 0))
            ttk.Label(linha, text="Âncora:").grid(row=2, column=0, sticky="w", pady=(6, 0))

            estilos = []
            if campo.get("negrito"):
                estilos.append("negrito")
            if campo.get("italico"):
                estilos.append("itálico")
            resumo = f" ({', '.join(estilos)})" if estilos else ""
            ttk.Label(
                linha,
                text=f"Fonte: {campo.get('fonte', 'helv')}{resumo}",
                style="Secundario.TLabel",
            ).grid(row=2, column=2, columnspan=3, sticky="w", pady=(6, 0))

            self._controles_campos[nome] = {
                "x": entrada_x,
                "y": entrada_y,
                "tamanho": entrada_tamanho,
                "cor": entrada_cor,
                "ancora": entrada_ancora,
                "botao_cor": botao_cor,
            }
            self._pintar_botao_cor(botao_cor, cor)

    @staticmethod
    def _criar_campo_texto_bloco(
        quadro: ttk.LabelFrame,
        bloco: dict[str, Any],
        tipo: str,
    ) -> tk.Text:
        """
        Monta o campo de texto editável de um bloco v2.

        O `texto` do bloco é o que realmente sai impresso no certificado: é
        dele que o gerador troca os placeholders (`{nome}`, `{palestra}`, ...).
        Sem um campo para ele na interface, o texto ficava preso ao que veio de
        `criar_config_padrao()` e qualquer ajuste exigia editar o JSON à mão.

        O campo é um `tk.Text` (e não um `ttk.Entry`) porque o texto de um bloco
        pode ser longo e quebrado em várias linhas — inclusive com `\n`, como no
        rodapé de assinatura.

        Args:
            quadro: `LabelFrame` do bloco, onde o campo é encaixado.
            bloco: Dicionário do bloco; o valor inicial vem de `bloco["texto"]`.
            tipo: `"paragrafo"` ou `"linha"`, usado para escolher a altura.

        Returns:
            tk.Text: O widget criado, já preenchido e pronto para leitura.
        """
        altura = ALTURA_TEXTO_PARAGRAFO if tipo == "paragrafo" else ALTURA_TEXTO_LINHA

        ttk.Label(
            quadro,
            text="Texto (use {nome}, {palestra} etc.):",
            style="CampoRotulo.TLabel",
        ).grid(row=0, column=0, columnspan=4, sticky="w")

        # `width=1` impede que o tamanho natural do `Text` (uns 80 caracteres)
        # force a largura do LabelFrame; com ele, o campo ocupa exatamente a
        # coluna disponível, que é o que se quer de um texto longo.
        texto = tk.Text(
            quadro,
            height=altura,
            width=1,
            wrap="word",
            font=("Segoe UI", 9),
        )
        texto.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(2, 0))

        rolagem = ttk.Scrollbar(quadro, orient="vertical", command=texto.yview)
        rolagem.grid(row=1, column=4, sticky="ns", padx=(4, 0))
        texto.configure(yscrollcommand=rolagem.set)

        texto.insert("1.0", str(bloco.get("texto", "")))

        return texto

    @staticmethod
    def _mascara_padrao(bloco: dict[str, Any], tipo: str) -> list[float]:
        """
        Calcula o retângulo de máscara usado quando o operador ainda não
        digitou nada (ou apagou os campos).

        Args:
            bloco: Bloco em edição, já com `x`/`y`/`retangulo` atuais.
            tipo: `"linha"` ou `"paragrafo"`.

        Returns:
            list[float]: `[x0, y0, x1, y1]` em pontos. No "linha" é uma
            faixa horizontal em torno da âncora (x ± 150, y − 4 … y + 40);
            no "paragrafo" é o próprio `retangulo`, que é o que o operador
            acabou de ajustar.
        """
        if tipo == "paragrafo":
            return [float(v) for v in bloco.get("retangulo", [0.0, 0.0, 100.0, 50.0])[:4]]

        x = float(bloco.get("x", 0.0))
        y = float(bloco.get("y", 0.0))
        return [
            x - MASCARA_LARGURA_PADRAO,
            y - MASCARA_TOPO_PADRAO,
            x + MASCARA_LARGURA_PADRAO,
            y + MASCARA_BASE_PADRAO,
        ]

    def _montar_mascara_bloco(
        self,
        quadro: ttk.LabelFrame,
        modelo: Modelo,
        bloco: dict[str, Any],
        tipo: str,
        linha_base: int,
    ) -> dict[str, Any]:
        """
        Monta o controle opcional de máscara de um bloco v2 (linha/paragrafo).

        A máscara é um retângulo pintado de branco ANTES da escrita, que apaga
        o texto impresso do template naquela região. Ela é opcional nos dois
        tipos, então o controle é uma Checkbutton que só revela os Spinboxes
        X0/Y0/X1/Y1 quando marcada — e desmarcada ela simplesmente remove
        `bloco["mascara"]` (o comportamento é o de sempre).

        Args:
            quadro: `LabelFrame` do bloco, onde os controles são encaixados.
            modelo: Modelo em edição (limites dos Spinboxes).
            bloco: Bloco com os valores atuais (`mascara`, `x`/`y`/`retangulo`).
            tipo: `"linha"` ou `"paragrafo"` (muda só o texto do rótulo).
            linha_base: Primeira linha livre do `quadro`.

        Returns:
            dict[str, Any]: Controles a mesclar em `self._controles_campos`.
        """
        ativa = bool(bloco.get("mascara"))
        rotulo = (
            "Apagar texto original nesta região (máscara)"
            if tipo == "linha"
            else "Aplicar máscara em região diferente do retângulo"
        )
        variavel = tk.BooleanVar(value=ativa)

        # O quadro nasce montado e é escondido com grid_remove() quando a
        # máscara está desligada: grid_remove guarda a geometria, então
        # grid() seguinte devolve tudo ao lugar exato.
        quadro_mascara = ttk.Frame(quadro)

        def alternar_visibilidade() -> None:
            if variavel.get():
                quadro_mascara.grid()
            else:
                quadro_mascara.grid_remove()

        botao = ttk.Checkbutton(
            quadro,
            text=rotulo,
            variable=variavel,
            command=alternar_visibilidade,
        )
        botao.grid(row=linha_base, column=0, columnspan=5, sticky="w", pady=(8, 0))
        _criar_tooltip(
            botao,
            "Pinta de branco a região indicada ANTES de escrever o texto do "
            "bloco, apagando o que o template trazia impresso ali.\n"
            "Desmarcado, o bloco não altera nada do fundo (comportamento "
            "padrão).",
        )

        quadro_mascara.grid(row=linha_base + 1, column=0, columnspan=5, sticky="w", pady=(4, 0))
        valores = [
            float(v) for v in (bloco.get("mascara") or self._mascara_padrao(bloco, tipo))
        ]

        pares = (
            ("X0 (esq):",  "mascara_x0", valores[0], round(modelo.largura, 1)),
            ("Y0 (topo):", "mascara_y0", valores[1], round(modelo.altura, 1)),
            ("X1 (dir):",  "mascara_x1", valores[2], round(modelo.largura, 1)),
            ("Y1 (base):", "mascara_y1", valores[3], round(modelo.altura, 1)),
        )
        controles: dict[str, Any] = {
            "mascara_on": botao,
            "mascara_var": variavel,
            "mascara_quadro": quadro_mascara,
        }
        for indice, (texto, chave, valor, limite) in enumerate(pares):
            coluna = 0 if indice % 2 == 0 else 2
            linha = indice // 2

            ttk.Label(quadro_mascara, text=texto).grid(
                row=linha, column=coluna, sticky="w", padx=(0, 4)
            )
            spin = ttk.Spinbox(
                quadro_mascara, from_=0, to=limite,
                increment=PASSO_COORDENADA, width=9,
            )
            spin.set(f"{valor:.1f}")
            spin.grid(row=linha, column=coluna + 1, sticky="w", padx=(0, 10))
            controles[chave] = spin

        if not ativa:
            quadro_mascara.grid_remove()

        return controles

    @staticmethod
    def _ler_mascara(
        nome: str,
        controles: dict[str, Any],
        padrao: list[float],
    ) -> list[float] | None:
        """
        Lê a máscara nos controles de um bloco, para `aplicar_alteracoes()`.

        Campos vazios caem no `padrao` (a faixa derivada da âncora ou o
        próprio retângulo) em vez de gerar erro: deixar um dos quatro em
        branco é mais fácil do que parece quando a máscara acaba de ser
        marcada, e uma mensagem só porque um Spinbox ficou vazio atrapalharia
        mais do que ajudaria.

        Args:
            nome: Chave do bloco, para a mensagem de erro de valor inválido.
            controles: Dicionário de controles do bloco.
            padrao: `[x0, y0, x1, y1]` a usar quando algum campo estiver vazio.

        Returns:
            list[float] | None: Os 4 valores quando a máscara está marcada,
            ou None quando está desmarcada (a chave sai do bloco).

        Raises:
            ValueError: Se algum campo tiver texto não numérico.
        """
        if not controles["mascara_var"].get():
            return None

        chaves = ("mascara_x0", "mascara_y0", "mascara_x1", "mascara_y1")
        rotulos = ("X0", "Y0", "X1", "Y1")
        brutos = [str(controles[chave].get()).strip() for chave in chaves]

        if any(not bruto for bruto in brutos):
            valores = [float(valor) for valor in padrao]
        else:
            valores = [
                _ler_numero(controles[chave], f"{nome} — Máscara {rotulo}")
                for chave, rotulo in zip(chaves, rotulos)
            ]

        # A tela passa a mostrar o que de fato foi gravado: um campo vazio
        # que virou padrão não pode continuar vazio, senão o operador edita
        # um valor que não é o que o JSON vai conter.
        for chave, valor in zip(chaves, valores):
            controles[chave].set(f"{valor:.1f}")

        return valores

    def _aplicar_mascara(
        self,
        nome: str,
        controles: dict[str, Any],
        bloco: dict[str, Any],
        tipo: str,
    ) -> None:
        """
        Grava (ou remove) `bloco["mascara"]` a partir dos controles.

        Desmarcada, a chave é REMOVIDA do bloco — e não gravada como `None`
        ou lista vazia: JSONs antigos simplesmente não têm o campo, e manter
        uma chave inválida faria o gerador ignorar a máscara em silêncio,
        devolvendo o texto duplicado sem aviso.

        Args:
            nome: Chave do bloco (mensagens de erro).
            controles: Dicionário de controles do bloco.
            bloco: Bloco em edição, alterado no lugar.
            tipo: `"linha"` ou `"paragrafo"`, para o valor padrão.
        """
        mascara = self._ler_mascara(nome, controles, self._mascara_padrao(bloco, tipo))
        if mascara is None:
            bloco.pop("mascara", None)
        else:
            bloco["mascara"] = mascara

    def _montar_controles_imagem(
        self,
        quadro: ttk.LabelFrame,
        modelo: Modelo,
        nome: str,
        bloco: dict[str, Any],
    ) -> None:
        """
        Monta os controles de um bloco v2 do tipo "imagem".

        Não há campo de texto nem seletor de cor: uma imagem não tem conteúdo
        digitável nem tipografia. O que existe é a geometria (X, Y, Largura,
        Âncora), a transparência e o arquivo, que só muda pelo botão
        "Escolher imagem..." — porque arrastar um caminho digitado a mão é a
        forma mais fácil de apontar para o lugar errado.

        Args:
            quadro: `LabelFrame` do bloco, onde os controles são encaixados.
            modelo: Modelo em edição (usado para os limites dos Spinboxes).
            nome: Chave do bloco em `modelo.blocos`.
            bloco: Dicionário do bloco, com os valores atuais.
        """
        caminho = str(bloco.get("caminho", ""))

        ttk.Label(quadro, text="Imagem:", style="CampoRotulo.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        rotulo_caminho = ttk.Label(
            quadro,
            text=caminho or "(nenhuma imagem escolhida)",
            style="Secundario.TLabel",
        )
        rotulo_caminho.grid(row=0, column=1, columnspan=3, sticky="w", padx=(6, 0))

        ttk.Button(
            quadro,
            text="Escolher imagem...",
            command=lambda n=nome: self._escolher_imagem_bloco(n),
        ).grid(row=0, column=4, sticky="e")

        # Linha 1: X e Y (Y é o TOPO da imagem, como no bloco de texto).
        ttk.Label(quadro, text="X:").grid(row=1, column=0, sticky="w", pady=(8, 0))
        sp_x = ttk.Spinbox(
            quadro, from_=0, to=round(modelo.largura, 1),
            increment=PASSO_COORDENADA, width=9,
        )
        sp_x.set(f"{float(bloco.get('x', 0)):.1f}")
        sp_x.grid(row=1, column=1, sticky="ew", padx=(4, 10), pady=(8, 0))

        ttk.Label(quadro, text="Y (topo):").grid(row=1, column=2, sticky="w", pady=(8, 0))
        sp_y = ttk.Spinbox(
            quadro, from_=0, to=round(modelo.altura, 1),
            increment=PASSO_COORDENADA, width=9,
        )
        sp_y.set(f"{float(bloco.get('y', 0)):.1f}")
        sp_y.grid(row=1, column=3, sticky="ew", padx=(4, 0), pady=(8, 0))

        # Linha 2: Largura e Âncora (a altura sai da proporção do arquivo).
        ttk.Label(quadro, text="Largura:").grid(row=2, column=0, sticky="w", pady=(6, 0))
        sp_largura = ttk.Spinbox(
            quadro, from_=1.0, to=round(modelo.largura, 1),
            increment=PASSO_COORDENADA, width=9,
        )
        sp_largura.set(f"{float(bloco.get('largura', LARGURA_ASSINATURA_PADRAO)):.1f}")
        sp_largura.grid(row=2, column=1, sticky="ew", padx=(4, 10), pady=(6, 0))

        ttk.Label(quadro, text="Âncora:").grid(row=2, column=2, sticky="w", pady=(6, 0))
        combo_ancora = ttk.Combobox(quadro, values=list(ANCORAS), state="readonly", width=8)
        combo_ancora.set(str(bloco.get("ancora", "center")))
        combo_ancora.grid(row=2, column=3, sticky="w", padx=(4, 0), pady=(6, 0))

        # Linha 3: Opacidade (1.0 = opaca, como a assinatura impressa).
        ttk.Label(quadro, text="Opacidade:").grid(row=3, column=0, sticky="w", pady=(6, 0))
        sp_opacidade = ttk.Spinbox(quadro, from_=0.1, to=1.0, increment=0.1, width=9)
        sp_opacidade.set(f"{float(bloco.get('opacidade', 1.0)):.1f}")
        sp_opacidade.grid(row=3, column=1, sticky="ew", padx=(4, 10), pady=(6, 0))

        ttk.Label(
            quadro,
            text="A altura acompanha a proporção do arquivo.",
            style="Secundario.TLabel",
        ).grid(row=3, column=2, columnspan=2, sticky="w", pady=(6, 0))

        self._controles_campos[nome] = {
            "x": sp_x,
            "y": sp_y,
            "largura": sp_largura,
            "ancora": combo_ancora,
            "opacidade": sp_opacidade,
            "rotulo_caminho": rotulo_caminho,
        }

    def _escolher_imagem_bloco(self, nome: str) -> None:
        """
        Escolhe o arquivo de um bloco "imagem" e atualiza a prévia.

        O caminho é gravado em `bloco["caminho"]` como está (absoluto ou
        relativo — o gerador resolve os dois) e registrado entre os recentes,
        para o próximo diálogo já abrir na mesma pasta.

        Quando o bloco é o da assinatura, o Bloco C é atualizado junto: os
        dois apontam para a mesma imagem, e a geração usa o valor do Bloco C.
        Um arquivo escolhido fora da pasta de assinaturas não é copiado — a
        cópia é responsabilidade do campo do Bloco C, que existe justamente
        para o caso do certificado do lote inteiro.

        Args:
            nome: Chave do bloco em `modelo.blocos`.
        """
        modelo = self._modelo_em_edicao
        if modelo is None or modelo.versao != 2:
            return

        bloco = modelo.blocos.get(nome)
        if bloco is None or bloco.get("tipo") != "imagem":
            return

        origem = filedialog.askopenfilename(
            title=f"Escolher imagem do bloco '{nome}'",
            initialdir=_pasta_do_ultimo_arquivo(TIPO_RECENTE_ASSINATURA),
            filetypes=TIPOS_ASSINATURA,
        )
        if not origem:
            return

        caminho = Path(origem)
        armazenamento.registrar_caminho_recente(TIPO_RECENTE_ASSINATURA, caminho)
        arquivo_mudou = str(bloco.get("caminho", "")) != str(caminho)
        bloco["caminho"] = str(caminho)

        controles = self._controles_campos.get(nome)
        if controles is not None:
            controles["rotulo_caminho"].configure(text=str(caminho))

        if nome == NOME_BLOCO_ASSINATURA:
            self._var_assinatura.set(str(caminho))
            self._salvar_config_evento()
            self._atualizar_estado_da_interface()
            if arquivo_mudou and self._posicionar_assinatura_acima_da_data(modelo, bloco):
                self._log("Assinatura ajustada na zona do rodapé (entre data e linha impressa).")

        self._atualizar_indicador(nome)
        self._redesenhar_preview()
        self._log(f"Imagem do bloco '{nome}': {caminho.name}.", nivel="sucesso")

    def _montar_controles_v2(self, modelo: Modelo) -> None:
        """
        Constrói controles para o schema v2 (blocos paragrafo | linha | imagem).

        Todo bloco com texto ganha um campo de texto editável (o `texto`, com
        os placeholders) acima dos controles numéricos, porque é o texto que o
        gerador efetivamente escreve no certificado.

        Blocos do tipo "paragrafo" recebem controles de retângulo (x0, y0,
        x1, y1), alinhamento e espaçamento. Blocos do tipo "linha" recebem
        os mesmos controles do schema v1. Blocos do tipo "imagem" não têm
        texto nem fonte: eles recebem X, Y, Largura, Âncora, Opacidade e o
        botão "Escolher imagem...".

        Os dois tipos de texto ganham ainda a opção opcional de MÁSCARA
        (ver `_montar_mascara_bloco`), que apaga o texto impresso do template
        antes de escrever o novo.

        Args:
            modelo: Modelo em edição (schema v2).
        """
        tem_paragrafo = any(
            b.get("tipo") == "paragrafo" for b in modelo.blocos.values()
        )

        # Botão "Detectar parágrafo" — aparece logo acima da lista de blocos.
        # É criado do zero a cada remontagem da área (ver
        # `_montar_controles_campos`, que descarta a referência antiga).
        if tem_paragrafo:
            self._botao_detectar_paragrafo = ttk.Button(
                self._area_campos,
                text="Detectar parágrafo automaticamente",
                command=self._detectar_paragrafo_automaticamente,
            )
            self._botao_detectar_paragrafo.pack(fill="x", pady=(0, 8))

        for nome, bloco in modelo.blocos.items():
            tipo = bloco.get("tipo", "linha")
            titulo = f"{nome}  [{tipo}]"
            quadro = ttk.LabelFrame(self._area_campos, text=titulo, padding=8)
            quadro.pack(fill="x", pady=(0, 8))
            quadro.columnconfigure(1, weight=1)
            quadro.columnconfigure(3, weight=1)
            self._quadros_blocos[nome] = quadro

            # Ícone de status na linha do rótulo, na última coluna: o bloco de
            # imagem já usa a coluna 4 com "Escolher imagem...", e os blocos de
            # texto usam a coluna 4 com a entrada de cor nas linhas abaixo.
            self._criar_indicador_bloco(quadro, nome, tipo)

            if tipo == "imagem":
                self._montar_controles_imagem(quadro, modelo, nome, bloco)
                continue

            cor = str(bloco.get("cor", "#212121"))

            # Campo de texto na linha 1 (rótulo na linha 0). Todas as linhas
            # numéricas abaixo começam na linha 2 por causa dele.
            campo_texto = self._criar_campo_texto_bloco(quadro, bloco, tipo)

            if tipo == "paragrafo":
                rect = bloco.get("retangulo", [0.0, 0.0, 200.0, 100.0])

                # Linha 2: X0, Y0
                ttk.Label(quadro, text="X0 (esq):").grid(row=2, column=0, sticky="w", pady=(8,0))
                sp_x0 = ttk.Spinbox(quadro, from_=0, to=round(modelo.largura, 1),
                                    increment=PASSO_COORDENADA, width=9)
                sp_x0.set(f"{float(rect[0]):.1f}")
                sp_x0.grid(row=2, column=1, sticky="ew", padx=(4, 10), pady=(8,0))

                ttk.Label(quadro, text="Y0 (topo):").grid(row=2, column=2, sticky="w", pady=(8,0))
                sp_y0 = ttk.Spinbox(quadro, from_=0, to=round(modelo.altura, 1),
                                    increment=PASSO_COORDENADA, width=9)
                sp_y0.set(f"{float(rect[1]):.1f}")
                sp_y0.grid(row=2, column=3, sticky="ew", padx=(4, 0), pady=(8,0))

                # Linha 3: X1, Y1
                ttk.Label(quadro, text="X1 (dir):").grid(row=3, column=0, sticky="w", pady=(6,0))
                sp_x1 = ttk.Spinbox(quadro, from_=0, to=round(modelo.largura, 1),
                                    increment=PASSO_COORDENADA, width=9)
                sp_x1.set(f"{float(rect[2]):.1f}")
                sp_x1.grid(row=3, column=1, sticky="ew", padx=(4, 10), pady=(6,0))

                ttk.Label(quadro, text="Y1 (base):").grid(row=3, column=2, sticky="w", pady=(6,0))
                sp_y1 = ttk.Spinbox(quadro, from_=0, to=round(modelo.altura, 1),
                                    increment=PASSO_COORDENADA, width=9)
                sp_y1.set(f"{float(rect[3]):.1f}")
                sp_y1.grid(row=3, column=3, sticky="ew", padx=(4, 0), pady=(6,0))

                # Linha 4: Tamanho, Cor
                ttk.Label(quadro, text="Tamanho:").grid(row=4, column=0, sticky="w", pady=(6,0))
                sp_tam = ttk.Spinbox(quadro, from_=TAMANHO_FONTE_MINIMO,
                                     to=TAMANHO_FONTE_MAXIMO, increment=1.0, width=9)
                sp_tam.set(f"{float(bloco.get('tamanho', 14)):.1f}")
                sp_tam.grid(row=4, column=1, sticky="ew", padx=(4, 10), pady=(6,0))

                ttk.Label(quadro, text="Cor:").grid(row=4, column=2, sticky="e",
                                                    padx=(0, 4), pady=(6,0))
                botao_cor = tk.Button(quadro, width=3, relief="raised", borderwidth=2,
                                      command=lambda n=nome: self._escolher_cor(n))
                botao_cor.grid(row=4, column=3, sticky="w", padx=(0, 6), pady=(6,0))

                entrada_cor = ttk.Entry(quadro, width=10)
                entrada_cor.insert(0, cor)
                entrada_cor.grid(row=4, column=4, sticky="ew", pady=(6,0))

                # Linha 5: Alinhamento, Espaçamento
                ttk.Label(quadro, text="Alinhamento:").grid(row=5, column=0, sticky="w", pady=(6,0))
                combo_alinha = ttk.Combobox(quadro, values=list(ALINHAMENTOS_V2),
                                            state="readonly", width=10)
                combo_alinha.set(bloco.get("alinhamento", "justify"))
                combo_alinha.grid(row=5, column=1, sticky="w", padx=(4,10), pady=(6,0))

                ttk.Label(quadro, text="Espaç. linhas:").grid(row=5, column=2, sticky="w", pady=(6,0))
                sp_esp = ttk.Spinbox(quadro, from_=0.8, to=3.0, increment=0.1, width=9)
                sp_esp.set(f"{float(bloco.get('espacamento_linhas', 1.2)):.1f}")
                sp_esp.grid(row=5, column=3, sticky="ew", padx=(4,0), pady=(6,0))

                self._controles_campos[nome] = {
                    "texto": campo_texto,
                    "x0": sp_x0, "y0": sp_y0, "x1": sp_x1, "y1": sp_y1,
                    "tamanho": sp_tam,
                    "cor": entrada_cor,
                    "alinhamento": combo_alinha,
                    "espacamento_linhas": sp_esp,
                    "botao_cor": botao_cor,
                }
                # Máscara opcional: mesma região do retângulo por padrão,
                # com a chave fora do bloco enquanto a caixa estiver desmarcada.
                self._controles_campos[nome].update(
                    self._montar_mascara_bloco(
                        quadro, modelo, bloco, "paragrafo", linha_base=6
                    )
                )
                self._pintar_botao_cor(botao_cor, cor)

            else:  # tipo == "linha"
                ttk.Label(quadro, text="X:").grid(row=2, column=0, sticky="w", pady=(8,0))
                sp_x = ttk.Spinbox(quadro, from_=0, to=round(modelo.largura, 1),
                                   increment=PASSO_COORDENADA, width=9)
                sp_x.set(f"{float(bloco.get('x', 0)):.1f}")
                sp_x.grid(row=2, column=1, sticky="ew", padx=(4, 10), pady=(8,0))

                ttk.Label(quadro, text="Y:").grid(row=2, column=2, sticky="w", pady=(8,0))
                sp_y = ttk.Spinbox(quadro, from_=0, to=round(modelo.altura, 1),
                                   increment=PASSO_COORDENADA, width=9)
                sp_y.set(f"{float(bloco.get('y', 0)):.1f}")
                sp_y.grid(row=2, column=3, sticky="ew", padx=(4, 0), pady=(8,0))

                ttk.Label(quadro, text="Tamanho:").grid(row=3, column=0, sticky="w", pady=(6,0))
                sp_tam = ttk.Spinbox(quadro, from_=TAMANHO_FONTE_MINIMO,
                                     to=TAMANHO_FONTE_MAXIMO, increment=1.0, width=9)
                sp_tam.set(f"{float(bloco.get('tamanho', 14)):.1f}")
                sp_tam.grid(row=3, column=1, sticky="ew", padx=(4,10), pady=(6,0))

                ttk.Label(quadro, text="Cor:").grid(row=3, column=2, sticky="e",
                                                    padx=(0, 4), pady=(6,0))
                botao_cor = tk.Button(quadro, width=3, relief="raised", borderwidth=2,
                                      command=lambda n=nome: self._escolher_cor(n))
                botao_cor.grid(row=3, column=3, sticky="w", padx=(0,6), pady=(6,0))

                entrada_cor = ttk.Entry(quadro, width=10)
                entrada_cor.insert(0, cor)
                entrada_cor.grid(row=3, column=4, sticky="ew", pady=(6,0))

                entrada_ancora = ttk.Combobox(quadro, values=list(ANCORAS),
                                              state="readonly", width=8)
                entrada_ancora.set(str(bloco.get("ancora", "center")))
                entrada_ancora.grid(row=4, column=1, sticky="w", padx=(4,10), pady=(6,0))
                ttk.Label(quadro, text="Âncora:").grid(row=4, column=0, sticky="w", pady=(6,0))

                ttk.Label(
                    quadro,
                    text=f"Fonte: {bloco.get('fonte', 'tiro')}",
                    style="Secundario.TLabel",
                ).grid(row=4, column=2, columnspan=3, sticky="w", pady=(6,0))

                self._controles_campos[nome] = {
                    "texto": campo_texto,
                    "x": sp_x, "y": sp_y,
                    "tamanho": sp_tam,
                    "cor": entrada_cor,
                    "ancora": entrada_ancora,
                    "botao_cor": botao_cor,
                }
                # Máscara opcional: por padrão, uma faixa horizontal em
                # torno da âncora, cobrindo o placeholder impresso.
                self._controles_campos[nome].update(
                    self._montar_mascara_bloco(
                        quadro, modelo, bloco, "linha", linha_base=5
                    )
                )
                self._pintar_botao_cor(botao_cor, cor)

    def _detectar_paragrafo_automaticamente(self) -> None:
        """
        Solicita dois trechos de texto ao operador (início e fim do parágrafo)
        e chama `templates.detectar_retangulo_paragrafo()` para preencher os
        4 Spinboxes do retângulo do primeiro bloco "paragrafo" encontrado.

        Apenas o PRIMEIRO bloco do tipo "paragrafo" é atualizado. Se o modelo
        não tiver um bloco desse tipo, exibe um aviso.
        """
        modelo = self._modelo_em_edicao
        if modelo is None or modelo.versao != 2:
            return

        # Encontra o primeiro bloco paragrafo e seus controles.
        nome_alvo = next(
            (n for n, b in modelo.blocos.items() if b.get("tipo") == "paragrafo"),
            None,
        )
        if nome_alvo is None:
            messagebox.showwarning("Detectar parágrafo", "Nenhum bloco do tipo 'paragrafo' encontrado.")
            return

        # Pede os trechos de texto ao usuário.
        inicio = self._pedir_texto(
            "Detectar parágrafo",
            "Início do parágrafo no PDF do template\n(ex.: 'Certificamos que'):",
            "Certificamos que",
        )
        if inicio is None:
            return

        fim = self._pedir_texto(
            "Detectar parágrafo",
            "Final do parágrafo no PDF do template\n(ex.: 'horas.'):",
            "horas.",
        )
        if fim is None:
            return

        try:
            with TRAVA_PDF:
                rect = templates.detectar_retangulo_paragrafo(
                    modelo, trecho_inicio=inicio, trecho_fim=fim
                )
        except Exception as err:  # noqa: BLE001
            messagebox.showerror("Erro na detecção", str(err))
            return

        controles = self._controles_campos.get(nome_alvo)
        if controles is None:
            return

        controles["x0"].set(f"{rect[0]:.1f}")
        controles["y0"].set(f"{rect[1]:.1f}")
        controles["x1"].set(f"{rect[2]:.1f}")
        controles["y1"].set(f"{rect[3]:.1f}")
        # Atualiza também o modelo em memória.
        modelo.blocos[nome_alvo]["retangulo"] = list(rect)
        self._log(
            f"Retângulo do bloco '{nome_alvo}' detectado: "
            f"[{rect[0]:.1f}, {rect[1]:.1f}, {rect[2]:.1f}, {rect[3]:.1f}]"
        )

    def _pedir_texto(self, titulo: str, rotulo: str, default: str = "") -> str | None:
        """
        Abre um diálogo simplificado de entrada de texto.

        É um método (e não uma função solta) só para poder passar `parent=self`:
        sem ele o diálogo não fica preso à janela principal e pode acabar atrás
        dela, parecendo que a aplicação travou.

        Args:
            titulo: Título da janela.
            rotulo: Rótulo exibido acima do campo.
            default: Valor padrão.

        Returns:
            str | None: Texto digitado, ou None se o usuário cancelou.
        """
        return simpledialog.askstring(
            titulo, rotulo, initialvalue=default, parent=self
        )

    def _escolher_cor(self, nome: str) -> None:
        """
        Abre o seletor de cores de um campo/bloco.

        Funciona tanto para schema v1 (campos) quanto v2 (blocos),
        pois em ambos o dict de controles tem a chave "cor".

        Args:
            nome: Nome do campo ou bloco.
        """
        controles = self._controles_campos.get(nome)
        if controles is None:
            return

        atual = controles["cor"].get().strip() or "#212121"
        _rgb, escolhida = colorchooser.askcolor(color=atual, title=f"Cor do campo '{nome}'")
        if not escolhida:
            return

        controles["cor"].delete(0, "end")
        controles["cor"].insert(0, escolhida)
        self._pintar_botao_cor(controles["botao_cor"], escolhida)

    def _pintar_botao_cor(self, botao: tk.Button, cor: str) -> None:
        """
        Atualiza a amostra colorida do botão de cor.

        Args:
            botao: Botão a pintar.
            cor: Cor em "#RRGGBB".
        """
        try:
            botao.configure(background=cor, activebackground=cor)
        except tk.TclError:
            # Nome de cor inválido vindo de um JSON editado à mão.
            botao.configure(background="#cccccc")

    def _ao_redimensionar_preview(self, evento: Any) -> None:
        """
        Redesenha a prévia quando o Canvas muda de tamanho.

        Só redesenha acima de uma tolerância: cada redesenho gera um PDF, e
        arrastar a borda da janela dispararia dezenas de gerações inúteis.

        Args:
            evento: Evento `<Configure>` do Canvas.
        """
        tamanho = (evento.width, evento.height)
        if abs(tamanho[0] - self._tamanho_preview[0]) < TOLERANCIA_REDESENHO:
            return
        if abs(tamanho[1] - self._tamanho_preview[1]) < TOLERANCIA_REDESENHO:
            return

        self._tamanho_preview = tamanho
        if self._modelo_em_edicao is not None:
            self._redesenhar_preview()

    def _redesenhar_preview(self) -> None:
        """Regera no Canvas a prévia do modelo em edição, com texto de exemplo."""
        modelo = self._modelo_em_edicao
        if modelo is None:
            self._canvas_preview.delete("all")
            return

        # Tudo que vem de um widget é lido aqui, na thread da interface.
        # Para v2 usa dados_evento de exemplo; para v1 mantém o comportamento antigo.
        dados_evento_exemplo = {
            "palestra":          self._var_nome_palestra.get().strip() or NOMES_DE_EXEMPLO["palestra"],
            "data_evento":       self._var_data_evento.get().strip()   or NOMES_DE_EXEMPLO["data"],
            "carga_horaria":     self._var_carga_horaria.get().strip() or NOMES_DE_EXEMPLO["carga_horaria"],
            "projeto":           self._var_projeto.get().strip()       or "Projeto de Exemplo",
            "cidade":            self._var_cidade.get().strip()        or "Salvador - BA",
            "coordenador":       self._var_coordenador.get().strip()   or "Prof. Exemplo",
            "cargo_coordenador": self._var_cargo_coordenador.get().strip() or "Coordenador(a)",
            "data_emissao":      self._var_data_emissao.get().strip()  or "hoje",
        }
        config = gerador.ConfiguracaoGeracao(
            titulo_evento=TITULO_PADRAO,
            data_evento=self._var_data_evento.get().strip() or NOMES_DE_EXEMPLO["data"],
            carga_horaria_padrao=self._var_carga_horaria.get().strip()
            or NOMES_DE_EXEMPLO["carga_horaria"],
            dados_evento=dados_evento_exemplo,
        )
        exemplo = Participante(
            nome=NOMES_DE_EXEMPLO["nome"],
            email=NOMES_DE_EXEMPLO["email"],
            dados_brutos={
                # O nome vem do Bloco C: em planilha de palestra única o seletor
                # do Bloco B nem existe, e o marcador "__UNICA__" não serve aqui.
                "Palestra": self._var_nome_palestra.get().strip()
                or NOMES_DE_EXEMPLO["palestra"]
            },
        )
        largura_max = max(240, self._canvas_preview.winfo_width())
        pasta_preview = _criar_pasta_preview()
        config = replace(config, pasta_saida=str(pasta_preview), sobrescrever=True)
        modelo_para_previa = deepcopy(modelo)

        def trabalho() -> None:
            """Gera um certificado de exemplo e o rasteriza."""
            try:
                caminho = Path(gerador.gerar_certificado(exemplo, modelo_para_previa, config))
                imagem = templates.gerar_preview(
                    replace(modelo_para_previa, caminho=caminho), largura_max=largura_max
                )
            except Exception as erro:  # noqa: BLE001
                self.fila_eventos.put(
                    ("erro", _mensagem_de_erro(erro, "Não foi possível montar a prévia."))
                )
                return
            finally:
                _descartar_pasta_preview(pasta_preview)

            self.fila_eventos.put(("preview_canonica", imagem, modelo_para_previa.nome))

        self._iniciar_thread(trabalho, "preview-template")

    def _desenhar_no_canvas(self, imagem: Any) -> None:
        """
        Desenha uma imagem PIL no centro do Canvas.

        Args:
            imagem: Imagem devolvida por `templates.gerar_preview`.
        """
        try:
            imagem_tk = _carregar_imagetk().PhotoImage(imagem)
        except Exception as erro:  # noqa: BLE001
            self._rotulo_preview.configure(text=_mensagem_de_erro(erro, "Falha ao exibir."))
            return

        # A referência fica na instância; sem ela a imagem é coletada e o
        # Canvas passa a exibir um retângulo vazio.
        self._foto_preview = imagem_tk
        self._canvas_preview.delete("all")
        self._canvas_preview.create_image(
            self._canvas_preview.winfo_width() / 2,
            self._canvas_preview.winfo_height() / 2,
            image=self._foto_preview,
            anchor="center",
        )

    def _mostrar_preview(
        self,
        imagem: Any,
        nome: str,
        caminho: Path,
        pasta: Path,
        indice: int,
    ) -> None:
        """
        Abre uma janela com a pré-visualização do certificado gerado.

        A janela mostra o PDF que a geração realmente produziria — não o
        template cru — e mantém o arquivo em disco até ser fechada, para que
        "Abrir no leitor padrão" tenha o que abrir.

        Args:
            imagem: Imagem PIL com o certificado já preenchido.
            nome: Nome do participante pré-visualizado.
            caminho: PDF gerado, para abrir no leitor do sistema.
            pasta: Pasta temporária do PDF, removida ao fechar a janela.
            indice: Posição na cascata, vinda do contador da aplicação.
        """
        largura, altura = TAMANHO_CANVAS_PREVIEW

        # A pasta entra no registro antes de qualquer widget: se a criação da
        # janela falhar no meio, `destroy` ainda encontra o PDF para apagar.
        self._pastas_de_preview.add(pasta)

        janela = tk.Toplevel(self)
        janela.title(f"Pré-visualização — {nome}")
        janela.transient(self)
        # `geometry` aceita "+X+Y" para posicionar; o deslocamento cumulativo
        # é o que forma a cascata das cinco prévias.
        deslocamento = CASCATA_PREVIEW * indice
        janela.geometry(
            f"{largura}x{altura + 90}+{120 + deslocamento}+{90 + deslocamento}"
        )

        moldura = ttk.Frame(janela, padding=10)
        moldura.pack(fill="both", expand=True)

        canvas = tk.Canvas(
            moldura,
            width=largura,
            height=altura,
            background="#f0f0f0",
            highlightthickness=1,
            highlightbackground="#c0c0c0",
        )
        canvas.pack()

        # A referência fica na instância enquanto a janela estiver viva: sem
        # ela a imagem é coletada e o Canvas exibe um retângulo vazio.
        foto = _carregar_imagetk().PhotoImage(imagem)
        self._fotos_toplevel.append(foto)
        canvas.create_image(largura / 2, altura / 2, image=foto, anchor="center")

        ttk.Label(
            moldura, text=f"Pré-visualização — {nome}", anchor="center"
        ).pack(fill="x", pady=(8, 0))

        botoes = ttk.Frame(moldura)
        botoes.pack(fill="x", pady=(8, 0))

        ttk.Button(
            botoes,
            text="Abrir no leitor padrão",
            command=lambda: _abrir_arquivo_com_protecao(caminho),
        ).pack(side="left")

        def fechar() -> None:
            """Apaga o PDF temporário e solta a referência da imagem."""
            _fechar_preview(
                janela, pasta, foto, self._fotos_toplevel, self._pastas_de_preview
            )

        ttk.Button(botoes, text="Fechar", command=fechar).pack(side="right")

        # O "X" do gerenciador de janelas tem de apagar o PDF também, senão os
        # temporários sobrevivem a quem fecha a janela pelo canto.
        janela.protocol("WM_DELETE_WINDOW", fechar)

    def _mostrar_preview_com_erro(
        self,
        nome: str,
        contexto: str,
        detalhe: str,
        indice: int,
    ) -> None:
        """
        Abre uma janela mostrando por que a prévia não pôde ser gerada.

        O erro fica dentro da janela, e não em um `messagebox` modal: quem está
        calibrando o modelo precisa ler o texto e o rastreamento com calma,
        sem ser obrigado a fechar nada para voltar à tela principal.

        Args:
            nome: Nome do participante cuja prévia falhou.
            contexto: Frase curta sobre a operação que falhou.
            detalhe: Mensagem da exceção com o rastreamento resumido.
            indice: Posição na cascata, para não empilhar sobre outra janela.
        """
        janela = tk.Toplevel(self)
        janela.title(f"Pré-visualização — {nome}")
        janela.transient(self)
        deslocamento = CASCATA_PREVIEW * indice
        janela.geometry(f"700x460+{120 + deslocamento}+{90 + deslocamento}")

        moldura = ttk.Frame(janela, padding=10)
        moldura.pack(fill="both", expand=True)

        ttk.Label(
            moldura,
            text=f"Não foi possível gerar a prévia de {nome}.",
            wraplength=660,
            justify="left",
        ).pack(anchor="w")

        ttk.Label(
            moldura, text=contexto, wraplength=660, justify="left"
        ).pack(anchor="w", pady=(8, 0))

        # A barra é empacotada antes da caixa para que a caixa ocupe a coluna
        # que sobra: o inverso deixaria a barra colada na borda direita da
        # janela em vez de encostar no texto.
        barra = ttk.Scrollbar(moldura, orient="vertical")
        barra.pack(side="right", fill="y", pady=(8, 0))

        caixa = tk.Text(
            moldura, wrap="word", height=16, width=80, yscrollcommand=barra.set
        )
        caixa.pack(side="left", fill="both", expand=True, pady=(8, 8))
        caixa.insert("1.0", detalhe)
        caixa.configure(state="disabled")

        ttk.Button(moldura, text="Fechar", command=janela.destroy).pack(anchor="e", pady=(8, 0))

    # ------------------------------------------------------------------
    # Laço de eventos
    # ------------------------------------------------------------------
    def _iniciar_loop_eventos(self) -> None:
        """Agenda a próxima verificação da fila de eventos."""
        self.after(INTERVALO_LOOP_EVENTOS, self._processar_eventos)

    def _processar_eventos(self) -> None:
        """
        Drena a fila de eventos e atualiza a interface.

        É o único ponto em que o trabalho de fundo escreve na tela, e roda
        sempre na thread do `mainloop`. Ao final, reagenda a si mesmo.
        """
        try:
            while True:
                self._tratar_evento(self.fila_eventos.get_nowait())
                if self._destruida:
                    # Um evento pode ter fechado a janela (saída pedida durante
                    # o carregamento da planilha); o resto da fila é irrelevante.
                    return
        except queue.Empty:
            pass
        except Exception as erro:  # noqa: BLE001 - um evento ruim não para o laço
            self._log(f"Erro ao tratar evento: {erro}", nivel="erro")

        # Continua mesmo com `_fechar_ao_terminar`: é o evento de fim do
        # trabalho ("concluido", "cancelado", "erro", "csv_pronto") que fecha
        # a janela, e ele só chega se a fila continuar sendo lida.
        if not self._destruida:
            self._iniciar_loop_eventos()

    def _tratar_evento(self, evento: tuple) -> None:
        """
        Executa a ação correspondente a um evento da fila.

        Args:
            evento: Tupla `(tipo, ...)` vinda da thread de trabalho.
        """
        tipo = evento[0]

        if tipo == "csv_pronto":
            self._ao_carregar_planilha(evento[1], evento[2])

        elif tipo == "modelo_pronto":
            nome, modelo, miniatura = evento[1], evento[2], evento[3]
            # Duas leituras de modelo podem se cruzar; o evento velho é
            # descartado se o seletor já aponta para outro.
            if self._var_modelo.get() != nome:
                return
            self.dados_state["modelo"] = modelo
            self._atualizar_miniatura(miniatura)
            self._atualizar_estado_da_interface()
            self._var_status.set("Pronto")

        elif tipo == "modelo_edicao_pronto":
            self._modelo_em_edicao = evento[1]
            # A referência vem antes de montar os controles: os indicadores
            # nascem já comparando o bloco com o JSON de onde ele veio.
            self._atualizar_referencia_blocos()
            # Reparo antes dos controles nascerem: um modelo salvo com a
            # assinatura cortando a linha de data é corrigido na memória (o
            # JSON só muda pelo "Salvar no JSON"), e o Spinbox de Y já abre
            # com o valor corrigido.
            self._reparar_assinatura_que_cobre_data(self._modelo_em_edicao)
            self._tamanho_preview = (0, 0)  # força o redesenho no tamanho real
            self._montar_controles_campos(evento[1])
            self._redesenhar_preview()
            versao = evento[1].versao
            if versao == 2:
                n_blocos = len(evento[1].blocos)
                origem = "metadados padrão" if evento[1].metadados_padrao else "JSON do modelo"
                self._log(
                    f"Modelo '{evento[1].nome}' (v2): {n_blocos} bloco(s) ({origem})."
                )
            else:
                origem = "metadados padrão" if evento[1].metadados_padrao else "JSON do modelo"
                self._log(
                    f"Modelo '{evento[1].nome}': {len(evento[1].campos)} campo(s) ({origem})."
                )

        elif tipo == "preview_canonica":
            self._desenhar_no_canvas(evento[1])
            self._rotulo_preview.configure(
                text=f"{evento[2]} — prévia com dados de exemplo"
            )

        elif tipo == "preview_pronta":
            # A cascata avança por este contador, não pela posição do evento:
            # uma falha no meio do lote ocuparia a posição do participante
            # seguinte e as duas janelas cairiam no mesmo lugar.
            self._mostrar_preview(
                evento[1], evento[2], evento[3], evento[4], self._janelas_preview
            )
            self._janelas_preview += 1
            self._var_status.set("Pronto")

        elif tipo == "preview_falha":
            # A cascata continua de onde parou, e não no fim da lista: fechar
            # uma prévia libera a posição da janela seguinte.
            self._mostrar_preview_com_erro(
                evento[1], evento[2], evento[3], self._janelas_preview
            )
            self._janelas_preview += 1
            self._var_status.set("Pronto")

        elif tipo == "progresso":
            self._ao_registrar_progresso(evento[1], evento[2], evento[3])

        elif tipo == "concluido":
            self._ao_concluir_geracao(evento[1])

        elif tipo == "cancelado":
            self._ao_cancelar_geracao(evento[1], evento[2] if len(evento) > 2 else None)

        elif tipo == "otimizado":
            self._ao_otimizar_modelo(evento[1], evento[2])

        elif tipo == "log":
            # A fila aceita ("log", mensagem) e ("log", mensagem, nivel): os
            # produtores antigos continuam válidos sem nível explícito.
            self._log(evento[1], evento[2] if len(evento) > 2 else "info")

        elif tipo == "aviso":
            messagebox.showwarning("Aviso", evento[1])

        elif tipo == "erro":
            self._ao_ocorrer_erro(evento[1])

    def _atualizar_miniatura(self, miniatura: Any) -> None:
        """
        Mostra a miniatura do modelo ao lado do seletor.

        Args:
            miniatura: Imagem PIL, ou None se não foi possível gerar.
        """
        if miniatura is None:
            self._rotulo_miniatura.configure(image="", text="sem prévia")
            return

        try:
            self._foto_miniatura = _carregar_imagetk().PhotoImage(miniatura)
        except Exception as erro:  # noqa: BLE001
            self._rotulo_miniatura.configure(text=_mensagem_de_erro(erro, "Falha ao exibir."))
            return

        self._rotulo_miniatura.configure(image=self._foto_miniatura, text="")

    def _ao_registrar_progresso(self, atual: int, total: int, nome: str) -> None:
        """
        Atualiza a barra de progresso e o rótulo de status.

        Args:
            atual: Quantidade já processada.
            total: Total de participantes.
            nome: Nome do participante recém-processado.
        """
        self._var_progresso.set((atual / total * 100.0) if total else 100.0)
        self._var_status.set(f"Gerando {atual}/{total} — {nome}")

    def _ao_concluir_geracao(self, resultado: gerador.ResultadoGeracao) -> None:
        """
        Trata o fim do lote: reabilita a interface e mostra o resumo.

        Args:
            resultado: Resumo devolvido pelo gerador.
        """
        self._gerando = False
        self._var_status.set("Pronto")
        self._atualizar_estado_da_interface()

        resumo = f"{len(resultado.sucesso)} certificado(s) gerado(s) com sucesso."
        if resultado.pasta:
            self._ultima_pasta_execucao = Path(resultado.pasta)
            resumo += f"\nPasta desta execução: {resultado.pasta}"
        if resultado.erros:
            resumo += f"\n\n{len(resultado.erros)} falha(s):\n"
            resumo += "\n".join(f"• {nome}: {msg}" for nome, msg in resultado.erros[:10])
            if len(resultado.erros) > 10:
                resumo += f"\n... e mais {len(resultado.erros) - 10}."

        self._log(
            resumo.replace("\n", " "),
            nivel="aviso" if resultado.erros else "sucesso",
        )
        self._preparar_envio(resultado)
        self._encerrar_se_pendente()
        if self._destruida:
            # Saída pedida durante o lote: o que vem abaixo mexe em widgets.
            return

        # Atalho do último PDF: o rótulo só aparece depois do lote e abre o
        # arquivo num clique, que é a conferência imediata pós-geração. O
        # apito (bell) marca o fim do lote para quem estava em outra aba —
        # só quando não houve falha, porque falha já vira caixa de aviso.
        if resultado.sucesso:
            caminho_ultimo = Path(resultado.sucesso[-1].caminho)
            self._ultimo_arquivo = caminho_ultimo
            self._var_ultimo_arquivo.set(
                f"Último certificado: {_truncar(caminho_ultimo.name, 60)} "
                "— clique para abrir"
            )
            self._rotulo_ultimo_arquivo.grid()
            if not resultado.erros:
                self.bell()

        if resultado.erros:
            messagebox.showwarning("Geração concluída com falhas", resumo)
        else:
            self._var_status.set(
                f"Pronto — {len(resultado.sucesso)} certificado(s) na pasta de saída"
            )

    def _preparar_envio(self, resultado: gerador.ResultadoGeracao) -> None:
        """
        Entrega o lote recém-gerado à aba de envio e grava `lista_envio.csv`
        na pasta da execução (para retomar o envio em outro dia).
        """
        if not resultado.sucesso or not resultado.pasta:
            return
        config = self._config_ultima_geracao
        palestra = ((config.dados_evento or {}).get("palestra", "") if config else "").strip()
        itens = envio.itens_de_resultado(resultado.sucesso, palestra_evento=palestra)
        try:
            envio.salvar_lista(resultado.pasta, itens)
        except OSError as erro:
            self._log(f"Não foi possível gravar a lista de envio: {erro}", nivel="aviso")
        if self._aba_envio.ocupada:
            # A aba recusa trocar de execução no meio de um envio.
            self._log(
                "A aba 'Enviar por e-mail' está ocupada com outro envio. Quando ele "
                "terminar, use 'Abrir outra execução...' e escolha a pasta deste lote.",
                nivel="aviso",
            )
            return
        self._aba_envio.definir_execucao(Path(resultado.pasta), itens)
        self._log("Para mandar os certificados por e-mail, use a aba 'Enviar por e-mail'.")

    def _ao_cancelar_geracao(
        self, quantidade: int, parcial: gerador.ResultadoGeracao | None = None
    ) -> None:
        """
        Trata o cancelamento pedido pelo usuário.

        Args:
            quantidade: Certificados que saíram antes da interrupção.
            parcial: O que foi gerado até ali; vira o lote da aba de envio
                (com `lista_envio.csv`), como um lote completo.
        """
        self._gerando = False
        self._atualizar_estado_da_interface()
        self._var_status.set("Cancelado")
        self._log(
            f"Geração cancelada; {quantidade} certificado(s) foram gerados.",
            nivel="aviso",
        )
        if parcial is not None and parcial.pasta:
            self._ultima_pasta_execucao = Path(parcial.pasta)
            self._preparar_envio(parcial)
        self._encerrar_se_pendente()

    def _ao_ocorrer_erro(self, mensagem: str) -> None:
        """
        Mostra um erro vindo da thread de trabalho e destrava a interface.

        Args:
            mensagem: Texto já formatado para o usuário.
        """
        self._gerando = False
        self._carregando_planilha = False
        self._var_carregando.set("")
        self._botao_selecionar_csv.configure(state="normal")
        self._var_status.set("Pronto")
        self._atualizar_estado_da_interface()
        self._log(mensagem.splitlines()[0], nivel="erro")
        # O erro aparece antes de a janela fechar (se a saída foi pedida).
        messagebox.showerror("Erro", mensagem)
        self._encerrar_se_pendente()

    def _encerrar_se_pendente(self) -> None:
        """Fecha a janela se o usuário pediu para sair durante a geração."""
        if self._fechar_ao_terminar:
            self.destroy()

    def _log(self, mensagem: str, nivel: str = "info") -> None:
        """
        Acrescenta uma linha com horário e ícone à área de registro.

        O nível define o ícone (NIVEIS_LOG) e a cor (tag `log-<nivel>`
        configurada em `_criar_bloco_registro`). Níveis desconhecidos caem em
        "info", porque um registro com cor errada é melhor do que um registro
        perdido.

        Args:
            mensagem: Texto a registrar.
            nivel: `"info"`, `"sucesso"`, `"aviso"` ou `"erro"`.
        """
        chave = nivel if nivel in NIVEIS_LOG else "info"
        icone = NIVEIS_LOG[chave]

        self._registro.configure(state="normal")
        self._registro.insert(
            "end",
            f"{time.strftime('%H:%M:%S')}  {icone}  {mensagem}\n",
            f"log-{chave}",
        )
        self._registro.see("end")
        self._registro.configure(state="disabled")

    # ------------------------------------------------------------------
    # Encerramento
    # ------------------------------------------------------------------
    def destroy(self) -> None:
        """Derruba a janela e avisa o laço de eventos para não voltar a usá-la."""
        # As prévias abertas não interceptam o encerramento da janela principal,
        # então os PDFs delas ficariam na pasta de pré-visualização.
        for pasta in list(self._pastas_de_preview):
            _descartar_pasta_preview(pasta)
        self._pastas_de_preview.clear()

        self._destruida = True
        super().destroy()

    def _ao_fechar(self) -> None:
        """Confirma o encerramento, salva os dados do evento e destrói a janela."""
        if self._aba_envio.ocupada:
            if not messagebox.askyesno(
                "Envio em andamento",
                "Há e-mails sendo enviados. Sair mesmo assim?\n\n"
                "O programa fecha depois do e-mail em andamento. O que já saiu "
                "está no send_log.csv; ao enviar de novo esta execução, quem já "
                "recebeu é pulado.",
            ):
                return
            # A janela só fecha quando a thread de envio anotar o último
            # e-mail no log: `encerrar` chama `_ao_fechar` de novo no fim.
            if self._aba_envio.encerrar(self._ao_fechar):
                self._var_status.set("Fechando depois do e-mail em andamento...")
                return
        if not (self._gerando or self._carregando_planilha):
            self._salvar_config_evento()
            self.destroy()
            return

        if self._gerando:
            pergunta = (
                "Geração em andamento. Sair mesmo assim?\n\n"
                "O certificado que estiver sendo escrito termina antes de a "
                "janela fechar."
            )
        else:
            pergunta = (
                "Carregamento da planilha em andamento. Sair mesmo assim?\n\n"
                "A leitura é abandonada e a janela fecha assim que ela terminar."
            )

        if not messagebox.askyesno("Trabalho em andamento", pergunta):
            return

        # A thread termina o que já começou e a janela fecha sozinha depois:
        # destruí-la agora deixaria um PDF pela metade no disco.
        self._cancelar = True
        self._fechar_ao_terminar = True
        self._var_status.set("Cancelando...")
        self._botao_gerar.configure(state="disabled")

        # Salva os dados do evento antes de sair (mesmo durante cancelamento).
        self._salvar_config_evento()


# ---------------------------------------------------------------------------
# Verificação e ponto de entrada
# ---------------------------------------------------------------------------
def _validar_ambiente() -> list[str]:
    """
    Confere, antes de abrir a janela, que o projeto está íntegro.

    Evita que o usuário veja um rastreamento de pilha feio por um problema de
    instalação, e mostra na tela o que precisa ser resolvido.

    Returns:
        list[str]: Lista de problemas encontrados; vazia quando está tudo certo.
    """
    problemas: list[str] = []

    verificacoes = (
        ("dados.carregar_csv", callable(dados.carregar_csv)),
        ("dados.tratar_dados", callable(dados.tratar_dados)),
        ("dados.validar_participantes", callable(dados.validar_participantes)),
        ("dados.listar_palestras", callable(dados.listar_palestras)),
        ("dados.localizar_coluna", callable(dados.localizar_coluna)),
        ("templates.listar_modelos", callable(templates.listar_modelos)),
        ("templates.carregar_modelo", callable(templates.carregar_modelo)),
        ("templates.salvar_config_modelo", callable(templates.salvar_config_modelo)),
        ("templates.criar_config_padrao", callable(templates.criar_config_padrao)),
        ("templates.gerar_preview", callable(templates.gerar_preview)),
        ("gerador.gerar_certificado", callable(gerador.gerar_certificado)),
        ("gerador.gerar_certificados", callable(gerador.gerar_certificados)),
        ("gerador.unir_em_pdf", callable(gerador.unir_em_pdf)),
        ("gerador.obter_pasta_saida", callable(gerador.obter_pasta_saida)),
    )

    for nome, disponivel in verificacoes:
        if not disponivel:
            problemas.append(f"'{nome}' não está disponível.")

    if not hasattr(tk, "TkVersion"):
        problemas.append(
            "O tkinter não está disponível. No Linux, instale com: sudo apt install python3-tk"
        )

    try:
        _carregar_imagetk()
    except ImportError as erro:
        problemas.append(str(erro))

    return problemas


def main() -> int:
    """
    Inicia a aplicação.

    Returns:
        int: Código de saída (0 = sucesso, 1 = falha na inicialização).
    """
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    problemas = _validar_ambiente()
    if problemas:
        print("[ERRO] O aplicativo não pode ser iniciado:")
        for problema in problemas:
            print(f"  - {problema}")
        return 1

    try:
        app = Aplicacao()
    except tk.TclError as erro:
        print(f"[ERRO] Não foi possível abrir a janela gráfica: {erro}")
        print("       Verifique se há um ambiente de desktop disponível.")
        return 1

    app.protocol("WM_DELETE_WINDOW", app._ao_fechar)
    app.mainloop()
    return 0


def iniciar_app() -> None:
    """
    Ponto de entrada usado por `main.py`.

    Não devolve nada: se a inicialização falhar, o processo termina com o
    código de erro, em vez de seguir para um `mainloop` que nunca abriria.

    Raises:
        SystemExit: Com código 1 quando o ambiente não permite abrir a janela.
    """
    codigo = main()
    if codigo:
        raise SystemExit(codigo)


if __name__ == "__main__":
    sys.exit(main())
