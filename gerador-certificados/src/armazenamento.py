"""
armazenamento.py
Centraliza TODOS os caminhos graváveis do gerador de certificados.

Por que este módulo existe
--------------------------
    O programa vai ser distribuído como `.exe` (PyInstaller). A pasta de
    instalação é somente-leitura, e o que fica ao lado do executável é
    extraído para uma pasta temporária a cada execução. Nada pode ser lido
    de lá nem escrito lá: um modelo importado sumiria no próximo start.

    A solução é a **pasta de dados do usuário**, que é gravável e persiste
    entre execuções:

        Windows  %APPDATA%/GeradorCertificados/
        macOS    ~/Library/Application Support/GeradorCertificados/
        Linux    ~/.config/GeradorCertificados/  (ou $XDG_CONFIG_HOME)

        Fallback (sem variável de ambiente): ~/.gerador_certificados

    Todo o conteúdo gravável passa por aqui:

        modelos/         PDFs e JSONs de metadados dos modelos
        saida/           certificados gerados
        fontes/          fontes TrueType/OpenType importadas pelo usuário
        assinaturas/     imagem da assinatura da coordenadora
    config_evento.json    dados do evento (Bloco C)
    recentes.json    último arquivo escolhido para cada tipo
    bem_vindo_mostrado.json   marcador da janela de boas-vindas (gravado
                             pela interface, lido na primeira execução)

Migração do modo antigo
-----------------------
    Quem usava o projeto em modo de desenvolvimento tinha tudo em
    `<projeto>/templates/` e `<projeto>/saida/`. Na primeira execução, o que
    estiver em `templates/` é copiado para a pasta de dados e a pasta original
    é **renomeada** para `templates_backup_migrado/` — nada é apagado. O
    operador confere a cópia e apaga o backup quando quiser.

Exemplo
-------
    from src import armazenamento

    pasta = armazenamento.obter_pasta_modelos()
    print(pasta / "evento_2026.pdf")
    print(armazenamento.obter_pasta_saida_padrao())
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------

# Nome da pasta de dados, o mesmo em todos os sistemas operacionais.
NOME_APLICACAO = "GeradorCertificados"

# Subpastas criadas dentro da pasta de dados.
SUBPASTA_MODELOS = "modelos"
SUBPASTA_SAIDA = "saida"
SUBPASTA_FONTES = "fontes"
SUBPASTA_ASSINATURAS = "assinaturas"

# Todas as subpastas garantidas por `obter_pasta_dados`.
SUBPASTAS_DADOS = (SUBPASTA_MODELOS, SUBPASTA_SAIDA, SUBPASTA_FONTES, SUBPASTA_ASSINATURAS)

# Arquivos gravados diretamente na pasta de dados.
ARQUIVO_CONFIG_EVENTO = "config_evento.json"
ARQUIVO_RECENTES = "recentes.json"

# Pasta usada quando o sistema não informa onde fica a pasta de dados.
PASTA_FALLBACK = ".gerador_certificados"

# Pasta de modelos do modo antigo (dev) e o nome que ela recebe depois da
# migração. O sufixo "backup" deixa claro que nada foi apagado.
PASTA_MODELOS_PROJETO = "templates"
PASTA_MODELOS_BACKUP = "templates_backup_migrado"

# Extensões copiadas na migração: o PDF do modelo e o JSON de metadados.
EXTENSOES_MODELO = (".pdf",)
EXTENSOES_METADADOS = (".json",)

# Subpasta de fontes do modo antigo, migrada para `fontes/` na pasta de dados.
SUBPASTA_FONTES_PROJETO = "fontes"


# ---------------------------------------------------------------------------
# Helpers internos
# ---------------------------------------------------------------------------
def _log(mensagem: str) -> None:
    """
    Escreve uma mensagem de diagnóstico em stderr.

    stderr e não stdout porque a interface é gráfica: o console é o único
    lugar onde o operador consegue ver o que o programa fez sozinho, como a
    migração da pasta de modelos.

    Args:
        mensagem: Texto a exibir, sem prefixo.
    """
    print(f"[armazenamento] {mensagem}", file=sys.stderr)


def _raiz_do_projeto() -> Path:
    """
    Retorna a raiz do projeto (a pasta que contém `src/`).

    Usada apenas para encontrar o `templates/` antigo e o
    `config_evento.json` antigo. Num `.exe` empacotado esse caminho aponta
    para a pasta temporária de extração, onde nenhum dos dois existe — e por
    isso a migração simplesmente não acontece.

    Returns:
        Path: Caminho absoluto da raiz do projeto.
    """
    return Path(__file__).resolve().parent.parent


def _raiz_dos_dados() -> Path:
    """
    Calcula a pasta de dados do usuário para o sistema operacional atual.

    Não cria nada: a criação é responsabilidade de `obter_pasta_dados`.

    Returns:
        Path: Caminho da pasta de dados, ainda talvez inexistente.
    """
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        if base:
            return Path(base) / NOME_APLICACAO
    elif sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / NOME_APLICACAO
    else:
        base = os.environ.get("XDG_CONFIG_HOME")
        if base:
            return Path(base) / NOME_APLICACAO
        return Path.home() / ".config" / NOME_APLICACAO

    # Sem variável de ambiente (ou com uma vazia): a pasta do usuário serve.
    return Path.home() / PASTA_FALLBACK


def _copiar_modelos_do_projeto(destino: Path) -> int:
    """
    Copia os modelos e metadados de `templates/` do projeto para `destino`.

    Só entram arquivos no nível de cima da pasta, com extensão de PDF ou de
    JSON. A subpasta `fontes/`, se existir, é copiada inteira para a pasta de
    fontes — é o que segura a fonte do rodapé de quem já usava o EQD.

    A pasta de origem não é apagada em momento algum: a renomeação para
    `templates_backup_migrado/` acontece em `_migrar_modelos_do_projeto()`.

    Args:
        destino: Pasta de modelos da pasta de dados do usuário.

    Returns:
        int: Quantidade de arquivos copiados.
    """
    origem = _raiz_do_projeto() / PASTA_MODELOS_PROJETO
    copiados = 0

    try:
        itens = sorted(origem.iterdir(), key=lambda item: item.name.lower())
    except OSError as erro:
        _log(f"não foi possível ler '{origem}': {erro}")
        return 0

    for item in itens:
        if not item.is_file():
            continue
        if item.suffix.lower() not in EXTENSOES_MODELO + EXTENSOES_METADADOS:
            continue

        alvo = destino / item.name
        try:
            shutil.copy2(item, alvo)
        except OSError as erro:
            _log(f"não foi possível copiar '{item.name}': {erro}")
            continue

        copiados += 1
        _log(f"modelo migrado: {item.name} -> {alvo}")

    return copiados


def _migrar_fontes_do_projeto(destino: Path) -> None:
    """
    Copia a pasta `templates/fontes/` do projeto para a pasta de fontes.

    Não renomeia nada: as fontes são procuradas pelo nome em várias pastas, e
    uma pasta vazia de backup só poluiria a raiz do projeto.

    Args:
        destino: Pasta de fontes da pasta de dados do usuário.
    """
    origem = _raiz_do_projeto() / PASTA_MODELOS_PROJETO / SUBPASTA_FONTES_PROJETO
    if not origem.is_dir():
        return

    try:
        shutil.copytree(origem, destino, dirs_exist_ok=True)
    except OSError as erro:
        _log(f"não foi possível copiar as fontes de '{origem}': {erro}")
        return

    _log(f"fontes migradas: {origem} -> {destino}")


def _migrar_modelos_do_projeto() -> None:
    """
    Move os modelos do modo antigo para a pasta de dados do usuário.

    Roda na primeira execução (na prática, na primeira vez que alguém pede a
    pasta de modelos). Nada é apagado: `templates/` é renomeada para
    `templates_backup_migrado/`, e é essa pasta renomeada que impede a
    migração de rodar de novo.

    Falhas de cópia ou de renomeação são registradas em stderr e não
    interrompem o programa: sem modelos o operador ainda consegue importar
    um PDF pela interface.
    """
    origem = _raiz_do_projeto() / PASTA_MODELOS_PROJETO
    backup = _raiz_do_projeto() / PASTA_MODELOS_BACKUP

    if not origem.is_dir():
        return

    # Já migrado: a pasta de backup é a marca de que isso aconteceu uma vez.
    if backup.exists():
        return

    try:
        tem_modelo = any(
            item.is_file() and item.suffix.lower() in EXTENSOES_MODELO
            for item in origem.iterdir()
        )
    except OSError as erro:
        _log(f"não foi possível ler '{origem}': {erro}")
        return

    if not tem_modelo:
        return

    # `obter_pasta_dados()` e não `obter_pasta_modelos()`: esta função é
    # chamada DE dentro dela, e a pasta já foi criada ali.
    pasta_modelos = obter_pasta_dados() / SUBPASTA_MODELOS
    pasta_fontes = obter_pasta_fontes()
    copiados = _copiar_modelos_do_projeto(pasta_modelos)
    _migrar_fontes_do_projeto(pasta_fontes)

    if copiados == 0:
        _log(f"nenhum modelo copiado de '{origem}'; nada foi renomeado.")
        return

    try:
        origem.rename(backup)
    except OSError as erro:
        _log(
            f"modelos copiados para '{pasta_modelos}', mas '{origem}' não pôde ser "
            f"renomeada para '{backup.name}': {erro}"
        )
        return

    _log(
        f"{copiados} arquivo(s) migrado(s) de '{origem}' para '{pasta_modelos}'.\n"
        f"A pasta original foi preservada em '{backup}' — "
        f"confira a cópia e apague o backup quando quiser."
    )


def _ler_recentes() -> dict[str, str]:
    """
    Lê o registro de caminhos recentes.

    Um arquivo corrompido ou ilegível devolve um dicionário vazio em vez de
    levantar erro: esquecer onde o operador escolheu o CSV da última vez é
    um incômodo, não um defeito.

    Returns:
        dict[str, str]: Mapa `tipo -> caminho`, vazio se não houver registro.
    """
    caminho = _raiz_dos_dados() / ARQUIVO_RECENTES

    try:
        with caminho.open("r", encoding="utf-8") as arquivo:
            dados = json.load(arquivo)
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as erro:
        _log(f"'{caminho}' ilegível ({erro}); começando do zero.")
        return {}

    if not isinstance(dados, dict):
        return {}

    return {str(chave): str(valor) for chave, valor in dados.items() if valor}


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------
def obter_pasta_dados() -> Path:
    """
    Retorna a pasta de dados do usuário, criando-a se necessário.

    Cria também as subpastas `modelos/`, `saida/`, `fontes/` e
    `assinaturas/`, para que qualquer chamador possa gravar nelas sem
    precisar de `mkdir` próprio.

    Returns:
        Path: Caminho absoluto da pasta de dados.

    Raises:
        OSError: Se o sistema não permitir criar a pasta (permissão, disco).
    """
    pasta = _raiz_dos_dados()
    pasta.mkdir(parents=True, exist_ok=True)

    for nome in SUBPASTAS_DADOS:
        (pasta / nome).mkdir(parents=True, exist_ok=True)

    return pasta


def obter_pasta_modelos() -> Path:
    """
    Retorna a pasta de modelos do usuário, migrando a pasta antiga se preciso.

    Este é o lugar onde os PDFs dos certificados e seus JSONs de metadados
    vivem. Na primeira execução depois da mudança para a pasta de dados, o
    conteúdo de `templates/` do projeto é copiado para cá — ver
    `_migrar_modelos_do_projeto()`.

    Returns:
        Path: Caminho absoluto da pasta de modelos, já criada.

    Raises:
        OSError: Se a pasta não puder ser criada.
    """
    pasta = obter_pasta_dados() / SUBPASTA_MODELOS
    pasta.mkdir(parents=True, exist_ok=True)
    _migrar_modelos_do_projeto()
    return pasta


def obter_pasta_saida_padrao() -> Path:
    """
    Retorna a pasta padrão de certificados gerados, criando-a se necessário.

    Substitui a pasta `saida/` que ficava na raiz do projeto, e é a pasta que
    o botão "Abrir pasta de saída" mostra ao operador.

    Returns:
        Path: Caminho absoluto da pasta de saída.

    Raises:
        OSError: Se a pasta não puder ser criada.
    """
    pasta = obter_pasta_dados() / SUBPASTA_SAIDA
    pasta.mkdir(parents=True, exist_ok=True)
    return pasta


def obter_caminho_config_evento() -> Path:
    """
    Retorna o caminho do arquivo com os dados do evento (Bloco C).

    Fica dentro da pasta de dados porque é informação do operador, não do
    programa: um `.exe` reinstalado ou movido de pasta não pode perder os
    dados de uma palestra já cadastrada.

    Returns:
        Path: Caminho absoluto de `config_evento.json`. O arquivo em si pode
        não existir ainda — quem chama decide se cria.
    """
    return obter_pasta_dados() / ARQUIVO_CONFIG_EVENTO


def obter_pasta_fontes() -> Path:
    """
    Retorna a pasta de fontes customizadas, criando-a se necessário.

    É onde o operador copia `.ttf`, `.otf` e `.ttc` para que um nome lógico
    no JSON do modelo ("arial", por exemplo) resolva para um arquivo.

    Returns:
        Path: Caminho absoluto da pasta de fontes.

    Raises:
        OSError: Se a pasta não puder ser criada.
    """
    pasta = obter_pasta_dados() / SUBPASTA_FONTES
    pasta.mkdir(parents=True, exist_ok=True)
    return pasta


def obter_pasta_assinaturas() -> Path:
    """
    Retorna a pasta de assinaturas, criando-a se necessário.

    Reservada para a imagem da assinatura da coordenadora, que será usada na
    segunda etapa. A pasta já é criada aqui para que a interface possa gravar
    nela sem conhecer as regras de pasta.

    Returns:
        Path: Caminho absoluto da pasta de assinaturas.

    Raises:
        OSError: Se a pasta não puder ser criada.
    """
    pasta = obter_pasta_dados() / SUBPASTA_ASSINATURAS
    pasta.mkdir(parents=True, exist_ok=True)
    return pasta


def garantir_modelo_exemplo() -> Path | None:
    """
    Cria o modelo de exemplo quando a pasta de modelos está vazia.

    É o que faz a primeira execução sair do zero: sem nenhum PDF de
    certificado não há prévia nem geração. A criação só acontece quando a
    pasta não tem NENHUM arquivo visível — arquivos ocultos (prefixo `.`
    ou `_`, como os temporários do teste) não contam. Um modelo real já
    importado jamais é sobrescrito: o exemplo é para o primeiro uso, não
    para consertar o que o operador escolheu.

    Qualquer falha é registrada em stderr e devolve None: um exemplo
    perdido não pode impedir o programa de abrir — o operador ainda pode
    importar um PDF pelo botão "Importar modelo...".

    Returns:
        Path | None: O JSON do exemplo criado, ou None quando já havia
        modelos visíveis ou quando a criação falhou.
    """
    try:
        pasta = obter_pasta_modelos()
        if any(not item.name.startswith((".", "_")) for item in pasta.iterdir()):
            return None

        # Import tardio: `src.exemplo` importa o PyMuPDF, e quem só quer
        # saber se a pasta está vazia não precisa carregar a biblioteca.
        from . import exemplo

        destino_pdf = pasta / exemplo.NOME_PDF_EXEMPLO
        destino_json = pasta / exemplo.NOME_JSON_EXEMPLO
        exemplo.criar_modelo_exemplo(destino_pdf, destino_json)
        _log(f"modelo de exemplo criado: {destino_pdf}")
        return destino_json
    except Exception as erro:  # noqa: BLE001 - falha aqui não derruba o start
        _log(f"não foi possível criar o modelo de exemplo: {erro}")
        return None


def registrar_caminho_recente(tipo: str, caminho: str | Path) -> None:
    """
    Guarda o último caminho escolhido para um tipo de arquivo.

    A ideia é simples: o diálogo de arquivos abre na pasta onde o operador
    trabalhou da última vez, e não na raiz do computador. Como isso é
    conforto, não correção, uma falha de gravação é registrada e engolida.

    Args:
        tipo: Identificador do uso ("csv", "modelo", "assinatura").
        caminho: Caminho escolhido.
    """
    chave = str(tipo).strip().lower()
    if not chave:
        return

    recentes = _ler_recentes()
    recentes[chave] = str(caminho)

    destino = obter_pasta_dados() / ARQUIVO_RECENTES
    try:
        with destino.open("w", encoding="utf-8", newline="\n") as arquivo:
            json.dump(recentes, arquivo, indent=2, ensure_ascii=False)
            arquivo.write("\n")
    except OSError as erro:
        _log(f"não foi possível gravar '{destino}': {erro}")


def obter_caminho_recente(tipo: str) -> Path | None:
    """
    Devolve o último caminho registrado para um tipo de arquivo.

    Args:
        tipo: Identificador do uso ("csv", "modelo", "assinatura").

    Returns:
        Path | None: O caminho registrado, ou None quando nunca foi escolhido
        um arquivo desse tipo (ou o registro está ilegível).
    """
    chave = str(tipo).strip().lower()
    if not chave:
        return None

    valor = _ler_recentes().get(chave)
    return Path(valor) if valor else None


def obter_pasta_dados_compativel() -> Path:
    """
    Retorna a pasta de dados pelo caminho previsto para o modo "portátil".

    Hoje é a mesma pasta de `obter_pasta_dados()`: a diferença é que, no
    futuro, esta função poderá devolver uma pasta ao lado do executável
    quando o usuário pedir um modo portátil (nada gravado em `%APPDATA%`).

    Existe como ponto de amarração para essa mudança — o resto do programa
    chama esta função, e não `obter_pasta_dados()`.

    Returns:
        Path: Caminho absoluto da pasta de dados do modo compatível.

    Raises:
        OSError: Se a pasta não puder ser criada.
    """
    return obter_pasta_dados()


def importar_config_evento_do_projeto() -> Path | None:
    """
    Traz o `config_evento.json` do modo antigo para a pasta de dados.

    Quem usava o projeto em modo de desenvolvimento tinha esse arquivo na raiz
    do projeto, com a palestra, o coordenador e a cidade já preenchidos. Sem
    esta cópia, a mudança de pasta apagaria — da POINT OF VIEW do operador —
    um cadastro que deu trabalho para preencher.

    A cópia só acontece quando o arquivo novo ainda não existe: a partir
    daí, quem manda é o da pasta de dados.

    Returns:
        Path | None: O caminho do arquivo na pasta de dados quando a
        importação aconteceu, ou None quando não havia nada para importar.
    """
    destino = obter_caminho_config_evento()
    if destino.exists():
        return None

    origem = _raiz_do_projeto() / ARQUIVO_CONFIG_EVENTO
    if not origem.is_file():
        return None

    try:
        shutil.copy2(origem, destino)
    except OSError as erro:
        _log(f"não foi possível copiar '{origem}' para '{destino}': {erro}")
        return None

    _log(f"dados do evento importados: {origem} -> {destino}")
    return destino


# ---------------------------------------------------------------------------
# Teste manual
# ---------------------------------------------------------------------------
def _main_de_teste() -> None:
    """Executa os testes das funções deste módulo."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    print("=" * 70)
    print("1) obter_pasta_dados()")
    pasta = obter_pasta_dados()
    print(f"   Pasta de dados: {pasta}")
    assert pasta.is_dir(), f"a pasta de dados não foi criada: {pasta}"

    for nome in SUBPASTAS_DADOS:
        subpasta = pasta / nome
        print(f"   - {nome}/ {'ok' if subpasta.is_dir() else 'FALTOU'}")
        assert subpasta.is_dir(), f"a subpasta não foi criada: {subpasta}"

    print("-" * 70)
    print("2) Caminhos derivados")
    for rotulo, caminho in (
        ("modelos", obter_pasta_modelos()),
        ("saida", obter_pasta_saida_padrao()),
        ("fontes", obter_pasta_fontes()),
        ("assinaturas", obter_pasta_assinaturas()),
        ("config_evento", obter_caminho_config_evento()),
    ):
        print(f"   {rotulo:14} -> {caminho}")
        assert caminho.parent == pasta, f"{rotulo} não está dentro da pasta de dados"

    # A pasta "compatível" é a própria raiz dos dados, não uma subpasta dela.
    compativel = obter_pasta_dados_compativel()
    print(f"   {'compativel':14} -> {compativel}")
    assert compativel == pasta, "o modo compatível aponta para outra pasta"

    print("-" * 70)
    print("3) recentes.json — escrita e leitura")
    caminho_recente = Path("C:/participantes/lista.csv")
    registrar_caminho_recente("csv", caminho_recente)
    lido = obter_caminho_recente("csv")
    print(f"   gravado: {caminho_recente}")
    print(f"   lido:    {lido}")
    assert lido == caminho_recente, f"o caminho recente não confere: {lido}"

    # O tipo nunca usado precisa ser um que ESTE teste garanta que não existe:
    # "assinatura" e "modelo" dependem do histórico da máquina (quem já
    # escolheu um arquivo daquele tipo na interface tem o caminho salvo), e o
    # teste não pode falhar por causa disso.
    nunca_usado = f"_nunca_usado_{os.getpid()}"
    assert obter_caminho_recente(nunca_usado) is None, (
        "um tipo nunca usado não devolve caminho"
    )
    print("   tipo nunca usado devolve None: ok")

    # O registro de teste sai do arquivo logo abaixo, junto com o "csv".
    registrar_caminho_recente(nunca_usado, caminho_recente)
    assert obter_caminho_recente(nunca_usado) == caminho_recente
    print("   roundtrip de um tipo arbitrário: ok")

    # Restaura o registro como estava, para não sujar a máquina de quem roda
    # o teste com um caminho de mentira.
    arquivo_recentes = pasta / ARQUIVO_RECENTES
    try:
        with arquivo_recentes.open("r", encoding="utf-8") as arquivo:
            antes = json.load(arquivo)
    except FileNotFoundError:
        antes = {}

    antes.pop("csv", None)
    antes.pop(nunca_usado, None)
    if antes:
        with arquivo_recentes.open("w", encoding="utf-8", newline="\n") as arquivo:
            json.dump(antes, arquivo, indent=2, ensure_ascii=False)
            arquivo.write("\n")
    else:
        arquivo_recentes.unlink(missing_ok=True)
    print("   registro de teste removido.")

    print("-" * 70)
    print("4) Arquivo temporário em modelos/")

    # O prefixo `_` faz o arquivo ser ignorado por `templates.listar_modelos()`,
    # então ele nunca aparece na interface.
    arquivo_temporario = obter_pasta_modelos() / "_teste_armazenamento.txt"
    try:
        arquivo_temporario.write_text("teste", encoding="utf-8")
        print(f"   Criado: {arquivo_temporario} ({arquivo_temporario.stat().st_size} bytes)")
        assert arquivo_temporario.is_file()
    finally:
        arquivo_temporario.unlink(missing_ok=True)
        print(f"   Removido: {not arquivo_temporario.exists()}")

    print("=" * 70)
    print("OK: todos os testes passaram.")


if __name__ == "__main__":
    _main_de_teste()
