"""
dados.py
Leitura, tratamento e validação da planilha exportada do Google Forms.

Fluxo de uso típico:

    df_bruto = dados.carregar_csv("participantes.csv")
    df_tratado = dados.tratar_dados(df_bruto)
    df_presentes, stats = dados.validar_participantes(df_tratado)

O Google Forms exporta a planilha com uma linha de cabeçalho contendo os
rótulos das perguntas e, dependendo do formato escolhido, pode incluir uma
ou mais linhas de metadados antes dos dados reais.

Exemplo de CSV (UTF-8 com BOM, exportado pelo Google Forms):
    Timestamp,Nome completo,E-mail,Palestra,Você assistiu a palestra completa?
    12/08/2026 19:00:00,João da Silva,joao@email.com,Palestra A,Sim

Planilha de UMA palestra só
---------------------------
Cada exportação do Google Forms é de UMA palestra, e a lista de presença é do
evento inteiro. É comum, portanto, o CSV não ter coluna de palestra nem de
presença:

    Carimbo de data/hora,Nome Completo do Participante,Contato de e-mail
    12/08/2026 19:00:00,João da Silva,joao@email.com

Nesse formato:

    - a coluna de palestra não é erro: `tratar_dados` cria a coluna interna
      `_palestra` com o valor `__UNICA__`, e `listar_palestras` devolve
      `["__UNICA__"]` para a GUI esconder o seletor (o nome da palestra vem do
      formulário da interface);
    - a coluna de presença não é erro: `validar_participantes` avisa em stderr
      e devolve todo mundo;
    - os rótulos são localizados por `localizar_coluna`, que casa por substring
      quando o match exato falha ("e-mail" acha "Contato de e-mail").
"""

import io
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

# Extensões aceitas para a planilha de participantes.
EXTENSOES_CSV = (".csv",)

# Order de tentativa dos encodings na leitura do arquivo.
# utf-8-sig primeiro porque o Google Forms costuma exportar com BOM.
ENCODINGS_TENTADOS = ("utf-8-sig", "utf-8", "latin-1")

# Candidatas a coluna de nome do participante, em ordem de prioridade.
# A comparação é feita sobre o rótulo normalizado (sem acentos/minúsculas).
COLUNAS_NOME_CANDIDATAS = (
    "nome",
    "nome completo",
    "nome e sobrenome",
    "full name",
    "nome do participante",
    "participante",
)

# Candidatas a coluna de e-mail, em ordem de prioridade.
COLUNAS_EMAIL_CANDIDATAS = (
    "e-mail",
    "email",
    "e mail",
    "contato de e-mail",
    "contato de email",
    "contato e-mail",
    "correio eletronico",
    "correio electronico",
)

# Candidatas a coluna que indica qual palestra foi assistida.
COLUNAS_PALESTRA_CANDIDATAS = (
    "palestra",
    "qual palestra",
    "nome da palestra",
    "sessao",
    "evento",
)

# Coluna interna criada por `tratar_dados` quando a planilha não traz a coluna de
# palestra: cada exportação do Google Forms é de UMA palestra só, e a lista de
# presença é do evento inteiro. O valor abaixo ("__UNICA__") marca esse caso —
# `listar_palestras` devolve ["__UNICA__"] e a GUI esconde o seletor, já que o
# nome da palestra vem do Bloco C ("Nome da palestra no certificado").
COLUNA_PALESTRA_UNICA = "_palestra"

# Marcador de palestra única dentro de `COLUNA_PALESTRA_UNICA`.
PALESTRA_UNICA = "__UNICA__"

# Candidatas a coluna de confirmação de presença, em ordem de prioridade.
COLUNAS_PRESENCA_CANDIDATAS = (
    "voce assistiu a palestra completa",
    "assistiu a palestra completa",
    "assistiu completa",
    "assumiu a palestra completa",
    "presenca",
    "presente",
    "compareceu",
    "participou",
)

# Palavras-chave usadas como plano B para achar a coluna de presença,
# quando nenhum rótulo candidato casa exatamente.
# As chaves fortes valem o dobro das fracas na pontuação.
CHAVES_PRESENCA_FORTES = ("presenca", "presente")
CHAVES_PRESENCA_FRACAS = ("assistiu", "assumiu", "compareceu", "participou")

# Valores aceitos como resposta positiva na coluna de presença.
RESPOSTAS_PRESENCA = frozenset({"sim", "s", "yes", "y", "true", "1"})

# Partículas que permanecem em minúsculas no meio do nome.
PARTICULAS_NOME = frozenset({"de", "da", "do", "das", "dos", "e"})

