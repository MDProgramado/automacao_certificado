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

        return cls(nome=nome, email=email, dados_brutos=serie.to_dict())

    @property
    def palestra(self) -> str:
        """Palestra informada pelo participante (string vazia se não houver)."""
        for chave in COLUNAS_PALESTRA_CANDIDATAS:
            for valor in self.dados_brutos.values():
                if isinstance(valor, str) and _normalizar(valor) == chave:
                    return valor.strip()
        return ""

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
) -> pd.DataFrame:
    """
    Remove registros repetidos, mantendo a primeira ocorrência.

    A chave de duplicidade é o par (e-mail, palestra), para que a mesma pessoa
    possa receber certificados de palestras diferentes.

    Args:
        dataframe: DataFrame já tratado.
        coluna_email: Nome da coluna de e-mail.
        coluna_palestra: Nome da coluna de palestra, ou None se não existir.

    Returns:
        pd.DataFrame: DataFrame sem duplicidades.
    """
    chaves = [coluna_email]
    if coluna_palestra:
        chaves.append(coluna_palestra)

    return dataframe.loc[~dataframe.duplicated(subset=chaves, keep="first")]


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

    mapa = {normalizar_coluna(coluna): coluna for coluna in dataframe.columns}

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
    pandas accusing erro de separador, refaz a leitura usando `sep=";"` —
    caso comum emстеplanilhas exportadas em locale pt-BR.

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
    except pd.errors.ParserError as erro:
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


