"""
tests/smoke_test.py
Teste de fumaça do fluxo completo: ambiente, dados, modelos, geração
unitária, geração em lote, união de PDFs, política de sobrescrita e limpeza.

Como rodar:
    python -m tests.smoke_test

Regras de conduta do teste:
    - Não usa pytest: só a biblioteca padrão e as dependências de produção.
    - Não aborta no primeiro erro. Cada etapa é registrada como OK ou FALHA e
      o teste continua, para que uma execução mostre TODAS as falhas de uma vez.
    - Códigos de saída: 0 se tudo passou, 1 se alguma etapa falhou.
    - Roda numa pasta de dados TEMPORÁRIA (variável de ambiente
      GERADOR_CERTIFICADOS_DADOS, definida antes de importar `src`): os
      modelos, a saída e a configuração reais do usuário não são lidos nem
      alterados, e o resultado não depende do que já existe em `saida/`.
      A pasta temporária é apagada no final, mesmo com o teste interrompido.

Etapas:
    1. Ambiente        — pastas do projeto e modelo disponível
    2. Dados           — CSV falso, tratamento e estatísticas de presença
    3. Templates       — listagem, carregamento e pré-visualização
    4. Geração unitária— um certificado, com o nome conferido no texto do PDF
    5. Geração em lote— três certificados numa pasta de execução nova,
                         pares (participante, caminho) e callback conferidos
    6. União           — PDF único com uma página por participante
    7. Sobrescrita     — mesmo nome substitui; só homônimos do mesmo lote
                         ganham sufixo "_2"
    8. Limpeza         — devolve o repositório ao estado inicial
"""

from __future__ import annotations

import io
import os
import re
import shutil
import sys
import tempfile
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# `python -m tests.smoke_test` não coloca a pasta do projeto no caminho quando o
# pacote é executado como script; o ajuste abaixo garante que `src` importe.
RAIZ_PROJETO = Path(__file__).resolve().parent.parent
if str(RAIZ_PROJETO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROJETO))

# Pasta de dados temporária: precisa existir ANTES do import de `src`, porque
# as constantes abaixo (e alguns módulos) calculam as pastas no import.
PASTA_DADOS_TEMPORARIA = Path(tempfile.mkdtemp(prefix="smoke_certificados_"))
os.environ["GERADOR_CERTIFICADOS_DADOS"] = str(PASTA_DADOS_TEMPORARIA)

import pymupdf  # noqa: E402 - import após o ajuste do caminho, por necessidade

from src import armazenamento, dados, gerador, templates  # noqa: E402
from src.dados import Participante  # noqa: E402

# ---------------------------------------------------------------------------
# Constantes do teste
# ---------------------------------------------------------------------------

# Total de etapas, usado no relatório "[N/8]".
TOTAL_ETAPAS = 8

# Tempo aceitável para a execução inteira (segundos).
TEMPO_MAXIMO = 30.0

# Tentativas (e pausa entre elas) ao remover um arquivo que o Windows ainda
# está liberando. O OneDrive e o antivírus abrem os PDFs recém-gravados por
# um instante, e sem essa espera a limpeza falha de forma intermitente.
TENTATIVAS_REMOCAO = 5
INTERVALO_REMOCAO = 0.3

# Pastas usadas pelo teste: as do programa, resolvidas dentro da pasta de dados
# temporária. Na primeira chamada, o modelo de `templates/` do projeto é
# copiado para lá (se existir); senão o teste cria um modelo sintético.
PASTA_TEMPLATES = armazenamento.obter_pasta_modelos()
PASTA_SAIDA = armazenamento.obter_pasta_saida_padrao()

# Modelo sintético, criado só quando a pasta de modelos está vazia. O prefixo
# `_` faz o arquivo ser ignorado por `templates.listar_modelos()`, então ele
# nunca aparece na interface nem em uma listagem normal.
NOME_MODELO_SINTETICO = "_smoke.pdf"

# Planilha de mentira, gravada dentro da pasta de saída porque
# `dados.carregar_csv` trabalha com arquivos (e nada é criado fora das pastas
# do programa).
NOME_CSV_FALSO = "_smoke_participantes.csv"