# Contrações das partículas acima ("d'" vem de "de"), usadas em sobrenomes.
CONTRACOES_NOME = tuple(
    f"{particula}{apostrofo}"
    for particula in ("d", "da", "do", "das", "dos", "e")
    for apostrofo in ("'", "’", "`")
)

# Colunas do DataFrame devolvido por `resumo_por_palestra`.
COLUNAS_RESUMO = ("palestra", "inscritos", "presentes", "taxa")

# Caracteres usados para separar as partes de um nome composto.
SEPARADORES_NOME = re.compile(r"([\s\-'’`])")

# Colapsam o espaço em branco entre tokens (nomes com digitação irregular).
ESPACOS_IRREGULARES = re.compile(r"\s+")

# Validação simples de e-mail: algo@algo.dominio, sem espaços. Não tenta ser
# completa (RFC 5322); serve para pegar erro de digitação na planilha.
EMAIL_VALIDO = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s.]{2,}$")

# Coluna interna criada por `tratar_dados` com o nome como veio da planilha
# (antes da padronização). O prefixo "__" deixa a coluna fora da busca de
# `localizar_coluna`, para nunca ser confundida com a coluna de nome real.
COLUNA_NOME_ORIGINAL = "__nome_original"

# Prefixo das colunas internas ignoradas por `localizar_coluna`.
PREFIXO_COLUNA_INTERNA = "__"


@dataclass
class Participante:
    """
    Representação de um participante do evento.

    Atributos:
        nome: Nome que será impresso no certificado.
        email: E-mail do participante (pode ser vazio).
        dados_brutos: Dicionário com todas as colunas originais do CSV.
    """

    nome: str
    email: str = ""
    dados_brutos: dict[str, Any] = field(default_factory=dict)
    # Coluna de palestra em `dados_brutos`, quando conhecida (preenchida por
    # `from_row`). None = descobrir pelos rótulos na hora de ler.
    coluna_palestra: str | None = field(default=None, repr=False, compare=False)

    @classmethod
    def from_row(
        cls,
        row: pd.Series,
        colunas: dict[str, str | None] | None = None,
    ) -> "Participante":
        """
        Constrói um `Participante` a partir de uma linha do DataFrame tratado.

        Serve como "view" sobre o DataFrame, mantendo o código do `gerador.py`
        independente do formato do CSV.

        Exemplo de uso dentro de um laço:
            for _, linha in dataframe.iterrows():
                participante = Participante.from_row(linha)

        Args:
            row: Linha do DataFrame. Aceita `pd.Series`, namedtuple devolvido
                por `itertuples()` ou dicionário com `rótulo: valor`.
            colunas: Mapa `{"nome": ..., "email": ..., "palestra": ...}` com os
                nomes reais das colunas. Se None, as colunas são descobertas
                automaticamente pelos rótulos.

        Returns:
            Participante: Instância preenchida com os dados da linha.
        """
        # Normaliza a entrada para uma Series, aceitando também namedtuples.
        if isinstance(row, pd.Series):
            serie = row
        elif hasattr(row, "_asdict"):
            serie = pd.Series(row._asdict())
        else:
            serie = pd.Series(dict(row))

        mapa = colunas or {
            "nome": localizar_coluna(serie.to_frame().T, COLUNAS_NOME_CANDIDATAS),
            "email": localizar_coluna(serie.to_frame().T, COLUNAS_EMAIL_CANDIDATAS),
            "palestra": localizar_coluna(serie.to_frame().T, COLUNAS_PALESTRA_CANDIDATAS),
        }

        nome = _limpar_texto(serie[mapa["nome"]]) if mapa.get("nome") else ""
        email = _limpar_texto(serie[mapa["email"]]) if mapa.get("email") else ""

        return cls(
            nome=nome,
            email=email,
            dados_brutos=serie.to_dict(),
            coluna_palestra=mapa.get("palestra"),
        )

    @property
    def palestra(self) -> str:
        """
        Palestra da linha do participante (string vazia se não houver).

        Lê a coluna de palestra localizada por `localizar_coluna` (a mesma
        regra usada no tratamento da planilha). O marcador `__UNICA__`, que
        `tratar_dados` grava quando a planilha não tem coluna de palestra,
        significa "sem palestra por pessoa" e devolve "": o nome da palestra
        vem então dos dados do evento.
        """
        coluna = self.coluna_palestra
        if coluna is None or coluna not in self.dados_brutos:
            if not self.dados_brutos:
                return ""
            try:
                coluna = localizar_coluna(
                    pd.DataFrame(columns=list(self.dados_brutos)), COLUNAS_PALESTRA_CANDIDATAS
                )
            except ValueError:
                return ""
            if coluna is None:
                return ""

        valor = _limpar_texto(self.dados_brutos.get(coluna))
        return "" if valor == PALESTRA_UNICA else valor

    def __str__(self) -> str:
        return f"{self.nome} <{self.email}>" if self.email else self.nome


