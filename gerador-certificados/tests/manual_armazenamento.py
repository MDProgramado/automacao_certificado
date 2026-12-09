"""
tests/manual_armazenamento.py
Teste manual de `src/armazenamento.py`, movido de dentro do módulo para deixar o
código de produção enxuto.

Como rodar:
    python -m tests.manual_armazenamento

Roda numa pasta de dados temporária (GERADOR_CERTIFICADOS_DADOS), apagada
no final: os modelos, a saída e a configuração reais não são tocados.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

RAIZ_PROJETO = Path(__file__).resolve().parent.parent
if str(RAIZ_PROJETO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROJETO))

_PASTA_TEMP = Path(tempfile.mkdtemp(prefix="manual_armazenamento_"))
os.environ["GERADOR_CERTIFICADOS_DADOS"] = str(_PASTA_TEMP)

# Imports do módulo original (o código abaixo foi movido sem alterações).
import json  # noqa: E402,F401
import os  # noqa: E402,F401
import shutil  # noqa: E402,F401
import sys  # noqa: E402,F401
from pathlib import Path  # noqa: E402,F401
from src import caminhos  # noqa: E402,F401

from src.armazenamento import (  # noqa: E402
    ARQUIVO_RECENTES,
    SUBPASTAS_DADOS,
    obter_caminho_config_evento,
    obter_caminho_recente,
    obter_pasta_assinaturas,
    obter_pasta_dados,
    obter_pasta_dados_compativel,
    obter_pasta_fontes,
    obter_pasta_modelos,
    obter_pasta_saida_padrao,
    registrar_caminho_recente,
)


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
    try:
        _main_de_teste()
    finally:
        shutil.rmtree(_PASTA_TEMP, ignore_errors=True)