# PDF único do teste de união.
NOME_PDF_UNIDO = "_smoke_unificados.pdf"

# Planilha de mentira: 5 linhas, com nome simples, nome com acento e partícula,
# duplicata (mesmo e-mail + mesma palestra) e uma linha sem e-mail. A coluna de
# presença mistura "Sim", "sim", "S" e "Não" para exercitar as variações
# aceitas pelo módulo de dados.
CABECALHO_CSV = (
    "Nome completo,E-mail,Palestra,Você assistiu a palestra completa?"
)
LINHAS_CSV = (
    "Ana Souza,ana@exemplo.com,Inteligência Artificial,Sim",
    "JOÃO DA SILVA,joao@exemplo.com,Inteligência Artificial,sim",
    "Bruno Costa,bruno@exemplo.com,Python para Todos,S",
    "Bruno Costa Sobrinho,bruno@exemplo.com,Python para Todos,Não",
    "Carla Nunes,,Python para Todos,Sim",
)

# Quantidade de linhas esperadas depois do tratamento: 5 menos a linha sem
# e-mail. "Bruno Costa Sobrinho" divide o e-mail com "Bruno Costa", mas é
# outra pessoa: desde a Fase 4 fica (a revisão avisa "duplicado").
TOTAL_TRATADOS_ESPERADO = 4

# Participantes confirmados na etapa 2 (Ana, João e Bruno; Carla foi
# descartada por não ter e-mail e o Bruno Sobrinho não assistiu completo).
TOTAL_PRESENTES_ESPERADO = 3

# Configuração usada em todas as gerações do teste.
CONFIG_GERACAO = gerador.ConfiguracaoGeracao(
    titulo_evento="CERTIFICADO",
    nome_evento="Smoke Test — Evento de Teste",
    nome_palestrante="Dra. Maria de Souza",
    data_evento="12 de agosto de 2026",
    local_evento="Canal do YouTube",
    carga_horaria_padrao="1h30min",
    pasta_saida=str(PASTA_SAIDA),
    sobrescrever=False,
)


# ---------------------------------------------------------------------------
# Erro de etapa
# ---------------------------------------------------------------------------
class FalhaEtapa(AssertionError):
    """
    Uma verificação do smoke test não passou.

    Deriva de `AssertionError` para deixar claro, no relatório, que a falha é
    do teste e não um defeito do código sob teste — mas continua sendo uma
    exceção comum, então o relatório trata igual às demais.
    """


# ---------------------------------------------------------------------------
# Relatório
# ---------------------------------------------------------------------------
@dataclass
class Resultado:
    """
    Uma linha do relatório.

    Atributos:
        numero: Posição da etapa, começando em 1.
        descricao: O que a etapa verificava.
        ok: True quando tudo deu certo.
        detalhe: Razão da falha, ou observação útil quando deu certo.
    """

    numero: int
    descricao: str
    ok: bool
    detalhe: str = ""