# ---------------------------------------------------------------------------
# Helpers internos
# ---------------------------------------------------------------------------
def _sem_acentos(texto: str) -> str:
    """
    Remove os acentos de um texto, preservando as letras acentuadas.

    Args:
        texto: Texto de entrada.

    Returns:
        str: Texto sem diacríticos.
    """
    # A forma "NFD" decompõe "á" em "a" + acento combinante; basta descartar
    # os caracteres da categoria "Mn" (marcas não-espaçantes).
    decomposto = unicodedata.normalize("NFD", texto)
    return "".join(c for c in decomposto if unicodedata.category(c) != "Mn")


def _limpar_texto(valor: Any) -> str:
    """
    Converte qualquer valor em texto, tratando nulos e espaços nas bordas.

    Args:
        valor: Valor vindo do DataFrame.

    Returns:
        str: Texto limpo; string vazia quando o valor é nulo.
    """
    if valor is None:
        return ""

    try:
        if pd.isna(valor):
            return ""
    except (TypeError, ValueError):
        # Valores não escalares (listas, arrays) não são nulos por definição.
        pass

    return str(valor).strip()


def _normalizar(texto: Any) -> str:
    """
    Normaliza um texto ou rótulo para comparação.

    Remove acentos, converte para minúsculas, troca qualquer caractere
    não alfanumérico por espaço e colapsa espaços repetidos.

    Args:
        texto: Texto a normalizar.

    Returns:
        str: Texto normalizado, pronto para comparação.
    """
    base = _sem_acentos(_limpar_texto(texto)).lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", base)).strip()


def _capitalizar_token(token: str) -> str:
    """
    Capitaliza a primeira letra de cada parte de um token composto.

    Preserva os separadores, então "jean-pierre" vira "Jean-Pierre" e
    "o'brien" vira "O'Brien".

    Args:
        token: Trecho de um nome.

    Returns:
        str: Trecho capitalizado.
    """
    partes = SEPARADORES_NOME.split(token)
    saida: list[str] = []

    for indice, parte in enumerate(partes):
        if indice % 2 == 1:
            saida.append(parte)
            continue
        saida.append(parte[:1].upper() + parte[1:].lower() if parte else parte)

    return "".join(saida)


def _eh_particula(token: str) -> bool:
    """
    Indica se um token do nome é uma partícula que deve ficar minúscula.

    Cobre tanto as preposições completas ("da", "dos") quanto suas contrações
    ("d'", "d’"), comuns em nomes como "Maria d'Ávila".

    Args:
        token: Trecho de um nome, ainda sem padronização de caixa.

    Returns:
        bool: True se o token for uma partícula.
    """
    base = _sem_acentos(token).lower()
    return base in PARTICULAS_NOME or base.startswith(CONTRACOES_NOME)


def _particula_minuscula(token: str) -> str:
    """
    Mantém a partícula do token em minúscula e capitaliza o sobrenome.

    Exemplo:
        "D'AVILÁ" -> "d'Avilá"

    Args:
        token: Trecho de um nome, ainda sem padronização de caixa.

    Returns:
        str: Trecho com a partícula em minúscula.
    """
    partes = SEPARADORES_NOME.split(token)
    saida: list[str] = []

    for indice, parte in enumerate(partes):
        if indice % 2 == 1:
            saida.append(parte)
        elif indice == 0:
            saida.append(parte.lower())
        else:
            saida.append(_capitalizar_token(parte))

    return "".join(saida)


def _nome_proprio(nome: str) -> str:
    """
    Padroniza um nome de pessoa com title case, mantendo partículas em minúsculas.

    A primeira e a última palavra sempre são capitalizadas; as palavras do
    meio ficam minúsculas apenas quando forem preposições ("de", "da", "do",
    "dos", "das", "e") ou contrações equivalentes ("d'").

    Exemplos:
        "JOÃO DA SILVA"        -> "João da Silva"
        "maria d'avilá souza"  -> "Maria d'Avilá Souza"
        "PEDRO DOS SANTOS"     -> "Pedro dos Santos"

    Args:
        nome: Nome em qualquer caixa.

    Returns:
        str: Nome padronizado.
    """
    tokens = ESPACOS_IRREGULARES.sub(" ", _limpar_texto(nome)).split()

    if not tokens:
        return ""

    total = len(tokens)
    saida: list[str] = []

    for indice, token in enumerate(tokens):
        # Só considera partícula quando a palavra está no meio do nome.
        eh_particula = 0 < indice < total - 1 and _eh_particula(token)
        saida.append(_particula_minuscula(token) if eh_particula else _capitalizar_token(token))

    return " ".join(saida)


