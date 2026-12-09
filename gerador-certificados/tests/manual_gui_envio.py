"""
Verificação manual da aba "Enviar por e-mail" (abre uma janela Tk).

NENHUM e-mail real é enviado: `envio.obter_credenciais` e
`envio.construir_servico` são trocados por um serviço falso, e as caixas de
diálogo são respondidas automaticamente. Não captura a tela.

    python -m tests.manual_gui_envio
"""

from __future__ import annotations

import sys
import time
import tkinter as tk
from tkinter import messagebox

from tests import _ambiente  # noqa: F401  (antes de src)

from src import envio
from src.envio import ItemEnvio
from src.gui_envio import AbaEnvio
from tests.test_envio import PDF_FALSO, ServicoFalso, _decodificar


def main() -> int:
    pasta = _ambiente.PASTA_DADOS / "saida" / "2030-01-01_1000_manual"
    pasta.mkdir(parents=True, exist_ok=True)
    itens = []
    for nome, email in (("Ana Souza", "ana@exemplo.com"), ("Beto Lima", "beto@exemplo.com"), ("Carla", "")):
        arquivo = pasta / f"certificado_{nome.split()[0].lower()}.pdf"
        arquivo.write_bytes(PDF_FALSO)
        itens.append(ItemEnvio(nome, email, "Química & Arte", arquivo))
    envio.salvar_lista(pasta, itens)
    envio.caminho_credenciais().write_text('{"installed": {}}', encoding="utf-8")

    servico = ServicoFalso()
    envio.obter_credenciais = lambda **_: object()
    envio.construir_servico = lambda _credenciais: servico
    perguntas: list[str] = []
    messagebox.askyesno = lambda titulo, texto, **_: perguntas.append(texto) or True
    messagebox.showinfo = messagebox.showwarning = messagebox.showerror = lambda *a, **k: None

    raiz = tk.Tk()
    raiz.withdraw()
    aba = AbaEnvio(raiz)
    falhas: list[str] = []

    if str(aba._botao_enviar.cget("state")) != "disabled":
        falhas.append("sem execução, Enviar deveria estar desabilitado")
    aba.definir_execucao(pasta, envio.carregar_lista(pasta))
    if aba._botao_enviar.cget("text") != "Enviar 2 e-mail(s)":
        falhas.append(f"botão: {aba._botao_enviar.cget('text')}")
    aba._var_remetente.set("eu@exemplo.com")
    aba._var_pausa.set(0.5)

    def esperar_fim() -> None:
        limite = time.time() + 20
        while time.time() < limite:
            raiz.update()
            if not aba.ocupada:
                return
            time.sleep(0.05)
        falhas.append("tarefa não terminou")

    aba._enviar_teste()
    esperar_fim()
    if servico.destinatarios() != ["eu@exemplo.com"]:
        falhas.append(f"teste foi para {servico.destinatarios()}")
    elif not _decodificar(servico.enviadas[0])["Subject"].startswith("[TESTE]"):
        falhas.append("assunto do teste sem [TESTE]")
    if envio.ler_log(pasta):
        falhas.append("o teste não pode entrar no send_log.csv")

    aba._enviar()
    esperar_fim()
    if not perguntas or "eu@exemplo.com" not in perguntas[-1] or "Enviar 2 e-mail" not in perguntas[-1]:
        falhas.append(f"confirmação sem contagem/remetente: {perguntas[-1:]}")
    if servico.destinatarios()[1:] != ["ana@exemplo.com", "beto@exemplo.com"]:
        falhas.append(f"lote foi para {servico.destinatarios()[1:]}")
    if [l["status"] for l in envio.ler_log(pasta)] != ["enviado", "enviado"]:
        falhas.append("send_log.csv incompleto")
    if str(aba._botao_enviar.cget("state")) != "disabled" or "0 pendente" not in aba._var_contagem.get():
        falhas.append(f"depois do lote: {aba._var_contagem.get()}")

    # Fechar a janela no meio do lote: espera o e-mail em andamento ser
    # anotado no log e só então chama o fechamento (sem caixa de diálogo).
    pasta2 = _ambiente.PASTA_DADOS / "saida" / "2030-01-02_1000_manual"
    pasta2.mkdir(parents=True, exist_ok=True)
    itens2 = []
    for indice in range(5):
        arquivo = pasta2 / f"certificado_pessoa{indice}.pdf"
        arquivo.write_bytes(PDF_FALSO)
        itens2.append(ItemEnvio(f"Pessoa {indice}", f"p{indice}@exemplo.com", "IA", arquivo))
    aba.definir_execucao(pasta2, itens2)
    lento = ServicoFalso()
    execute_original = lento.execute
    lento.execute = lambda: (time.sleep(0.3), execute_original())[1]
    envio.construir_servico = lambda _credenciais: lento
    dialogos: list[str] = []
    messagebox.showinfo = messagebox.showwarning = messagebox.showerror = (
        lambda titulo, *a, **k: dialogos.append(titulo)
    )
    fechou: list[bool] = []
    aba._enviar()
    limite = time.time() + 5
    while not lento.enviadas and time.time() < limite:
        raiz.update()
        time.sleep(0.02)
    if not aba.encerrar(lambda: fechou.append(not aba.ocupada)):
        falhas.append("encerrar deveria esperar o envio em andamento")
    esperar_fim()
    if fechou != [True]:
        falhas.append(f"callback de fechamento: {fechou}")
    if dialogos:
        falhas.append(f"fechando, não deveria abrir caixas: {dialogos}")
    log2 = [l["email"] for l in envio.ler_log(pasta2) if l["status"] == "enviado"]
    if not log2 or len(log2) != len(lento.enviadas) or len(log2) == len(itens2):
        falhas.append(f"log x enviados: {len(log2)} x {len(lento.enviadas)}")

    # E-mail "incerto" (503): não é repetido; a aba mostra e pergunta antes
    # de reenviar. Cancelar e "Não" não mandam nada; "Sim" reenvia.
    pasta3 = _ambiente.PASTA_DADOS / "saida" / "2030-01-03_1000_manual"
    pasta3.mkdir(parents=True, exist_ok=True)
    itens3 = []
    for nome in ("Davi", "Eva", "Fabio"):
        arquivo = pasta3 / f"certificado_{nome.lower()}.pdf"
        arquivo.write_bytes(PDF_FALSO)
        itens3.append(ItemEnvio(nome, f"{nome.lower()}@exemplo.com", "IA", arquivo))
    aba.definir_execucao(pasta3, itens3)
    instavel = ServicoFalso(falhas={1: 503})
    envio.construir_servico = lambda _credenciais: instavel
    textos: list[tuple[str, str]] = []
    messagebox.showinfo = messagebox.showwarning = messagebox.showerror = (
        lambda titulo, texto="", *a, **k: textos.append((titulo, texto))
    )
    aba._enviar()
    esperar_fim()
    if instavel.chamadas != 3 or instavel.destinatarios() != ["eva@exemplo.com", "fabio@exemplo.com"]:
        falhas.append(f"503 não pode ser repetido sozinho: {instavel.chamadas} chamadas")
    if not textos or "INCERTO" not in textos[-1][1] or "davi@exemplo.com" not in textos[-1][1]:
        falhas.append(f"resumo sem o incerto: {textos[-1:]}")
    if "1 incerto" not in aba._var_contagem.get() or str(aba._botao_enviar.cget("state")) != "normal":
        falhas.append(f"contagem/botão com incerto: {aba._var_contagem.get()} {aba._botao_enviar.cget('state')}")

    respostas = [None, False, True]
    perguntas_incerto: list[str] = []
    messagebox.askyesnocancel = lambda titulo, texto, **_: perguntas_incerto.append(texto) or respostas.pop(0)
    confirmado = ServicoFalso()
    envio.construir_servico = lambda _credenciais: confirmado
    for _ in range(3):
        aba._enviar()
        esperar_fim()
    if len(perguntas_incerto) != 3 or "Enviados" not in perguntas_incerto[0]:
        falhas.append(f"pergunta dos incertos: {perguntas_incerto[:1]}")
    if confirmado.destinatarios() != ["davi@exemplo.com"]:
        falhas.append(f"reenvio dos incertos: {confirmado.destinatarios()}")
    if envio.incertos(itens3, pasta3) or "incerto" in aba._var_contagem.get():
        falhas.append(f"incerto deveria ter sido resolvido: {aba._var_contagem.get()}")

    # Limite atingido: o resumo diz a partir de quando volta a caber.
    from datetime import datetime, timedelta

    textos.clear()
    aba._concluir_lote(
        envio.ResumoEnvio(limite_atingido=True, restantes=3, libera_em=datetime.now() + timedelta(hours=2))
    )
    if not textos or "24 horas" not in textos[-1][1] or " às " not in textos[-1][1]:
        falhas.append(f"resumo do limite: {textos[-1:]}")
    textos.clear()
    aba._concluir_lote(envio.ResumoEnvio(limite_atingido=True, limite_gmail=True, restantes=2))
    if not textos or "O Gmail recusou" not in textos[-1][1]:
        falhas.append(f"resumo do limite do Gmail: {textos[-1:]}")

    raiz.destroy()
    for falha in falhas:
        print("FALHA:", falha)
    print("OK" if not falhas else f"{len(falhas)} falha(s)")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