@dataclass
class Relatorio:
    """
    Acumula as etapas e imprime o resumo final.

    Atributos:
        resultados: Uma entrada por etapa executada, na ordem.
        inicio: Momento (epoch) em que o teste começou.
    """

    resultados: list[Resultado] = field(default_factory=list)
    inicio: float = field(default_factory=time.monotonic)

    @property
    def total_ok(self) -> int:
        """Quantas etapas passaram."""
        return sum(1 for resultado in self.resultados if resultado.ok)

    @property
    def falhas(self) -> list[Resultado]:
        """As etapas que falharam."""
        return [resultado for resultado in self.resultados if not resultado.ok]

    def executar(self, descricao: str, acao: Callable[[], str]) -> bool:
        """
        Executa uma etapa e imprime o resultado na hora.

        A ação devolve uma observação curta (opcional), mostrada depois do OK.
        Nenhuma exceção é repassada: uma etapa que estoura vira uma linha
        FALHA e o teste segue para a próxima.

        Args:
            descricao: O que a etapa verifica.
            acao: Função sem argumentos que faz a verificação.

        Returns:
            bool: True quando a etapa passou.
        """
        numero = len(self.resultados) + 1

        try:
            observacao = acao() or ""
        except Exception as erro:  # noqa: BLE001 - o teste não pode morrer aqui
            self.resultados.append(
                Resultado(numero, descricao, False, f"{type(erro).__name__}: {erro}")
            )
            print(f"[{numero}/{TOTAL_ETAPAS}] {descricao} ... FALHA: {erro}")
            if not isinstance(erro, FalhaEtapa):
                # Erro inesperado vale um rastro: foi um bug no teste ou uma
                # exceção escapes de verdade do código sob teste.
                print(traceback.format_exc().rstrip())
            return False

        self.resultados.append(Resultado(numero, descricao, True, observacao))
        sufixo = f" — {observacao}" if observacao else ""
        print(f"[{numero}/{TOTAL_ETAPAS}] {descricao} ... OK{sufixo}")
        return True

    def resumir(self) -> int:
        """
        Imprime o resumo e devolve o código de saída do processo.

        Returns:
            int: 0 se todas as etapas passaram, 1 se alguma falhou.
        """
        decorrido = time.monotonic() - self.inicio
        print("")

        if self.falhas:
            print(f"Falhas ({len(self.falhas)}):")
            for resultado in self.falhas:
                print(f"  {resultado.numero}. {resultado.descricao}: {resultado.detalhe}")

        print("")
        print(f"{self.total_ok}/{len(self.resultados)} etapas OK em {decorrido:.1f}s")
        if decorrido > TEMPO_MAXIMO:
            print(f"Atenção: o teste passou de {TEMPO_MAXIMO:.0f}s, o que é inesperado.")

        return 0 if self.total_ok == len(self.resultados) and self.resultados else 1


# ---------------------------------------------------------------------------
# Helpers de arquivo
# ---------------------------------------------------------------------------
def _fotografia(pasta: Path) -> set[Path]:
    """
    Tira a "fotografia" do conteúdo de uma pasta, para saber o que é nosso.

    Args:
        pasta: Pasta a fotografar.

    Returns:
        set[Path]: Conjunto de caminhos que existem dentro de `pasta`.
    """
    return {item for item in pasta.rglob("*")}


def _remover(alvo: Path) -> None:
    """
    Remove um arquivo ou uma pasta, sem reclamar se já não existir.

    No Windows, um antivírus ou o OneDrive podem segurar o arquivo por alguns
    instantes depois que ele é gravado, e a remoção falha com `PermissionError`
    (WinError 32). Como isso é uma condição Passageira e não um erro do
    programa, a remoção é repetida algumas vezes antes de desistir.

    Args:
        alvo: Caminho a remover.
    """
    if not alvo.exists():
        return

    if alvo.is_dir():
        shutil.rmtree(alvo, ignore_errors=True)
        return

    for tentativa in range(TENTATIVAS_REMOCAO):
        try:
            alvo.unlink()
            return
        except FileNotFoundError:
            return
        except PermissionError:
            if tentativa == TENTATIVAS_REMOCAO - 1:
                raise
            time.sleep(INTERVALO_REMOCAO)


def _tentar_remover(alvo: Path) -> bool:
    """
    Remove um arquivo, tolerando falha, e diz se ele sumiu.

    Usada só na limpeza: ali, um arquivo que o sistema travou é melhor
    reportado do que transformador em exceção, porque o resto da limpeza
    precisa continuar.

    Args:
        alvo: Caminho a remover.

    Returns:
        bool: True se o arquivo não existe mais ao final.
    """
    try:
        _remover(alvo)
    except OSError as erro:
        print(f"  [aviso] não foi possível remover {alvo.name}: {erro}")
        return False
    return not alvo.exists()


def _texto_centralizado(
    pagina: Any,
    texto: str,
    y: float,
    fonte: str,
    tamanho: float,
    cor: tuple[float, float, float],
) -> None:
    """
    Escreve um texto centralizado horizontalmente na página.

    `Page.insert_text` não tem opção de alinhamento (só `insert_textbox` tem),
    então a posição horizontal é calculada a partir da largura do texto.

    Args:
        pagina: Página de destino.
        texto: Texto a escrever.
        y: Altura da linha de base, em pontos.
        fonte: Nome interno da fonte do PyMuPDF ("helv", "hebo"...).
        tamanho: Tamanho da fonte, em pontos.
        cor: Cor RGB, com valores de 0.0 a 1.0.
    """
    largura = pymupdf.get_text_length(texto, fontname=fonte, fontsize=tamanho)
    x = (pagina.rect.width - largura) / 2
    pagina.insert_text((x, y), texto, fontname=fonte, fontsize=tamanho, color=cor)