def nome_proprio(nome: str) -> str:
    """
    Versão pública de `_nome_proprio`: "JOÃO DA SILVA" -> "João da Silva".

    Args:
        nome: Nome em qualquer caixa.

    Returns:
        str: Nome padronizado.
    """
    return _nome_proprio(nome)


def nome_sem_padronizar(nome: Any) -> str:
    """Nome como veio, só sem espaços sobrando: "  ana   souza " -> "ana souza"."""
    return ESPACOS_IRREGULARES.sub(" ", _limpar_texto(nome)).strip()


def email_valido(email: Any) -> bool:
    """
    Diz se o e-mail tem o formato básico `usuario@dominio.ext`.

    Args:
        email: Texto do e-mail.

    Returns:
        bool: True quando o formato é aceitável.
    """
    return bool(EMAIL_VALIDO.match(_limpar_texto(email)))


def _decodificar(conteudo: bytes) -> tuple[str, str]:
    """
    Decodifica os bytes do arquivo usando os encodings do Google Forms.

    Args:
        conteudo: Bytes crus do arquivo.

    Returns:
        tuple[str, str]: Tupla `(texto decodificado, encoding utilizado)`.

    Raises:
        UnicodeDecodeError: Se todos os encodings falharem.
    """
    for encoding in ENCODINGS_TENTADOS:
        try:
            return conteudo.decode(encoding), encoding
        except UnicodeDecodeError:
            continue

    raise UnicodeDecodeError(
        ENCODINGS_TENTADOS[-1],
        conteudo,
        0,
        len(conteudo),
        f"Não foi possível decodificar o arquivo com {', '.join(ENCODINGS_TENTADOS)}.",
    )


def _remover_colunas_vazias(dataframe: pd.DataFrame) -> pd.DataFrame:
    """
    Remove colunas cujos valores são todos nulos ou espaços em branco.

    Args:
        dataframe: DataFrame de entrada.

    Returns:
        pd.DataFrame: DataFrame sem as colunas vazias.
    """
    tem_conteudo = dataframe.apply(
        lambda serie: serie.map(_limpar_texto).ne("").any(),
        axis=0,
    )
    return dataframe.loc[:, tem_conteudo]


def _remover_espacos(dataframe: pd.DataFrame) -> pd.DataFrame:
    """
    Aplica `strip` em todas as colunas de texto.

    Args:
        dataframe: DataFrame de entrada.

    Returns:
        pd.DataFrame: DataFrame com as células de texto sem espaços nas bordas.
    """
    resultado = dataframe.copy()

    for coluna in resultado.columns:
        if resultado[coluna].dtype == object:
            resultado[coluna] = resultado[coluna].map(_limpar_texto)

    return resultado


def _remover_duplicatas(
    dataframe: pd.DataFrame,
    coluna_email: str,
    coluna_palestra: str | None,
    coluna_nome: str | None = None,
) -> pd.DataFrame:
    """
    Remove registros repetidos, mantendo a primeira ocorrência.

    A chave de duplicidade é (e-mail, palestra) e, quando `coluna_nome` é
    dada, também o nome (comparado sem acentos nem caixa). Assim só sai a
    MESMA pessoa inscrita duas vezes; duas pessoas diferentes que dividem um
    e-mail (irmãos, um e-mail institucional) ficam as duas, e a tela de
    revisão avisa do e-mail repetido.

    Args:
        dataframe: DataFrame já tratado.
        coluna_email: Nome da coluna de e-mail.
        coluna_palestra: Nome da coluna de palestra, ou None se não existir.
        coluna_nome: Nome da coluna de nome, ou None (comportamento antigo).

    Returns:
        pd.DataFrame: DataFrame sem duplicidades.
    """
    chaves = pd.DataFrame({"email": dataframe[coluna_email].map(_limpar_texto).str.lower()})
    if coluna_palestra:
        chaves["palestra"] = dataframe[coluna_palestra].map(_limpar_texto)
    if coluna_nome:
        chaves["nome"] = dataframe[coluna_nome].map(_normalizar)

    return dataframe.loc[~chaves.duplicated(keep="first").to_numpy()]


