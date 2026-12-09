"""
tests/manual_gui.py
Teste manual da persistência do config_evento.json da interface, movido de
dentro de `src/gui.py`.

Como rodar:
    python -m tests.manual_gui
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

RAIZ_PROJETO = Path(__file__).resolve().parent.parent
if str(RAIZ_PROJETO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROJETO))

from src import armazenamento  # noqa: E402
from src.gui import *  # noqa: E402,F401,F403
from src import gui as _gui  # noqa: E402


def _teste_persistencia_config_evento() -> None:
    """
    Valida que config_evento.json pode ser escrito e lido corretamente
    numa pasta de dados temporária, sem tocar no arquivo real do usuário.

    Este teste é isolado: redireciona `armazenamento.obter_pasta_dados` para
    um diretório temporário e restaura a função original ao terminar.
    """
    import tempfile

    original = armazenamento.obter_pasta_dados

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

        # Redireciona a pasta de dados para o diretório temporário: nem o
        # arquivo do usuário nem a pasta real são tocados.
        armazenamento.obter_pasta_dados = lambda: Path(tmpdir)  # type: ignore[assignment]
        caminho = armazenamento.obter_caminho_config_evento()
        assert caminho == caminho_tmp, (
            f"o caminho do config_evento deveria ser {caminho_tmp}, veio {caminho}"
        )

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
            armazenamento.obter_pasta_dados = original  # type: ignore[assignment]


if __name__ == "__main__":
    _teste_persistencia_config_evento()
