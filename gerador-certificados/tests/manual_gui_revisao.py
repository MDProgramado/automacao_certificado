"""
Verificação manual da janela "Conferir antes de gerar" (abre janelas Tk).

Monta a revisão com participantes fictícios, espera o exemplo renderizado,
alterna a padronização, exclui uma linha, confirma e confere o que chegou ao
callback. Não captura a tela.

    python -m tests.manual_gui_revisao
"""

from __future__ import annotations

import shutil
import sys
import threading
import time
import tkinter as tk

from tests import _ambiente  # noqa: F401  (antes de src)

from src import armazenamento, gerador, gui_revisao, revisao, templates
from src.dados import COLUNA_NOME_ORIGINAL, Participante
from src.gui_revisao import JanelaRevisao
from tests.test_marcadores import _criar_modelo


def main() -> int:
    from PIL import ImageTk

    pdf = armazenamento.obter_pasta_modelos() / "_revisao_manual.pdf"
    _criar_modelo(pdf)
    templates.salvar_config_por_marcadores(pdf)
    modelo = templates.carregar_modelo(pdf)
    config = gerador.ConfiguracaoGeracao(dados_evento={"palestra": "IA"})

    participantes = [
        Participante("Ana Souza", "ana@exemplo.com", {COLUNA_NOME_ORIGINAL: "ANA SOUZA"}),
        Participante("Bruno Costa", "b@exemplo.com", {COLUNA_NOME_ORIGINAL: "Bruno Costa"}),
        Participante("Bruno Costa Sobrinho", "b@exemplo.com", {COLUNA_NOME_ORIGINAL: "Bruno Costa Sobrinho"}),
        Participante("Carla Nunes", "", {COLUNA_NOME_ORIGINAL: "Carla Nunes"}),
    ]
    pasta = _ambiente.PASTA_DADOS / "previa_manual"
    recebido: list = []

    def criar():
        pasta.mkdir(parents=True, exist_ok=True)
        return pasta

    raiz = tk.Tk()
    raiz.withdraw()
    janela = JanelaRevisao(
        raiz, participantes, modelo, config, True,
        lambda confirmados, padronizar: recebido.append((confirmados, padronizar)),
        criar, lambda p: shutil.rmtree(p, ignore_errors=True), ImageTk,
    )

    limite = time.time() + 30
    while janela._foto is None and time.time() < limite:
        raiz.update()
        time.sleep(0.05)
    falhas = []
    if janela._foto is None:
        falhas.append(f"exemplo não chegou: {janela._var_exemplo.get()}")
    if "Bruno Costa Sobrinho" not in janela._var_exemplo.get():
        falhas.append(f"exemplo deveria usar o nome mais longo: {janela._var_exemplo.get()}")

    # Cliques seguidos em incluir/excluir: um exemplo por vez (o PyMuPDF não
    # aceita duas threads), e o último exemplo mostrado é o da lista final.
    original = gui_revisao.renderizar_exemplo
    simultaneos = {"agora": 0, "max": 0}
    trava = threading.Lock()

    def contado(*args, **kwargs):
        with trava:
            simultaneos["agora"] += 1
            simultaneos["max"] = max(simultaneos["max"], simultaneos["agora"])
        try:
            time.sleep(0.2)
            return original(*args, **kwargs)
        finally:
            with trava:
                simultaneos["agora"] -= 1

    gui_revisao.renderizar_exemplo = contado
    for _ in range(4):
        janela._alternar([2])
        raiz.update()
    janela._alternar([2])  # ímpar: Bruno Sobrinho fica excluído
    limite = time.time() + 30
    while (janela._exemplo_em_andamento or "Gerando" in janela._var_exemplo.get()) and time.time() < limite:
        raiz.update()
        time.sleep(0.05)
    gui_revisao.renderizar_exemplo = original
    if simultaneos["max"] != 1:
        falhas.append(f"exemplos simultâneos: {simultaneos['max']}")
    if "Bruno Costa Sobrinho" in janela._var_exemplo.get():
        falhas.append(f"exemplo velho na tela: {janela._var_exemplo.get()}")
    janela._alternar([2])  # volta a incluir
    limite = time.time() + 30
    while janela._exemplo_em_andamento and time.time() < limite:
        raiz.update()
        time.sleep(0.05)

    valores = [janela._tabela.item(i, "values") for i in janela._tabela.get_children()]
    if valores[0][1:3] != ("ANA SOUZA", "Ana Souza"):
        falhas.append(f"linha 1 inesperada: {valores[0]}")
    if not valores[3][4].startswith(revisao.STATUS_SEM_EMAIL) or valores[3][0] != "☐":
        falhas.append(f"Carla deveria vir desmarcada/sem e-mail: {valores[3]}")

    janela._var_padronizar.set(False)
    janela._ao_trocar_padronizacao()
    if janela._tabela.item("0", "values")[2] != "ANA SOUZA":
        falhas.append("desmarcar a padronização deveria manter 'ANA SOUZA'")

    janela._alternar([2])  # exclui o Bruno Sobrinho -> Bruno Costa vira ok
    if janela._linhas[1].status != revisao.STATUS_OK:
        falhas.append(f"Bruno Costa deveria ficar ok: {janela._linhas[1].status}")
    texto_botao = janela._botao_confirmar.cget("text")
    if "2 certificado" not in texto_botao:
        falhas.append(f"botão deveria dizer 2: {texto_botao}")

    janela._confirmar()
    raiz.update()
    if not recebido:
        falhas.append("callback de confirmação não foi chamado")
    else:
        confirmados, padronizar = recebido[0]
        if [p.nome for p in confirmados] != ["ANA SOUZA", "Bruno Costa"] or padronizar:
            falhas.append(f"confirmados inesperados: {[p.nome for p in confirmados]}, {padronizar}")
    if pasta.exists():
        falhas.append("pasta de prévia ficou para trás")
    raiz.destroy()
    pdf.unlink(missing_ok=True)
    pdf.with_suffix(".json").unlink(missing_ok=True)

    for falha in falhas:
        print("FALHA:", falha)
    print("OK" if not falhas else f"{len(falhas)} falha(s)")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