def _mascara_presenca(dataframe: pd.DataFrame) -> tuple[pd.Series, str | None]:
    """
    Monta a máscara booleana dos participantes presentes.

    Args:
        dataframe: DataFrame tratado.

    Returns:
        tuple[pd.Series, str | None]: Tupla `(máscara, coluna de presença)`. Se a
        coluna não existir, retorna máscara de True e None.
    """
    coluna = _localizar_presenca(dataframe)

    if coluna is None:
        return pd.Series(True, index=dataframe.index), None

    valores = dataframe[coluna].map(lambda v: _normalizar(v))
    return valores.isin(RESPOSTAS_PRESENCA), coluna


def _localizar_presenca(dataframe: pd.DataFrame) -> str | None:
    """
    Localiza a coluna de presença, com casamento exato e depois por palavra-chave.

    Args:
        dataframe: DataFrame com os registros.

    Returns:
        str | None: Nome da coluna encontrada ou None.
    """
    exata = localizar_coluna(dataframe, COLUNAS_PRESENCA_CANDIDATAS)
    if exata:
        return exata

    melhor_coluna: str | None = None
    melhor_pontuacao = 0

    for coluna in dataframe.columns:
        rotulo = _normalizar(coluna)
        if not rotulo:
            continue

        pontuacao = 2 * sum(chave in rotulo for chave in CHAVES_PRESENCA_FORTES)
        pontuacao += sum(chave in rotulo for chave in CHAVES_PRESENCA_FRACAS)

        if pontuacao > melhor_pontuacao:
            melhor_coluna = coluna
            melhor_pontuacao = pontuacao

    return melhor_coluna


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------
def normalizar_coluna(nome_coluna: Any) -> str:
    """
    Normaliza o rótulo de uma coluna para facilitar comparações.

    Remove acentos e pontuação, converte para minúsculas e colapsa espaços.

    Args:
        nome_coluna: Rótulo original da coluna.

    Returns:
        str: Rótulo normalizado; string vazia se a entrada for nula.
    """
    return _normalizar(nome_coluna)


def localizar_coluna(dataframe: pd.DataFrame, candidatos: Any) -> str | None:
    """
    Encontra a coluna cujo rótulo casa com uma das candidatas.

    Primeiro tenta match exato. Se falhar, tenta match por substring (a candidata
    está contida no rótulo da coluna). Se houver múltiplas colunas casando por
    substring, prefere a de rótulo normalizado mais curto. Se houver empate no
    tamanho, levanta ValueError por ambiguidade.

    Args:
        dataframe: DataFrame carregado do CSV.
        candidatos: Rótulos esperados, em ordem de prioridade.

    Returns:
        str | None: Nome original da coluna encontrada ou None se nenhuma existir.
    """
    if not candidatos:
        return None

    mapa = {
        normalizar_coluna(coluna): coluna
        for coluna in dataframe.columns
        if not str(coluna).startswith(PREFIXO_COLUNA_INTERNA)
    }

    # Match exato
    for candidata in candidatos:
        chave = normalizar_coluna(candidata)
        if chave in mapa:
            return mapa[chave]

    # Fallback: a candidata aparece CONTIDA no rótulo de alguma coluna. Vale
    # notar o resultado, porque o pipeline inteiro consome a coluna_original.
    # Ex.: a candidata "email" acha a coluna "Contato de e-mail".
    for candidata in candidatos:
        chave = normalizar_coluna(candidata)
        if not chave:
            continue

        # Casa por substring, priorizando o rótulo mais curto: menos ruído ao
        # redor da candidata, o que é um sinal melhor de que é a coluna certa.
        casamentos = [
            (len(rotulo), rotulo, original)
            for rotulo, original in mapa.items()
            if chave in rotulo
        ]

        if not casamentos:
            continue

        menor = min(casamentos, key=lambda item: item[0])
        empatados = [item for item in casamentos if item[0] == menor[0]]

        if len(empatados) > 1:
            ambíguas = ", ".join(repr(item[2]) for item in empatados)
            raise ValueError(
                f"Não foi possível decidir qual coluna é '{candidata}'.\n"
                f"Colunas candidatas: {ambíguas}"
            )

        return menor[2]

    return None