def _criar_pdf_sintetico(caminho: Path) -> None:
    """
    Gera um PDF de modelo A4 paisagem, para quando a pasta de modelos está vazia.

    O arquivo tem moldura, um título e marcadores `{{campo}}`: o gerador
    escreve os textos por cima, e o `{{nome}}` sozinho já permite conferir a
    extração de texto na etapa 4.

    Args:
        caminho: Onde gravar o PDF.
    """
    documento = pymupdf.open()
    try:
        pagina = documento.new_page(width=842, height=595)

        # Moldura dupla, como num certificado real.
        pagina.draw_rect(pymupdf.Rect(30, 30, 812, 565), color=(0.35, 0.35, 0.35), width=2)
        pagina.draw_rect(pymupdf.Rect(42, 42, 800, 553), color=(0.6, 0.6, 0.6), width=0.7)

        _texto_centralizado(pagina, "{{titulo}}", 150, "hebo", 34, (0.12, 0.12, 0.12))
        _texto_centralizado(pagina, "{{evento}}", 200, "helv", 15, (0.3, 0.3, 0.3))
        _texto_centralizado(pagina, "{{nome}}", 360, "hebo", 30, (0.1, 0.1, 0.1))
        _texto_centralizado(pagina, "{{palestra}}", 400, "helv", 16, (0.25, 0.25, 0.25))
        _texto_centralizado(
            pagina,
            "{{data}} — {{carga_horaria}}",
            440,
            "helv",
            13,
            (0.35, 0.35, 0.35),
        )
        _texto_centralizado(pagina, "{{email}}", 490, "helv", 11, (0.45, 0.45, 0.45))

        documento.save(str(caminho), garbage=3, deflate=True)
    finally:
        documento.close()


def _texto_da_primeira_pagina(caminho: Path) -> str:
    """
    Extrai o texto da primeira página de um PDF.

    Args:
        caminho: Caminho do PDF.

    Returns:
        str: Texto extraído (pode ser vazio).
    """
    with pymupdf.open(str(caminho)) as documento:
        return documento.load_page(0).get_text()