def tratar_dados(dataframe: pd.DataFrame) -> pd.DataFrame:
    """
    Limpa e padroniza a planilha antes da geração dos certificados.

    Regras aplicadas, nesta ordem:
        - Remove colunas totalmente vazias.
        - Aplica `strip` nas colunas de texto.
        - Padroniza nomes com title case, preservando partículas minúsculas.
        - Normaliza o e-mail para minúsculas.
        - Se a coluna de palestra não existir, cria '_palestra' com '__UNICA__'.
        - Remove linhas sem nome ou sem e-mail.
        - Remove duplicidades por (e-mail, palestra), mantendo a primeira.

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

    dados_limpos[coluna_nome] = dados_limpos[coluna_nome].map(_nome_proprio)
    dados_limpos[coluna_email] = dados_limpos[coluna_email].map(_limpar_texto).str.lower()

    # Descarta registros sem identificação suficiente para emitir o certificado.
    tem_identificacao = dados_limpos[coluna_nome].ne("") & dados_limpos[coluna_email].ne("")
    dados_limpos = dados_limpos.loc[tem_identificacao]

    dados_limpos = _remover_duplicatas(dados_limpos, coluna_email, coluna_palestra)

    return dados_limpos.reset_index(drop=True)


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


# ---------------------------------------------------------------------------
# Teste manual
# ---------------------------------------------------------------------------
def _csv_de_teste() -> str:
    """
    Monta um CSV fictício com os casos-limite que importam para o tratamento.

    Cobre: nome com acento e preposição, duplicata por (e-mail, palestra),
    linha sem e-mail, respostas de presença "Sim"/"NÃO"/"s"/"True"/"1",
    coluna totalmente vazia e BOM UTF-8 no início do arquivo.

    Returns:
        str: Conteúdo CSV com BOM.
    """
    conteudo = io.StringIO()
    conteudo.write(
        "\ufeff"
        "Nome completo;E-mail;Palestra;Você assistiu a palestra completa?;Observações\n"
        "JOÃO DA SILVA;Joao.Silva@Email.COM;Palestra A;Sim;\n"
        "maria de souza;Maria@Email.com;Palestra A;s;chegou 10 min atrasado, saiu antes\n"
        "ANA;   ;Palestra A;Sim;\n"
        "joao da silva;joao.silva@email.com;Palestra A;Sim;\n"
        "PEDRO DOS SANTOS;pedro@email.com;Palestra B;NÃO;\n"
        "célia de almeida;celia@email.com;Palestra B;True;\n"
        "  José  da  Costa  ;JOSE@EMAIL.COM;Palestra B;1;\n"
        "jean-pierre d'avilá;jean@email.com;Palestra B;Sim;\n"
    )
    return conteudo.getvalue()

def _csv_de_teste_sem_colunas() -> str:
    """
    CSV fictício no formato das exportações reais do Google Forms.

    Cada exportação é de UMA palestra só, e a lista de presença é do evento
    inteiro: por isso não há coluna de palestra nem de presença. O e-mail vem
    como "Contato de e-mail (Obrigatório)", que só casa com a candidata "e-mail"
    por substring — é o caso que exercita o fallback de `localizar_coluna`.

    Returns:
        str: Conteúdo CSV com BOM.
    """
    conteudo = io.StringIO()
    conteudo.write(
        "\ufeff"
        "Carimbo de data/hora,Nome Completo do Participante,Contato de e-mail (Obrigatório)\n"
        "12/08/2026 19:00:00,ALICE DA SILVA,alice@email.com\n"
        "12/08/2026 19:05:00,beto Costa,Beto@Email.COM\n"
        "12/08/2026 19:10:00,joão de souza,joao@email.com\n"
    )
    return conteudo.getvalue()


def _main_de_teste() -> None:
    """Executa o fluxo completo (carregar -> tratar -> validar) em memória."""
    # Evita acentos quebrados no console do Windows, que costuma usar cp1252.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    caminho = Path(__file__).resolve().parent.parent / "saida" / "_teste.csv"
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(_csv_de_teste().encode("utf-8"))

    try:
        bruto = carregar_csv(caminho)
        print("=" * 70)
        print(f"1) carregar_csv  -> encoding={bruto.attrs.get('encoding')}  shape={bruto.shape}")
        print(f"   colunas brutas: {list(bruto.columns)}")

        tratado = tratar_dados(bruto)
        print("-" * 70)
        print(f"2) tratar_dados  -> shape={tratado.shape}")
        print(f"   colunas após tratamento: {list(tratado.columns)}")

        coluna_nome = localizar_coluna(tratado, COLUNAS_NOME_CANDIDATAS)
        coluna_email = localizar_coluna(tratado, COLUNAS_EMAIL_CANDIDATAS)
        coluna_palestra = localizar_coluna(tratado, COLUNAS_PALESTRA_CANDIDATAS)
        print(f"   nome={coluna_nome!r}  email={coluna_email!r}  palestra={coluna_palestra!r}")

        presentes, estatisticas = validar_participantes(tratado, apenas_completos=True)
        print("-" * 70)
        print(f"3) validar_participantes (apenas_completos=True) -> shape={presentes.shape}")
        print(f"   estatísticas: {estatisticas}")

        todos, _ = validar_participantes(tratado, apenas_completos=False)
        print(f"   todos os inscritos: shape={todos.shape}")

        print("-" * 70)
        print(f"4) palestras: {listar_palestras(tratado)}")
        print("   resumo por palestra:")
        print(resumo_por_palestra(tratado).to_string(index=False))

        print("-" * 70)
        print("5) três primeiras linhas:")
        print(presentes.head(3).to_string(index=False))

        print("-" * 70)
        print("6) dataclass Participante:")
        for _, linha in presentes.head(3).iterrows():
            print(f"   - {Participante.from_row(linha)}")

        print("=" * 70)
        _testar_planilha_de_palestra_unica()
        print("=" * 70)
    finally:
        caminho.unlink(missing_ok=True)


def _testar_planilha_de_palestra_unica() -> None:
    """
    Confere o caminho de uma planilha sem coluna de palestra e sem presença.

    É o formato real de uma exportação do Google Forms: uma palestra só, e a
    lista de presença é do evento inteiro (portanto não vem junto). O e-mail
    aparece como "Contato de e-mail (Obrigatório)", que só é encontrado pelo
    fallback por substring de `localizar_coluna`.

    O que precisa valer ao final:
        - carregar_csv -> tratar_dados -> validar_participantes não levanta erro;
        - o e-mail foi localizado pelo rótulo longo, e normalizado;
        - todos os participantes são tratados como presentes;
        - a coluna interna "_palestra" vale "__UNICA__" em todas as linhas;
        - listar_palestras devolve ["__UNICA__"] e o resumo sai em uma linha.

    Raises:
        AssertionError: Se qualquer uma dessas condições não for satisfeita.
    """
    caminho = Path(__file__).resolve().parent.parent / "saida" / "_teste_sem_colunas.csv"
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(_csv_de_teste_sem_colunas().encode("utf-8"))

    try:
        bruto = carregar_csv(caminho)
        tratado = tratar_dados(bruto)
        presentes, estatisticas = validar_participantes(tratado, apenas_completos=True)
    finally:
        caminho.unlink(missing_ok=True)

    print(f"   bruto={bruto.shape}  tratado={tratado.shape}  presentes={presentes.shape}")
    print(f"   colunas: {list(tratado.columns)}")

    # O e-mail só casa por substring, e a coluna precisa ser a do formulário.
    coluna_email = localizar_coluna(tratado, COLUNAS_EMAIL_CANDIDATAS)
    assert coluna_email == "Contato de e-mail (Obrigatório)", coluna_email
    assert tratado[coluna_email].str.fullmatch(r"[^@\s]+@[^@\s]+").all()

    # Sem coluna de palestra: a interna existe e vale "__UNICA__" em toda linha.
    assert COLUNA_PALESTRA_UNICA in tratado.columns, list(tratado.columns)
    assert set(tratado[COLUNA_PALESTRA_UNICA]) == {PALESTRA_UNICA}, tratado[
        COLUNA_PALESTRA_UNICA
    ].tolist()

    # Sem coluna de presença: ninguém é descartado.
    assert _localizar_presenca(tratado) is None
    assert len(presentes) == len(tratado) == 3
    assert estatisticas == {"inscritos": 3, "presentes": 3, "taxa_presenca": 100.0}, (
        estatisticas
    )

    # A GUI reconhece o marcador e esconde o seletor de palestra.
    assert listar_palestras(tratado) == [PALESTRA_UNICA], listar_palestras(tratado)

    resumo = resumo_por_palestra(tratado)
    assert len(resumo) == 1, resumo
    assert resumo.loc[0, "palestra"] == PALESTRA_UNICA, resumo
    assert resumo.loc[0, "presentes"] == resumo.loc[0, "inscritos"] == 3, resumo

    print(f"   estatísticas: {estatisticas}")
    print(f"   {COLUNA_PALESTRA_UNICA} = {PALESTRA_UNICA!r} em todas as linhas")
    print(f"   palestras: {listar_palestras(tratado)}")
    print("   resumo por palestra:")
    print(resumo.to_string(index=False))
    print("   OK: planilha sem coluna de palestra e sem presença tratada.")


if __name__ == "__main__":
    _main_de_teste()