def carregar_csv(caminho_csv: str | Path) -> pd.DataFrame:
    """
    Carrega a planilha de participantes exportada do Google Forms.

    Tenta os encodings `utf-8-sig`, `utf-8` e `latin-1`, nessa ordem, e se o
    pandas acusar erro de separador, refaz a leitura usando `sep=";"` —
    caso comum em planilhas exportadas em locale pt-BR.

    Nenhuma limpeza é aplicada aqui: o DataFrame é devolvido como saiu do CSV.

    Args:
        caminho_csv: Caminho do arquivo CSV.

    Returns:
        pd.DataFrame: DataFrame com os registros brutos.

    Raises:
        FileNotFoundError: Se o arquivo não existir.
        ValueError: Se a extensão não for `.csv`, se o arquivo estiver vazio
            ou se não for possível interpretá-lo como CSV.
    """
    caminho = Path(caminho_csv)

    if not caminho.exists():
        raise FileNotFoundError(f"Arquivo CSV não encontrado: {caminho}")

    if caminho.suffix.lower() not in EXTENSOES_CSV:
        raise ValueError(f"Extensão não suportada: {caminho.suffix} (esperado: .csv)")

    conteudo = caminho.read_bytes()

    if not conteudo.strip():
        raise ValueError(f"O arquivo está vazio: {caminho}")

    texto, encoding = _decodificar(conteudo)

    try:
        dataframe = pd.read_csv(io.StringIO(texto))
    except pd.errors.EmptyDataError as erro:
        raise ValueError(f"O arquivo está vazio (apenas cabeçalho ou nada): {caminho}") from erro
    except pd.errors.ParserError:
        # Provável CSV com separador ponto e vírgula: nova tentativa.
        try:
            dataframe = pd.read_csv(io.StringIO(texto), sep=";")
        except pd.errors.EmptyDataError as erro_vazio:
            raise ValueError(f"O arquivo está vazio: {caminho}") from erro_vazio
        except pd.errors.ParserError as erro_sep:
            raise ValueError(
                f"Não foi possível interpretar o CSV: {caminho}\n"
                "O arquivo precisa ser separado por vírgula (,) ou ponto e vírgula (;)."
            ) from erro_sep

    if dataframe.empty:
        raise ValueError(
            f"O arquivo não contém nenhuma linha de dados: {caminho}\n"
            "Confirme se o Google Forms já registrou respostas."
        )

    dataframe.attrs["encoding"] = encoding
    return dataframe


