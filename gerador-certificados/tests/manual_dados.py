"""
tests/manual_dados.py
Teste manual de `src/dados.py`, movido de dentro do módulo para deixar o
código de produção enxuto.

Como rodar:
    python -m tests.manual_dados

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

_PASTA_TEMP = Path(tempfile.mkdtemp(prefix="manual_dados_"))
os.environ["GERADOR_CERTIFICADOS_DADOS"] = str(_PASTA_TEMP)

# Imports do módulo original (o código abaixo foi movido sem alterações).
import io  # noqa: E402,F401
import re  # noqa: E402,F401
import sys  # noqa: E402,F401
import unicodedata  # noqa: E402,F401
from dataclasses import dataclass, field  # noqa: E402,F401
from pathlib import Path  # noqa: E402,F401
from typing import Any  # noqa: E402,F401
import pandas as pd  # noqa: E402,F401

from src.dados import (  # noqa: E402
    COLUNAS_EMAIL_CANDIDATAS,
    COLUNAS_NOME_CANDIDATAS,
    COLUNAS_PALESTRA_CANDIDATAS,
    COLUNA_PALESTRA_UNICA,
    PALESTRA_UNICA,
    Participante,
    _localizar_presenca,
    carregar_csv,
    listar_palestras,
    localizar_coluna,
    resumo_por_palestra,
    tratar_dados,
    validar_participantes,
)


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

    caminho = _PASTA_TEMP / "_teste.csv"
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
    caminho = _PASTA_TEMP / "_teste_sem_colunas.csv"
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
    try:
        _main_de_teste()
    finally:
        shutil.rmtree(_PASTA_TEMP, ignore_errors=True)
