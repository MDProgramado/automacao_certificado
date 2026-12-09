"""
tests/manual_gui_importar.py
Fumaça da interface: abre a janela por alguns segundos, importa um PDF
sintético com marcadores pela aba "Importar modelo" e confere o resultado.

Como rodar (abre uma janela; precisa de tela):
    python -m tests.manual_gui_importar

Usa uma pasta de dados temporária: nada do usuário é lido ou alterado.
"""

from __future__ import annotations

import json
import sys
import time

from tests import _ambiente  # noqa: F401  (antes de src)

from src import armazenamento
from src.gui import Aplicacao
from tests.test_marcadores import _criar_modelo


def _esperar(app: Aplicacao, condicao, limite: float = 15.0) -> bool:
    fim = time.monotonic() + limite
    while time.monotonic() < fim:
        app.update()
        if condicao():
            return True
        time.sleep(0.05)
    return False


def main() -> int:
    # Marca as boas-vindas como vistas: a janela não abre no teste.
    (armazenamento.obter_pasta_dados() / "bem_vindo_mostrado.json").write_text("{}", encoding="utf-8")
    origem = _ambiente.PASTA_DADOS / "importar_gui.pdf"
    _criar_modelo(origem)

    app = Aplicacao()
    try:
        app.update()
        aba = app._aba_importar
        aba.importar(origem)
        destino_json = armazenamento.obter_pasta_modelos() / "importar_gui.json"
        if not _esperar(app, destino_json.exists):
            print("FALHA: o JSON do modelo não foi salvo")
            return 1
        dados = json.loads(destino_json.read_text(encoding="utf-8"))
        assert dados["versao"] == 2 and dados["origem"] == "marcadores", dados.keys()
        assert len(aba._variaveis) == 7, len(aba._variaveis)

        # Troca um seletor para "Ignorar" e confere o salvamento automático.
        primeira = aba._variaveis[4]
        primeira.set("Ignorar (manter o texto)")
        aba._salvar()
        dados = json.loads(destino_json.read_text(encoding="utf-8"))
        assert dados["marcadores"]["4"]["campo"] == "ignorar", dados["marcadores"]["4"]
        assert "[Cidade]" in aba._var_aviso.get()

        assert app._var_modelo.get() == "importar_gui.pdf", app._var_modelo.get()
        aba._usar_modelo()
        app.update()
        assert app._abas.select() == str(app._aba_gerar)
        print("OK: aba Importar modelo — análise, seletores, salvamento automático e seleção.")
        print("Fontes:", aba._var_fontes.get().replace("\n", " | ")[:300])
        return 0
    finally:
        app.destroy()


if __name__ == "__main__":
    sys.exit(main())