def tratar_dados(
    dataframe: pd.DataFrame,
    padronizar_nomes: bool = True,
    manter_sem_email: bool = False,
) -> pd.DataFrame:
    """
    Limpa e padroniza a planilha antes da geração dos certificados.

    Regras aplicadas, nesta ordem:
        - Remove colunas totalmente vazias.
        - Aplica `strip` nas colunas de texto.
        - Guarda o nome como veio em `__nome_original` (para a revisão).
        - Padroniza nomes com title case, preservando partículas minúsculas
          (só com `padronizar_nomes=True`, o padrão).
        - Normaliza o e-mail para minúsculas.
        - Se a coluna de palestra não existir, cria '_palestra' com '__UNICA__'.
        - Remove linhas sem nome e, salvo `manter_sem_email=True`, sem e-mail.
        - Remove a MESMA pessoa repetida (nome + e-mail + palestra). Pessoas
          diferentes com o mesmo e-mail ficam: quem avisa é a revisão.
          A quantidade removida fica em `resultado.attrs["duplicatas_removidas"]`.

    A filtragem por presença NÃO acontece aqui: esse é o papel de
    `validar_participantes`.

    Planilha SEM coluna de palestra
    ------------------------------
    Cada exportação do Google Forms é de UMA palestra só, e a lista de presença
    é do evento inteiro. Nessas planilhas a coluna de palestra simplesmente não
    existe, e isso NÃO é erro: assume-se que todas as linhas pertencem à mesma
    palestra. Para que o resto do pipeline continue funcionando, `tratar_dados`
    cria a coluna interna `_palestra` preenchida com `__UNICA__`; é esse
    marcador que `listar_palestras` devolve e que a GUI usa para esconder o
    seletor de palestra, já que o nome vem do Bloco C ("Dados do evento").

    Args:
        dataframe: DataFrame retornado por `carregar_csv`.
        padronizar_nomes: Aplica `nome_proprio` à coluna de nome.
        manter_sem_email: Mantém as linhas sem e-mail (a revisão as mostra
            como "sem e-mail" para correção).

    Returns:
        pd.DataFrame: Novo DataFrame tratado.

    Raises:
        KeyError: Se não for possível identificar as colunas de nome ou e-mail.
    """
    if dataframe.empty:
        return dataframe.copy()

    dados_limpos = _remover_espacos(_remover_colunas_vazias(dataframe))

    coluna_nome = localizar_coluna(dados_limpos, COLUNAS_NOME_CANDIDATAS)
    coluna_email = localizar_coluna(dados_limpos, COLUNAS_EMAIL_CANDIDATAS)

    if coluna_email is None:
        # A coluna de e-mail existe, mas ninguém a preencheu: a remoção de
        # colunas vazias a tirou. Ela volta (vazia) para que as pessoas
        # apareçam como "sem e-mail" na revisão, em vez de a planilha inteira
        # ser recusada por "falta a coluna de e-mail".
        try:
            coluna_vazia = localizar_coluna(dataframe, COLUNAS_EMAIL_CANDIDATAS)
        except ValueError:
            coluna_vazia = None
        if coluna_vazia is not None:
            dados_limpos[coluna_vazia] = ""
            coluna_email = coluna_vazia

    disponiveis = ", ".join(str(c) for c in dados_limpos.columns)

    if coluna_nome is None:
        raise KeyError(
            "Não foi possível identificar a coluna de nome.\n"
            f"Colunas encontradas: {disponiveis}\n"
            f"Rótulos aceitos: {', '.join(COLUNAS_NOME_CANDIDATAS)}"
        )

    if coluna_email is None:
        raise KeyError(
            "Não foi possível identificar a coluna de e-mail.\n"
            f"Colunas encontradas: {disponiveis}\n"
            f"Rótulos aceitos: {', '.join(COLUNAS_EMAIL_CANDIDATAS)}"
        )

    coluna_palestra = localizar_coluna(dados_limpos, COLUNAS_PALESTRA_CANDIDATAS)
    if coluna_palestra is None:
        dados_limpos[COLUNA_PALESTRA_UNICA] = PALESTRA_UNICA
        coluna_palestra = COLUNA_PALESTRA_UNICA

    dados_limpos[COLUNA_NOME_ORIGINAL] = dados_limpos[coluna_nome].map(nome_sem_padronizar)
    padronizar = _nome_proprio if padronizar_nomes else nome_sem_padronizar
    dados_limpos[coluna_nome] = dados_limpos[coluna_nome].map(padronizar)
    dados_limpos[coluna_email] = dados_limpos[coluna_email].map(_limpar_texto).str.lower()

    # Descarta registros sem identificação suficiente para emitir o certificado.
    tem_identificacao = dados_limpos[coluna_nome].ne("")
    if not manter_sem_email:
        tem_identificacao &= dados_limpos[coluna_email].ne("")
    dados_limpos = dados_limpos.loc[tem_identificacao]

    antes = len(dados_limpos)
    dados_limpos = _remover_duplicatas(dados_limpos, coluna_email, coluna_palestra, coluna_nome)
    removidas = antes - len(dados_limpos)

    resultado = dados_limpos.reset_index(drop=True)
    resultado.attrs["duplicatas_removidas"] = removidas
    return resultado