# ---------------------------------------------------------------------------
# O teste
# ---------------------------------------------------------------------------
class SmokeTest:
    """
    O smoke test propriamente dito.

    Cada método `_etapaN` cobre uma etapa e devolve uma observação curta.
    A limpeza roda no `finally` de `executar`, mesmo com teste interrompido.
    """

    def __init__(self) -> None:
        """
        Prepara o estado compartilhado entre as etapas.

        Tudo começa vazio de propósito: se uma etapa falhar, as seguintes
        detectam a ausência com `_exigir` e falham com uma mensagem clara
        ("a etapa X não prodiu Y"), em vez de estourar um `AttributeError`
        que esconderia a causa original.
        """
        self.relatorio = Relatorio()

        # Etapa 1
        self._caminho_modelo: Path | None = None
        # Etapa 2
        self.participantes: list[Participante] = []
        self._nomes: list[str] = []
        # Etapa 3
        self.modelo: Any = None
        # Etapa 4
        self._unico: Path | None = None
        # Etapa 5
        self._lote: list[Path] = []
        # Etapa 6
        self._unido: Path | None = None
        # Etapa 7
        self._par_sobrescrita: tuple[Path, Path] | None = None

        # Limpeza
        self.criado_por_mim: set[Path] = set()
        self.antes_saida: set[Path] = set()
        self.antes_templates: set[Path] = set()

    @staticmethod
    def _exigir(valor: Any, mensagem: str) -> Any:
        """
        Devolve o valor recebido, ou falha com a mensagem se ele não existir.

        Args:
            valor: Valor vindo de uma etapa anterior.
            mensagem: Razão a mostrar quando o valor não estiver lá.

        Returns:
            Any: O próprio `valor`, já conferido.

        Raises:
            FalhaEtapa: Se `valor` for `None` ou uma coleção vazia.
        """
        if valor is None or (isinstance(valor, (list, tuple, set)) and not valor):
            raise FalhaEtapa(mensagem)
        return valor

    # -- Etapa 1 ---------------------------------------------------------
    def _etapa1_ambiente(self) -> str:
        """
        Garante as pastas do projeto e um modelo disponível.

        Returns:
            str: Observação com o modelo em uso.
        """
        for pasta in (PASTA_TEMPLATES, PASTA_SAIDA):
            if not pasta.is_dir():
                pasta.mkdir(parents=True, exist_ok=True)
                self.criado_por_mim.add(pasta)
        self.antes_saida = _fotografia(PASTA_SAIDA)
        self.antes_templates = _fotografia(PASTA_TEMPLATES)

        modelos = templates.listar_modelos()
        if modelos:
            self._caminho_modelo = PASTA_TEMPLATES / modelos[0]
            return f"{len(modelos)} modelo(s) na pasta de modelos; usando '{modelos[0]}'"

        caminho = PASTA_TEMPLATES / NOME_MODELO_SINTETICO
        _criar_pdf_sintetico(caminho)
        self.criado_por_mim.add(caminho)
        self._caminho_modelo = caminho
        return (
            "a pasta de modelos estava vazia; criado o modelo sintético "
            f"{NOME_MODELO_SINTETICO}"
        )

    # -- Etapa 2 ---------------------------------------------------------
    def _etapa2_dados(self) -> str:
        """
        Monta o CSV falso e roda o pipeline de dados.

        Returns:
            str: Observação com shapes e estatísticas.
        """
        caminho = PASTA_SAIDA / NOME_CSV_FALSO
        conteudo = io.StringIO()
        conteudo.write(CABECALHO_CSV + "\n")
        for linha in LINHAS_CSV:
            conteudo.write(linha + "\n")

        caminho.write_bytes(conteudo.getvalue().encode("utf-8-sig"))
        self.criado_por_mim.add(caminho)

        bruto = dados.carregar_csv(caminho)
        tratado = dados.tratar_dados(bruto)
        presentes, estatisticas = dados.validar_participantes(tratado, apenas_completos=True)

        if len(tratado) != TOTAL_TRATADOS_ESPERADO:
            raise FalhaEtapa(
                f"tratamento deveria deixar {TOTAL_TRATADOS_ESPERADO} linhas, "
                f"veio {len(tratado)}: {list(tratado.columns)}"
            )
        if len(presentes) != TOTAL_PRESENTES_ESPERADO:
            raise FalhaEtapa(
                f"esperava {TOTAL_PRESENTES_ESPERADO} presentes, veio {len(presentes)}"
            )

        self.participantes = [
            Participante.from_row(linha) for _, linha in presentes.iterrows()
        ]
        if not self.participantes:
            raise FalhaEtapa("nenhum participante sobrou para gerar")

        self._nomes = [participante.nome for participante in self.participantes]

        return (
            f"cruto {bruto.shape[0]}x{bruto.shape[1]} | tratado {tratado.shape[0]}x"
            f"{tratado.shape[1]} | inscritos {estatisticas['inscritos']}, presentes "
            f"{estatisticas['presentes']} ({estatisticas['taxa_presenca']}%)"
        )

    # -- Etapa 3 ---------------------------------------------------------
    def _etapa3_templates(self) -> str:
        """
        Carrega o modelo e gera a pré-visualização.

        Returns:
            str: Observação com dimensões, origem dos campos e tamanho do preview.
        """
        caminho_modelo = self._exigir(
            self._caminho_modelo, "a etapa 1 (ambiente) não deixou um modelo disponível"
        )

        self.modelo = templates.carregar_modelo(caminho_modelo)
        origem = "JSON do modelo" if not self.modelo.metadados_padrao else "metadados padrão"

        if self.modelo.largura <= 0 or self.modelo.altura <= 0:
            raise FalhaEtapa(
                f"dimensões inválidas: {self.modelo.largura}x{self.modelo.altura} pt"
            )

        imagem = templates.gerar_preview(self.modelo, largura_max=800)
        if imagem.width > 800:
            raise FalhaEtapa(f"preview largo demais: {imagem.width}px")

        return (
            f"{self.modelo.nome} {self.modelo.largura:g}x{self.modelo.altura:g} pt | "
            f"campos de {origem} ({len(self.modelo.campos)}) | preview "
            f"{imagem.width}x{imagem.height} {imagem.mode}"
        )

    # -- Etapa 4 ---------------------------------------------------------
    def _etapa4_geracao_unitaria(self) -> str:
        """
        Gera um certificado e confere o nome dentro do texto do PDF.

        Returns:
            str: Observação com o arquivo gerado.
        """
        self._exigir(
            self.participantes, "a etapa 2 (dados) não produziu participantes para gerar"
        )
        self._exigir(self.modelo, "a etapa 3 (templates) não carregou o modelo")

        participante = self.participantes[0]
        caminho = Path(gerador.gerar_certificado(participante, self.modelo, CONFIG_GERACAO))
        self._unico = caminho

        if not caminho.is_file():
            raise FalhaEtapa(f"o PDF não foi criado: {caminho}")
        if caminho.parent.resolve() != PASTA_SAIDA.resolve():
            raise FalhaEtapa(f"o PDF foi gravado fora da pasta de saída: {caminho}")

        texto = _texto_da_primeira_pagina(caminho)
        if participante.nome not in texto:
            raise FalhaEtapa(
                f"o nome '{participante.nome}' não apareceu no texto do PDF: {texto!r}"
            )

        return f"{caminho.name} ({caminho.stat().st_size} bytes) contém '{participante.nome}'"

    # -- Etapa 5 ---------------------------------------------------------
    def _etapa5_geracao_lote(self) -> str:
        """
        Gera o lote inteiro e confere o callback de progresso.

        Returns:
            str: Observação com o resumo do lote.
        """
        self._exigir(
            self.participantes, "a etapa 2 (dados) não produziu participantes para gerar"
        )
        self._exigir(self.modelo, "a etapa 3 (templates) não carregou o modelo")

        chamadas: list[tuple[int, int, str]] = []

        def registrar(atual: int, total: int, nome: str) -> None:
            """
            Callback de progresso: guarda o que o gerador informou.

            Args:
                atual: Posição do participante, começando em 1.
                total: Total de participantes do lote.
                nome: Nome do participante processado.
            """
            chamadas.append((atual, total, nome))

        esperado = len(self.participantes)
        resultado = gerador.gerar_certificados(
            self.participantes,
            self.modelo,
            CONFIG_GERACAO,
            callback_progresso=registrar,
        )
        self._lote = [Path(caminho) for caminho in resultado.caminhos]

        pasta_execucao = Path(resultado.pasta)
        if pasta_execucao.parent.resolve() != PASTA_SAIDA.resolve():
            raise FalhaEtapa(f"a pasta da execução não está dentro da saída: {pasta_execucao}")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}_\d{4}_.+", pasta_execucao.name):
            raise FalhaEtapa(f"nome inesperado da pasta da execução: {pasta_execucao.name}")
        for item, participante in zip(resultado.sucesso, self.participantes):
            if item.participante is not participante:
                raise FalhaEtapa("o par (participante, caminho) não preserva o participante")
            if Path(item.caminho).parent != pasta_execucao:
                raise FalhaEtapa(f"PDF fora da pasta da execução: {item.caminho}")

        if resultado.erros:
            raise FalhaEtapa(f"erros no lote: {resultado.erros}")
        if len(resultado.sucesso) != esperado:
            raise FalhaEtapa(f"esperava {esperado} certificados, veio {len(resultado.sucesso)}")
        if len(chamadas) != esperado:
            raise FalhaEtapa(f"callback chamado {len(chamadas)}x, esperava {esperado}x")
        for indice, (atual, total, nome) in enumerate(chamadas, start=1):
            if atual != indice or total != esperado:
                raise FalhaEtapa(
                    f"progresso incoerente na chamada {indice}: (atual={atual}, total={total})"
                )
            if nome != self._nomes[indice - 1]:
                raise FalhaEtapa(
                    f"progresso com nome inesperado: '{nome}' != '{self._nomes[indice - 1]}'"
                )

        return (
            f"{len(resultado.sucesso)} PDF(s) em {pasta_execucao.name}/, "
            f"callback com {len(chamadas)} chamadas"
        )

    # -- Etapa 6 ---------------------------------------------------------
    def _etapa6_uniao(self) -> str:
        """
        Junta o lote em um PDF e confere páginas e nomes.

        Returns:
            str: Observação com o número de páginas.
        """
        self._exigir(self._lote, "a etapa 5 (lote) não gerou certificados para unir")

        destino = PASTA_SAIDA / NOME_PDF_UNIDO
        caminho = Path(gerador.unir_em_pdf(self._lote, destino))
        self._unido = caminho

        if not caminho.is_file():
            raise FalhaEtapa(f"o PDF unificado não foi criado: {caminho}")

        with pymupdf.open(str(caminho)) as documento:
            paginas = documento.page_count
            texto = "\n".join(pagina.get_text() for pagina in documento)

        if paginas != len(self._lote):
            raise FalhaEtapa(f"esperava {len(self._lote)} páginas, veio {paginas}")

        faltando = [nome for nome in self._nomes if nome not in texto]
        if faltando:
            raise FalhaEtapa(f"nomes ausentes no PDF unificado: {faltando}")

        return f"{caminho.name} com {paginas} página(s) e {len(self._nomes)} nome(s)"

    # -- Etapa 7 ---------------------------------------------------------
    def _etapa7_sobrescrita(self) -> str:
        """
        Confere a política de nomes: substituir, e sufixo só para homônimos.

        1. Gerar duas vezes o mesmo participante (chamada avulsa) grava no
           MESMO arquivo, sem acumular "_2", "_3".
        2. Num lote, dois participantes DIFERENTES com o mesmo nome geram
           `nome.pdf` e `nome_2.pdf` na mesma pasta de execução.

        Returns:
            str: Observação com os nomes de arquivo.
        """
        self._exigir(self.modelo, "a etapa 3 (templates) não carregou o modelo")
        self._exigir(
            self.participantes, "a etapa 2 (dados) não produziu participantes para gerar"
        )

        participante = self.participantes[0]
        primeiro = Path(gerador.gerar_certificado(participante, self.modelo, CONFIG_GERACAO))
        segundo = Path(gerador.gerar_certificado(participante, self.modelo, CONFIG_GERACAO))
        if primeiro != segundo:
            raise FalhaEtapa(f"a segunda geração criou outro arquivo: {segundo.name}")
        sufixados = sorted(p.name for p in primeiro.parent.glob(f"{primeiro.stem}_*.pdf"))
        if sufixados:
            raise FalhaEtapa(f"sufixos acumulados na pasta de saída: {sufixados}")

        homonimo_a = Participante(nome="Ana Souza", email="ana.a@exemplo.com")
        homonimo_b = Participante(nome="Ana Souza", email="ana.b@exemplo.com")
        lote = gerador.gerar_certificados([homonimo_a, homonimo_b], self.modelo, CONFIG_GERACAO)
        if lote.erros:
            raise FalhaEtapa(f"erros no lote de homônimos: {lote.erros}")
        nomes = [Path(item.caminho).name for item in lote.sucesso]
        if len(set(nomes)) != 2 or not nomes[1].endswith("_2.pdf"):
            raise FalhaEtapa(f"homônimos deveriam gerar nome e nome_2: {nomes}")
        if [item.participante.email for item in lote.sucesso] != [
            homonimo_a.email,
            homonimo_b.email,
        ]:
            raise FalhaEtapa("os PDFs dos homônimos não ficaram com o participante certo")

        self._par_sobrescrita = tuple(Path(item.caminho) for item in lote.sucesso)
        return f"{primeiro.name} substituído; homônimos: {nomes[0]} e {nomes[1]}"

    # -- Etapa 8 ---------------------------------------------------------
    def _etapa8_limpeza(self) -> str:
        """
        Remove tudo o que o teste criou e confere o estado do repositório.

        Returns:
            str: Observação com a quantidade de itens removidos.
        """
        removidos: list[Path] = []
        pendentes: list[Path] = []

        def limpar(alvo: Path) -> None:
            """
            Remove um alvo e o separa entre "removido" e "não conseguiu".

            Args:
                alvo: Caminho a remover.
            """
            if _tentar_remover(alvo):
                removidos.append(alvo)
            else:
                pendentes.append(alvo)

        # Preferência pelo caminho declarado, que cobre o que o gerador criou
        # fora do padrão (o PDF "_2" da etapa 7, por exemplo).
        for alvo in sorted(self.criado_por_mim, key=lambda p: len(str(p)), reverse=True):
            if alvo.exists():
                limpar(alvo)

        # Varredura final: qualquer PDF, CSV ou pasta que tenha aparecido na
        # pasta de saída e não estava na fotografia inicial.
        for atual in sorted(_fotografia(PASTA_SAIDA), key=lambda p: len(str(p)), reverse=True):
            if atual in self.antes_saida:
                continue
            limpar(atual)

        # Na pasta de modelos, só o modelo sintético é nosso.
        for atual in sorted(_fotografia(PASTA_TEMPLATES), key=lambda p: len(str(p)), reverse=True):
            if atual in self.antes_templates:
                continue
            limpar(atual)

        # As pastas continuam lá, vazias do que era nosso.
        for pasta in (PASTA_SAIDA, PASTA_TEMPLATES):
            if not pasta.is_dir():
                raise FalhaEtapa(f"a pasta {pasta} não pode ter sido removida")

        if removidos:
            print("Arquivos removidos:")
            for alvo in removidos:
                # Os arquivos moram na pasta de dados do usuário, que fica fora
                # do projeto: o caminho é impresso inteiro quando não dá para
                # encurtá-lo em relação à raiz do projeto.
                try:
                    print(f"  - {alvo.relative_to(RAIZ_PROJETO)}")
                except ValueError:
                    print(f"  - {alvo}")

        if pendentes:
            raise FalhaEtapa(
                "o Windows continued com estes arquivos abertos; apague na mão: "
                + ", ".join(alvo.name for alvo in pendentes)
            )

        return f"{len(removidos)} item(ns) removido(s)"

    # -- Execução --------------------------------------------------------
    def executar(self) -> None:
        """
        Roda as etapas 1 a 7. A etapa 8 é responsabilidade de `finalizar`.
        """
        self.relatorio.executar("Ambiente: pastas e modelo disponível", self._etapa1_ambiente)
        self.relatorio.executar("Dados: planilha, tratamento e presença", self._etapa2_dados)
        self.relatorio.executar("Templates: carregar modelo e gerar preview", self._etapa3_templates)
        self.relatorio.executar("Geração unitária: nome dentro do PDF", self._etapa4_geracao_unitaria)
        self.relatorio.executar("Geração em lote: resultados e progresso", self._etapa5_geracao_lote)
        self.relatorio.executar("União: PDF único com todas as páginas", self._etapa6_uniao)
        self.relatorio.executar("Sobrescrita: substitui; _2 só para homônimos", self._etapa7_sobrescrita)

    def finalizar(self) -> None:
        """
        Roda a etapa de limpeza e imprime a confirmação do repositório.
        """
        self.relatorio.executar("Limpeza: remover tudo o que o teste criou", self._etapa8_limpeza)
        print("Limpeza concluída. Pasta de dados real não foi usada.")


def main() -> int:
    """
    Executa o smoke test inteiro.

    Returns:
        int: 0 se todas as etapas passaram, 1 se alguma falhou.
    """
    print("Smoke test do gerador de certificados")
    print(f"Projeto: {RAIZ_PROJETO}")
    print("")

    teste = SmokeTest()

    try:
        teste.executar()
    except KeyboardInterrupt:
        print("")
        print("Execução interrompida. Seguindo para a limpeza.")
    except Exception:  # noqa: BLE001 - nenhuma falha pode deixar lixo para trás
        print("")
        print("Erro inesperado no controle das etapas:")
        print(traceback.format_exc().rstrip())
    finally:
        teste.finalizar()
        shutil.rmtree(PASTA_DADOS_TEMPORARIA, ignore_errors=True)

    return teste.relatorio.resumir()


if __name__ == "__main__":
    sys.exit(main())
