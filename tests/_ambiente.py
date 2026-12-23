"""
tests/_ambiente.py
Prepara o ambiente dos testes unitários: importe ANTES de `src`.

- Põe a raiz do projeto no sys.path.
- Aponta GERADOR_CERTIFICADOS_DADOS para uma pasta temporária, apagada ao
  sair do processo: nenhum teste lê ou grava os dados reais do usuário.

Rodar todos os testes:
    python -m unittest discover -s tests -t .
"""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

RAIZ_PROJETO = Path(__file__).resolve().parent.parent
if str(RAIZ_PROJETO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROJETO))

if not os.environ.get("GERADOR_CERTIFICADOS_DADOS"):
    PASTA_DADOS = Path(tempfile.mkdtemp(prefix="testes_certificados_"))
    os.environ["GERADOR_CERTIFICADOS_DADOS"] = str(PASTA_DADOS)
    atexit.register(shutil.rmtree, PASTA_DADOS, ignore_errors=True)
else:
    PASTA_DADOS = Path(os.environ["GERADOR_CERTIFICADOS_DADOS"])


def escrever_csv(nome: str, cabecalho: str, linhas: list[str]) -> Path:
    """Grava um CSV fictício (UTF-8 com BOM) na pasta temporária e o devolve."""
    caminho = PASTA_DADOS / nome
    caminho.write_bytes(("\n".join([cabecalho, *linhas]) + "\n").encode("utf-8-sig"))
    return caminho