def validar_participantes(
    dataframe: pd.DataFrame,
    apenas_completos: bool = True,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """
    Filtra os participantes pela confirmação de presença e monta as estatísticas.

    Valores aceitos como "presente": sim, s, yes, y, true, 1 — sem diferenciar
    maiúsculas/minúsculas e com ou sem acento.

    Planilha SEM coluna de presença
    ------------------------------
    Cada exportação do Google Forms é de UMA palestra só, e a lista de presença
    é do evento inteiro: é comum a planilha não trazer a pergunta de presença.
    Nesse caso nada é filtrado. Com `apenas_completos=True` o aviso vai para
    stderr e o DataFrame inteiro é devolvido; com `apenas_completos=False` o
    comportamento é o de sempre (nenhum filtro, nenhum aviso).

    Planilha SEM coluna de palestra
    ------------------------------
    Não é problema aqui: `tratar_dados` já tinha criado a coluna interna
    `_palestra` com o valor `__UNICA__`, que esta função apenas carrega.

    Args:
        dataframe: DataFrame tratado por `tratar_dados`.
        apenas_completos: Se True, devolve apenas quem assistiu à palestra
            completa; se False, devolve todos os inscritos.

    Returns:
        tuple[pd.DataFrame, dict[str, Any]]: Tupla com o DataFrame filtrado e um
        dicionário `{"inscritos": N, "presentes": M, "taxa_presenca": %}`.
    """
    mascara, coluna_presenca = _mascara_presenca(dataframe)

    inscritos = int(len(dataframe))
    presentes = int(mascara.sum())
    taxa = round(presentes / inscritos * 100, 1) if inscritos else 0.0

    estatisticas: dict[str, Any] = {
        "inscritos": inscritos,
        "presentes": presentes,
        "taxa_presenca": taxa,
    }

    if coluna_presenca is None:
        # Sem pergunta de presença na planilha: todo mundo conta como presente.
        if apenas_completos:
            print(
                "AVISO: Coluna de presença ausente — tratando todos como presentes",
                file=sys.stderr,
            )
        return dataframe, estatisticas

    filtrado = dataframe.loc[mascara].reset_index(drop=True) if apenas_completos else dataframe

    return filtrado, estatisticas


def listar_palestras(dataframe: pd.DataFrame) -> list[str]:
    """
    Lista as palestras presentes na planilha, sem repetições e em ordem alfabética.

    Planilha SEM coluna de palestra: como cada exportação do Google Forms é de
    UMA palestra só, `tratar_dados` marca a coluna interna `_palestra` com
    `__UNICA__` e esta função devolve `["__UNICA__"]`. A GUI usa esse valor
    para esconder o seletor: o nome vem do Bloco C ("Dados do evento").

    Se o DataFrame não tiver coluna de palestra nem a coluna interna, devolve
    uma lista vazia.

    Args:
        dataframe: DataFrame tratado por `tratar_dados`.

    Returns:
        list[str]: Nomes das palestras.
    """
    coluna = localizar_coluna(dataframe, COLUNAS_PALESTRA_CANDIDATAS)

    if coluna is None:
        if COLUNA_PALESTRA_UNICA in dataframe.columns:
            coluna = COLUNA_PALESTRA_UNICA
        else:
            return []

    valores = dataframe[coluna].map(_limpar_texto)
    unicos = sorted({valor for valor in valores if valor})

    return unicos


def tem_coluna_presenca(dataframe: pd.DataFrame) -> bool:
    """
    Informa se a planilha tem a pergunta de presença.

    Usado pela GUI para desabilitar a caixa "apenas quem assistiu completo":
    quando a coluna não existe, o filtro não tem o que aplicar.

    Args:
        dataframe: DataFrame tratado por `tratar_dados`.

    Returns:
        bool: True se existe uma coluna de presença reconhecível.
    """
    return _localizar_presenca(dataframe) is not None


def resumo_por_palestra(dataframe: pd.DataFrame) -> pd.DataFrame:
    """
    Monta um resumo com inscritos, presentes e taxa de presença por palestra.

    O resultado vem ordenado por taxa de presença (maior primeiro) e, em caso
    de empate, pela quantidade de inscritos.

    Planilha SEM coluna de palestra: todas as linhas caem em `_palestra` com o
    valor `__UNICA__`, então o resumo tem uma única linha. Planilha sem coluna
    de presença: a taxa sai 100% para todos, já que todo mundo conta como
    presente.

    Args:
        dataframe: DataFrame tratado por `tratar_dados`.

    Returns:
        pd.DataFrame: DataFrame com as colunas `palestra`, `inscritos`,
        `presentes` e `taxa`.

    """
    mascara, _coluna = _mascara_presenca(dataframe)

    base = dataframe.copy()
    base["_presente"] = mascara.to_numpy()

    coluna_palestra = localizar_coluna(base, COLUNAS_PALESTRA_CANDIDATAS)
    if coluna_palestra is None:
        if COLUNA_PALESTRA_UNICA in base.columns:
            coluna_palestra = COLUNA_PALESTRA_UNICA
        else:
            base[COLUNA_PALESTRA_UNICA] = ""
            coluna_palestra = COLUNA_PALESTRA_UNICA

    base[coluna_palestra] = base[coluna_palestra].map(_limpar_texto)

    agrupado = (
        base.groupby(coluna_palestra, dropna=False)["_presente"]
        .agg(inscritos="size", presentes="sum")
        .reset_index()
        .rename(columns={coluna_palestra: "palestra"})
    )

    # Rótulo usado quando o CSV não informa a palestra.
    agrupado["palestra"] = agrupado["palestra"].replace("", "(não informada)")
    agrupado["presentes"] = agrupado["presentes"].astype(int)
    agrupado["taxa"] = (agrupado["presentes"] / agrupado["inscritos"] * 100).round(1)

    agrupado = agrupado.sort_values(
        by=["taxa", "inscritos"],
        ascending=[False, False],
        ignore_index=True,
    )

    return agrupado[list(COLUNAS_RESUMO)]
