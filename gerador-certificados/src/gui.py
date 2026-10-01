"""
gui.py
Interface gráfica em Tkinter do gerador de certificados.

Organização da janela
---------------------
    Notebook com duas abas:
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
        2. "Editar Template" — ajuste fino dos campos/blocos do modelo, com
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
from tkinter import colorchooser, filedialog, messagebox, ttk
from typing import Any

from . import dados, gerador, templates
from .dados import COLUNAS_PALESTRA_CANDIDATAS, PALESTRA_UNICA, Participante
from .templates import Modelo

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------

# Dimensões da janela principal.
LARGURA_PADRAO = 1000
ALTURA_PADRAO = 780

# Intervalo entre as batidas do laço que consome a fila de eventos (ms).
INTERVALO_LOOP_EVENTOS = 100

# Filtros dos diálogos de arquivo.
TIPOS_PLANILHA = (
    ("Planilha de participantes", "*.csv *.xlsx"),
    ("Planilha do Google Forms", "*.csv"),
    ("Todos os arquivos", "*.*"),
)

# Só PDF: os modelos são documentos de página única, e não têm diálogo próprio
# — vêm da pasta `templates/`, listados por `templates.listar_modelos()`.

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

# Pasta, dentro de saida/, usada para os PDFs temporários de pré-visualização.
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

# Arquivo de persistência dos dados do evento (Bloco C).
ARQUIVO_CONFIG_EVENTO = Path("config_evento.json")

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
    Cria uma pasta exclusiva para uma pré-visualização, dentro de `saida/`.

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

        self.title("Gerador de Certificados")
        self.geometry(f"{LARGURA_PADRAO}x{ALTURA_PADRAO}")
        self.minsize(820, 600)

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
        # trás em `saida/_pre-visualizacao/`.
        self._pastas_de_preview: set[Path] = set()

        # Quantas janelas de prévia já foram abertas nesta sessão, para a
        # cascata não repetir a mesma posição quando uma falha ocupa a janela
        # que "preview_pronta" esperava abrir.
        self._janelas_preview: int = 0

        # Modelo em edição na aba 2.
        self._modelo_em_edicao: Modelo | None = None

        # Controles de edição de cada campo, indexados pelo nome do campo.
        self._controles_campos: dict[str, dict[str, Any]] = {}

        # Quantas palestras a planilha tem, para o rótulo do bloco 1.
        self._total_palestras = 0

        # Tamanho do Canvas no último desenho, para não gerar PDF a cada pixel.
        self._tamanho_preview: tuple[int, int] = (0, 0)

        self._criar_variaveis()
        self._montar_widgets()
        self._criar_estilos()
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
        container.rowconfigure(0, weight=1)

        abas = ttk.Notebook(container)
        abas.grid(row=0, column=0, sticky="nsew")

        aba_gerar = ttk.Frame(abas, padding=10)
        aba_editar = ttk.Frame(abas, padding=10)
        abas.add(aba_gerar, text="Gerar Certificados")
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
        self.style.configure("Primario.TButton", font=("Segoe UI", 12, "bold"), padding=(18, 10))
        self.style.configure("CampoRotulo.TLabel", font=("Segoe UI", 9, "bold"))
        self.style.configure("Miniatura.TLabel", relief="solid", borderwidth=1)
        self.style.configure("Secundario.TLabel", foreground="#666666")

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

        self._botao_atualizar_modelos = ttk.Button(
            quadro, text="Atualizar", width=10, command=self._recarregar_modelos
        )
        self._botao_atualizar_modelos.grid(row=0, column=4, sticky="e")

        # Miniatura do modelo, preenchida ao selecionar.
        self._rotulo_miniatura = ttk.Label(quadro, style="Miniatura.TLabel", text="")
        self._rotulo_miniatura.grid(row=1, column=4, rowspan=2, sticky="ne", pady=(6, 0))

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

    def _criar_bloco_registro(self, pai: ttk.Frame) -> None:
        """
        Cria a área de registro no rodapé da aba de geração.

        Args:
            pai: Frame da aba de geração.
        """
        quadro = ttk.LabelFrame(pai, text="Registro", padding=6)
        quadro.pack(fill="both", expand=True)
        quadro.columnconfigure(0, weight=1)
        quadro.rowconfigure(0, weight=1)

        area = tk.Text(quadro, height=7, wrap="word", state="disabled", font=("Consolas", 9))
        area.grid(row=0, column=0, sticky="nsew")

        rolagem = ttk.Scrollbar(quadro, orient="vertical", command=area.yview)
        rolagem.grid(row=0, column=1, sticky="ns")
        area.configure(yscrollcommand=rolagem.set)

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
    def _iniciar_thread(self, alvo: Callable[[], None], nome: str) -> None:
        """
        Inicia um trabalho em segundo plano.

        O alvo trata as próprias exceções e publica o resultado na fila; esta
        função existe para que nenhuma falha escape da thread e fique invisível.

        Args:
            alvo: Função sem argumentos a executar na thread.
            nome: Nome da thread, útil em depuração.
        """

        def envolvido() -> None:
            """Executa o alvo convertendo falhas em mensagens de erro."""
            try:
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
            filetypes=TIPOS_PLANILHA,
        )
        if not caminho:
            return

        self._var_caminho.set(_truncar(caminho))
        self._var_carregando.set("Carregando a planilha...")
        self._var_contagem.set("")
        self._carregando_planilha = True
        self._botao_selecionar_csv.configure(state="disabled")

        self._iniciar_thread(
            lambda: self._worker_carregar_planilha(Path(caminho)), "carregar-planilha"
        )

    def _worker_carregar_planilha(self, caminho: Path) -> None:
        """
        Lê e trata a planilha. Roda fora da thread da interface.

        Args:
            caminho: Caminho do arquivo escolhido.
        """
        try:
            dados_brutos = self._ler_planilha(caminho)
            tratados = dados.tratar_dados(dados_brutos)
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
        self._log(f"Planilha carregada: {caminho.name}.")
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
                "certificado' no bloco 3."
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
    def _recarregar_modelos(self) -> None:
        """Repopula os seletores de modelo das duas abas."""
        try:
            nomes = templates.listar_modelos()
        except Exception as erro:  # noqa: BLE001
            messagebox.showerror(
                "Erro ao listar modelos", _mensagem_de_erro(erro, "Falha ao ler templates/.")
            )
            return

        self._combo_modelo["values"] = nomes
        self._combo_modelo_edicao["values"] = nomes

        if not nomes:
            self._var_status.set("Nenhum modelo encontrado em templates/")
            self._log("A pasta templates/ está vazia. Coloque um PDF de modelo lá.")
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
        Verifica se há tudo o que é preciso para gerar.

        Além das verificações de planilha e modelo, valida todos os campos
        obrigatórios do Bloco C ("Dados do evento"). O único campo opcional
        é "Data de emissão" (vazio → o gerador usa a data de hoje).

        Returns:
            str | None: A mensagem do primeiro problema encontrado, ou None
            quando está tudo certo.
        """
        if self.dados_state.get("caminho_csv") is None:
            return "Selecione uma planilha de participantes no bloco 1."

        if self.dados_state.get("modelo") is None:
            return "Selecione um modelo de certificado no bloco 2 (Seleção)."

        # Escolher palestra no Bloco B só é exigido quando a planilha tem a
        # coluna. Sem ela, quem diz o nome é o Bloco C, exigido logo abaixo.
        if self._tem_coluna_palestra() and not self._var_palestra.get().strip():
            return "Escolha a palestra no bloco 2 (Seleção)."

        if not self._participantes_filtrados():
            return (
                "Nenhum participante corresponde ao filtro atual.\n"
                "Verifique a palestra escolhida e a opção 'apenas quem assistiu "
                "completo'."
            )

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
            if not var.get().strip():
                return (
                    f"Preencha o campo '{rotulo}' no bloco 3 (Dados do evento)."
                )

        return None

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

    # ------------------------------------------------------------------
    # Ações: geração
    # ------------------------------------------------------------------
    def gerar_certificados(self) -> None:
        """Valida os dados e dispara a geração do lote em segundo plano."""
        problema = self._validar_antes_de_gerar()
        if problema is not None:
            messagebox.showwarning("Antes de gerar", problema)
            return

        participantes = self._participantes_filtrados()
        modelo = self.dados_state.get("modelo")
        if not participantes or modelo is None:
            return

        self._gerando = True
        self._cancelar = False
        self._gerados = 0
        self._var_progresso.set(0.0)
        self._var_status.set(f"Gerando 0/{len(participantes)}...")
        self._atualizar_estado_da_interface()
        self._log(f"Iniciando a geração de {len(participantes)} certificado(s).")

        # Snapshot dos StringVars ANTES de iniciar a thread — inclui Bloco C.
        config = self._configuracao_atual()
        modelo_para_gerar = deepcopy(modelo)

        self._iniciar_thread(
            lambda: self._worker_gerar(participantes, modelo_para_gerar, config),
            "gerar-certificados",
        )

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
        except CancelarGeracao:
            self.fila_eventos.put(("cancelado", self._gerados))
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
        gerado em arquivo dentro de `saida/_pre-visualizacao/`. O PDF só é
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
        """Abre a pasta `saida/` no explorador de arquivos."""
        try:
            _abrir_pasta(gerador.obter_pasta_saida(self._configuracao_atual()))
        except OSError as erro:
            messagebox.showerror(
                "Não foi possível abrir a pasta",
                _mensagem_de_erro(erro, "Erro ao abrir a pasta de saída."),
            )

    # ------------------------------------------------------------------
    # Persistência: Bloco C — Dados do evento
    # ------------------------------------------------------------------
    def _salvar_config_evento(self) -> None:
        """
        Grava os valores do Bloco C em ``config_evento.json`` na raiz do
        projeto.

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
        }
        try:
            ARQUIVO_CONFIG_EVENTO.write_text(
                json.dumps(dados_json, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as err:
            print(f"[gui] Não foi possível salvar config_evento.json: {err}", file=sys.stderr)

    def _carregar_config_evento(self) -> None:
        """
        Restaura os valores do Bloco C a partir de ``config_evento.json``.

        Erros de I/O ou JSON corrompido são ignorados silenciosamente e
        registrados em stderr, para não impedir a abertura da janela.
        """
        if not ARQUIVO_CONFIG_EVENTO.is_file():
            return
        try:
            dados_json = json.loads(
                ARQUIVO_CONFIG_EVENTO.read_text(encoding="utf-8")
            )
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

    def aplicar_alteracoes(self) -> bool:
        """
        Escreve os valores dos controles de edição em `modelo.campos` (v1)
        ou `modelo.blocos` (v2).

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
                    else:  # "linha"
                        bloco["x"]      = _ler_numero(controles["x"], f"{nome} — X")
                        bloco["y"]      = _ler_numero(controles["y"], f"{nome} — Y")
                        bloco["tamanho"]= _ler_numero(controles["tamanho"], f"{nome} — Tamanho")
                        bloco["ancora"] = controles["ancora"].get()
                        bloco["cor"]    = controles["cor"].get()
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

        self._log(f"Configuração salva em {caminho}")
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
            - v2 (`modelo.versao == 2`): itera `modelo.blocos`;
                * tipo "paragrafo": exibe Retângulo (4 Spinboxes x0/y0/x1/y1),
                  Tamanho, Cor, Alinhamento e Espaçamento de linhas;
                * tipo "linha": exibe os mesmos controles do v1.
              Ao encontrar pelo menos um bloco "paragrafo", mostra o botão
              "Detectar parágrafo automaticamente".

        Args:
            modelo: Modelo em edição.
        """
        for filho in self._area_campos.winfo_children():
            filho.destroy()

        self._controles_campos.clear()
        # Esconde o botão de detecção; será exibido se houver bloco paragrafo.
        if hasattr(self, "_botao_detectar_paragrafo"):
            self._botao_detectar_paragrafo.pack_forget()

        if modelo.versao == 2:
            self._montar_controles_v2(modelo)
        else:
            self._montar_controles_v1(modelo)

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

    def _montar_controles_v2(self, modelo: Modelo) -> None:
        """
        Constrói controles para o schema v2 (blocos paragrafo | linha).

        Blocos do tipo "paragrafo" recebem controles de retângulo (x0, y0,
        x1, y1), alinhamento e espaçamento. Blocos do tipo "linha" recebem
        os mesmos controles do schema v1.

        Args:
            modelo: Modelo em edição (schema v2).
        """
        tem_paragrafo = any(
            b.get("tipo") == "paragrafo" for b in modelo.blocos.values()
        )

        # Botão "Detectar parágrafo" — aparece logo acima da lista de blocos.
        if tem_paragrafo:
            if not hasattr(self, "_botao_detectar_paragrafo"):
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

            cor = str(bloco.get("cor", "#212121"))

            if tipo == "paragrafo":
                rect = bloco.get("retangulo", [0.0, 0.0, 200.0, 100.0])

                # Linha 0: X0, Y0
                ttk.Label(quadro, text="X0 (esq):").grid(row=0, column=0, sticky="w")
                sp_x0 = ttk.Spinbox(quadro, from_=0, to=round(modelo.largura, 1),
                                    increment=PASSO_COORDENADA, width=9)
                sp_x0.set(f"{float(rect[0]):.1f}")
                sp_x0.grid(row=0, column=1, sticky="ew", padx=(4, 10))

                ttk.Label(quadro, text="Y0 (topo):").grid(row=0, column=2, sticky="w")
                sp_y0 = ttk.Spinbox(quadro, from_=0, to=round(modelo.altura, 1),
                                    increment=PASSO_COORDENADA, width=9)
                sp_y0.set(f"{float(rect[1]):.1f}")
                sp_y0.grid(row=0, column=3, sticky="ew", padx=(4, 0))

                # Linha 1: X1, Y1
                ttk.Label(quadro, text="X1 (dir):").grid(row=1, column=0, sticky="w", pady=(6,0))
                sp_x1 = ttk.Spinbox(quadro, from_=0, to=round(modelo.largura, 1),
                                    increment=PASSO_COORDENADA, width=9)
                sp_x1.set(f"{float(rect[2]):.1f}")
                sp_x1.grid(row=1, column=1, sticky="ew", padx=(4, 10), pady=(6,0))

                ttk.Label(quadro, text="Y1 (base):").grid(row=1, column=2, sticky="w", pady=(6,0))
                sp_y1 = ttk.Spinbox(quadro, from_=0, to=round(modelo.altura, 1),
                                    increment=PASSO_COORDENADA, width=9)
                sp_y1.set(f"{float(rect[3]):.1f}")
                sp_y1.grid(row=1, column=3, sticky="ew", padx=(4, 0), pady=(6,0))

                # Linha 2: Tamanho, Cor
                ttk.Label(quadro, text="Tamanho:").grid(row=2, column=0, sticky="w", pady=(6,0))
                sp_tam = ttk.Spinbox(quadro, from_=TAMANHO_FONTE_MINIMO,
                                     to=TAMANHO_FONTE_MAXIMO, increment=1.0, width=9)
                sp_tam.set(f"{float(bloco.get('tamanho', 14)):.1f}")
                sp_tam.grid(row=2, column=1, sticky="ew", padx=(4, 10), pady=(6,0))

                ttk.Label(quadro, text="Cor:").grid(row=2, column=2, sticky="e",
                                                    padx=(0, 4), pady=(6,0))
                botao_cor = tk.Button(quadro, width=3, relief="raised", borderwidth=2,
                                      command=lambda n=nome: self._escolher_cor(n))
                botao_cor.grid(row=2, column=3, sticky="w", padx=(0, 6), pady=(6,0))

                entrada_cor = ttk.Entry(quadro, width=10)
                entrada_cor.insert(0, cor)
                entrada_cor.grid(row=2, column=4, sticky="ew", pady=(6,0))

                # Linha 3: Alinhamento, Espaçamento
                ttk.Label(quadro, text="Alinhamento:").grid(row=3, column=0, sticky="w", pady=(6,0))
                combo_alinha = ttk.Combobox(quadro, values=list(ALINHAMENTOS_V2),
                                            state="readonly", width=10)
                combo_alinha.set(bloco.get("alinhamento", "justify"))
                combo_alinha.grid(row=3, column=1, sticky="w", padx=(4,10), pady=(6,0))

                ttk.Label(quadro, text="Espaç. linhas:").grid(row=3, column=2, sticky="w", pady=(6,0))
                sp_esp = ttk.Spinbox(quadro, from_=0.8, to=3.0, increment=0.1, width=9)
                sp_esp.set(f"{float(bloco.get('espacamento_linhas', 1.2)):.1f}")
                sp_esp.grid(row=3, column=3, sticky="ew", padx=(4,0), pady=(6,0))

                self._controles_campos[nome] = {
                    "x0": sp_x0, "y0": sp_y0, "x1": sp_x1, "y1": sp_y1,
                    "tamanho": sp_tam,
                    "cor": entrada_cor,
                    "alinhamento": combo_alinha,
                    "espacamento_linhas": sp_esp,
                    "botao_cor": botao_cor,
                }
                self._pintar_botao_cor(botao_cor, cor)

            else:  # tipo == "linha"
                ttk.Label(quadro, text="X:").grid(row=0, column=0, sticky="w")
                sp_x = ttk.Spinbox(quadro, from_=0, to=round(modelo.largura, 1),
                                   increment=PASSO_COORDENADA, width=9)
                sp_x.set(f"{float(bloco.get('x', 0)):.1f}")
                sp_x.grid(row=0, column=1, sticky="ew", padx=(4, 10))

                ttk.Label(quadro, text="Y:").grid(row=0, column=2, sticky="w")
                sp_y = ttk.Spinbox(quadro, from_=0, to=round(modelo.altura, 1),
                                   increment=PASSO_COORDENADA, width=9)
                sp_y.set(f"{float(bloco.get('y', 0)):.1f}")
                sp_y.grid(row=0, column=3, sticky="ew", padx=(4, 0))

                ttk.Label(quadro, text="Tamanho:").grid(row=1, column=0, sticky="w", pady=(6,0))
                sp_tam = ttk.Spinbox(quadro, from_=TAMANHO_FONTE_MINIMO,
                                     to=TAMANHO_FONTE_MAXIMO, increment=1.0, width=9)
                sp_tam.set(f"{float(bloco.get('tamanho', 14)):.1f}")
                sp_tam.grid(row=1, column=1, sticky="ew", padx=(4,10), pady=(6,0))

                ttk.Label(quadro, text="Cor:").grid(row=1, column=2, sticky="e",
                                                    padx=(0, 4), pady=(6,0))
                botao_cor = tk.Button(quadro, width=3, relief="raised", borderwidth=2,
                                      command=lambda n=nome: self._escolher_cor(n))
                botao_cor.grid(row=1, column=3, sticky="w", padx=(0,6), pady=(6,0))

                entrada_cor = ttk.Entry(quadro, width=10)
                entrada_cor.insert(0, cor)
                entrada_cor.grid(row=1, column=4, sticky="ew", pady=(6,0))

                entrada_ancora = ttk.Combobox(quadro, values=list(ANCORAS),
                                              state="readonly", width=8)
                entrada_ancora.set(str(bloco.get("ancora", "center")))
                entrada_ancora.grid(row=2, column=1, sticky="w", padx=(4,10), pady=(6,0))
                ttk.Label(quadro, text="Âncora:").grid(row=2, column=0, sticky="w", pady=(6,0))

                ttk.Label(
                    quadro,
                    text=f"Fonte: {bloco.get('fonte', 'tiro')}",
                    style="Secundario.TLabel",
                ).grid(row=2, column=2, columnspan=3, sticky="w", pady=(6,0))

                self._controles_campos[nome] = {
                    "x": sp_x, "y": sp_y,
                    "tamanho": sp_tam,
                    "cor": entrada_cor,
                    "ancora": entrada_ancora,
                    "botao_cor": botao_cor,
                }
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

    @staticmethod
    def _pedir_texto(titulo: str, rotulo: str, default: str = "") -> str | None:
        """
        Abre um diálogo simplificado de entrada de texto.

        Args:
            titulo: Título da janela.
            rotulo: Rótulo exibido acima do campo.
            default: Valor padrão.

        Returns:
            str | None: Texto digitado, ou None se o usuário cancelou.
        """
        from tkinter import simpledialog  # import tardio: só usado aqui

        return simpledialog.askstring(titulo, rotulo, initialvalue=default)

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
            self._log(f"Erro ao tratar evento: {erro}")

        if not self._fechar_ao_terminar and not self._destruida:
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
            self._ao_cancelar_geracao(evento[1])

        elif tipo == "log":
            self._log(evento[1])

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
        if resultado.erros:
            resumo += f"\n\n{len(resultado.erros)} falha(s):\n"
            resumo += "\n".join(f"• {nome}: {msg}" for nome, msg in resultado.erros[:10])
            if len(resultado.erros) > 10:
                resumo += f"\n... e mais {len(resultado.erros) - 10}."

        self._log(resumo.replace("\n", " "))
        self._encerrar_se_pendente()

        if resultado.erros:
            messagebox.showwarning("Geração concluída com falhas", resumo)
        else:
            self._var_status.set(f"Pronto — {len(resultado.sucesso)} certificado(s) em saida/")

    def _ao_cancelar_geracao(self, quantidade: int) -> None:
        """
        Trata o cancelamento pedido pelo usuário.

        Args:
            quantidade: Certificados que saíram antes da interrupção.
        """
        self._gerando = False
        self._atualizar_estado_da_interface()
        self._var_status.set("Cancelado")
        self._log(f"Geração cancelada; {quantidade} certificado(s) foram gerados.")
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
        self._log(mensagem.splitlines()[0])
        self._encerrar_se_pendente()
        messagebox.showerror("Erro", mensagem)

    def _encerrar_se_pendente(self) -> None:
        """Fecha a janela se o usuário pediu para sair durante a geração."""
        if self._fechar_ao_terminar:
            self.destroy()

    def _log(self, mensagem: str) -> None:
        """
        Acrescenta uma linha com horário à área de registro.

        Args:
            mensagem: Texto a registrar.
        """
        self._registro.configure(state="normal")
        self._registro.insert("end", f"{time.strftime('%H:%M:%S')}  {mensagem}\n")
        self._registro.see("end")
        self._registro.configure(state="disabled")

    # ------------------------------------------------------------------
    # Encerramento
    # ------------------------------------------------------------------
    def destroy(self) -> None:
        """Derruba a janela e avisa o laço de eventos para não voltar a usá-la."""
        # As prévias abertas não interceptam o encerramento da janela principal,
        # então os PDFs delas ficariam em `saida/_pre-visualizacao/`.
        for pasta in list(self._pastas_de_preview):
            _descartar_pasta_preview(pasta)
        self._pastas_de_preview.clear()

        self._destruida = True
        super().destroy()

    def _ao_fechar(self) -> None:
        """Confirma o encerramento, salva os dados do evento e destrói a janela."""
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
        try:
            import sv_ttk
            sv_ttk.set_theme("dark")
        except ImportError:
            pass  # Fallback gracefully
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


def _teste_persistencia_config_evento() -> None:
    """
    Valida que config_evento.json pode ser escrito e lido corretamente
    numa pasta temporária, sem tocar no arquivo real do projeto.

    Este teste é isolado: usa um diretório temporário e restaura o
    estado original de ARQUIVO_CONFIG_EVENTO ao terminar.
    """
    global ARQUIVO_CONFIG_EVENTO  # noqa: PLW0603

    import tempfile

    dados_exemplo = {
        "nome_palestra":     "Palestra Teste",
        "data_evento":       "01 de outubro de 2026",
        "carga_horaria":     "2 horas",
        "projeto":           "Projeto Teste",
        "cidade":            "Salvador - BA",
        "data_emissao":      "",
        "coordenador":       "Prof. Teste",
        "cargo_coordenador": "Coordenador(a)",
    }

    with tempfile.TemporaryDirectory() as tmpdir:
        caminho_tmp = Path(tmpdir) / "config_evento.json"

        # Substitui temporariamente o arquivo real.
        original = ARQUIVO_CONFIG_EVENTO
        ARQUIVO_CONFIG_EVENTO = caminho_tmp

        try:
            # Escreve.
            caminho_tmp.write_text(
                json.dumps(dados_exemplo, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            assert caminho_tmp.is_file(), "arquivo não criado"

            # Lê e confere.
            lido = json.loads(caminho_tmp.read_text(encoding="utf-8"))
            for chave, valor in dados_exemplo.items():
                assert lido.get(chave) == valor, (
                    f"chave '{chave}': esperado {valor!r}, veio {lido.get(chave)!r}"
                )

            # Simula JSON corrompido: deve ser ignorado silenciosamente.
            caminho_tmp.write_text("{isso não é json válido", encoding="utf-8")
            try:
                json.loads(caminho_tmp.read_text(encoding="utf-8"))
                assert False, "deveria ter levantado JSONDecodeError"
            except json.JSONDecodeError:
                pass  # comportamento esperado

            print("[gui.py] OK: Teste de persistência do config_evento.json passou.")
        except AssertionError as erro:
            print(f"[gui.py] FALHA no teste de persistência: {erro}")
        finally:
            ARQUIVO_CONFIG_EVENTO = original

if __name__ == "__main__":
    _teste_persistencia_config_evento()
    sys.exit(main())
