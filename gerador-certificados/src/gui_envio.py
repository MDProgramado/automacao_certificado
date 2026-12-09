"""
gui_envio.py
Aba "Enviar por e-mail": manda cada certificado para o e-mail da pessoa
pela API do Gmail (ver `src/envio.py`).

Fluxo
-----
    1. Conta Google: escolher o `credentials.json` (uma vez por computador),
       autorizar no navegador e informar o próprio e-mail.
    2. Mensagem: assunto e corpo com `{nome}` e `{palestra}`.
    3. Lote: a execução recém-gerada entra sozinha; uma anterior pode ser
       aberta pela pasta (para retomar outro dia). "Enviar teste para mim"
       primeiro; depois "Enviar", com confirmação de quantidade e remetente.

A thread de trabalho nunca toca em widget: tudo volta pela fila própria.
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from . import envio, gerador
from .envio import ItemEnvio

_INTERVALO_FILA = 100


def _abrir_no_sistema(caminho: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(caminho))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(caminho)])
    else:
        subprocess.Popen(["xdg-open", str(caminho)])


def _quando(momento: datetime) -> str:
    """'hoje às 14:05', 'amanhã às 09:30' ou '12/03 às 08:00'."""
    dias = (momento.date() - datetime.now().date()).days
    dia = {0: "hoje", 1: "amanhã"}.get(dias, f"{momento:%d/%m}")
    return f"{dia} às {momento:%H:%M}"


class AbaEnvio(ttk.Frame):
    """
    A aba "Enviar por e-mail".

    Args:
        pai: Notebook da janela principal.
        registrar: `(mensagem, nivel)` para o registro da janela principal.
    """

    def __init__(self, pai: tk.Misc, registrar: Callable[..., None] | None = None) -> None:
        super().__init__(pai, padding=10)
        self._registrar = registrar or (lambda mensagem, nivel="info": None)
        self._fila: queue.Queue[tuple[Any, ...]] = queue.Queue()
        self._cancelar = threading.Event()
        self._ocupada = False
        # Nome da tarefa em andamento ("autorizar-gmail", "teste-gmail", ...).
        self._tarefa = ""
        # Chamado no fim da tarefa quando a janela pediu para fechar.
        self._ao_terminar: Callable[[], None] | None = None
        self._pasta: Path | None = None
        self._itens: list[ItemEnvio] = []

        preferencias = envio.carregar_preferencias()
        self._var_conta = tk.StringVar()
        self._var_remetente = tk.StringVar(value=preferencias["remetente"])
        self._var_assunto = tk.StringVar(value=preferencias["assunto"])
        self._var_pausa = tk.DoubleVar(value=float(preferencias["pausa"]))
        self._var_execucao = tk.StringVar(value="Nenhuma execução escolhida. Gere os certificados ou abra uma execução.")
        self._var_contagem = tk.StringVar()
        self._var_status = tk.StringVar(value="")
        self._var_progresso = tk.DoubleVar(value=0.0)

        self._montar(preferencias["corpo"])
        self._atualizar_conta()
        self._atualizar_contagem()

    # ------------------------------------------------------------------
    @property
    def ocupada(self) -> bool:
        """True enquanto autoriza, testa ou envia."""
        return self._ocupada

    def cancelar(self) -> None:
        """Pede para parar depois do e-mail em andamento."""
        self._cancelar.set()
        self._var_status.set("Cancelando depois do e-mail em andamento...")

    def encerrar(self, ao_terminar: Callable[[], None]) -> bool:
        """
        Prepara o fechamento da janela com uma tarefa em andamento.

        O lote e o teste param depois do e-mail em andamento, e `ao_terminar`
        só é chamado quando a thread já anotou o último resultado no
        send_log.csv. Fechar antes mataria a thread no meio: um e-mail
        enviado e não anotado sairia DE NOVO na retomada. A autorização (que
        espera o navegador por até 5 minutos) não segura o fechamento.

        Returns:
            bool: True se é preciso esperar (`ao_terminar` será chamado);
            False se a janela já pode fechar.
        """
        if not self._ocupada or self._tarefa == "autorizar-gmail":
            return False
        self._ao_terminar = ao_terminar
        self.cancelar()
        return True

    def definir_execucao(self, pasta: Path, itens: list[ItemEnvio]) -> None:
        """Usa a execução recém-gerada como lote de envio."""
        if self._ocupada:
            return
        self._pasta = Path(pasta)
        self._itens = list(itens)
        self._var_execucao.set(f"Execução: {self._pasta}")
        self._atualizar_contagem()

    # ------------------------------------------------------------------
    def _montar(self, corpo: str) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        conta = ttk.LabelFrame(self, text="1. Conta Google que envia", padding=10)
        conta.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        conta.columnconfigure(1, weight=1)
        ttk.Label(conta, textvariable=self._var_conta, wraplength=620, justify="left").grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        botoes_conta = ttk.Frame(conta)
        botoes_conta.grid(row=0, column=2, sticky="e")
        ttk.Button(botoes_conta, text="Escolher credentials.json...", command=self._escolher_credenciais).pack(
            side="left"
        )
        self._botao_autorizar = ttk.Button(botoes_conta, text="Autorizar conta Google", command=self._autorizar)
        self._botao_autorizar.pack(side="left", padx=(6, 0))
        ttk.Button(botoes_conta, text="Desconectar", command=self._desconectar).pack(side="left", padx=(6, 0))

        ttk.Label(conta, text="Seu e-mail (o da conta autorizada):").grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(conta, textvariable=self._var_remetente, width=40).grid(
            row=1, column=1, sticky="w", padx=(8, 0), pady=(8, 0)
        )
        ttk.Label(
            conta,
            text="O programa só tem permissão para ENVIAR e-mails (gmail.send): não lê a sua caixa e "
            "por isso não sabe sozinho qual é o endereço. Ele aparece na confirmação e recebe o teste.",
            foreground="#666666", wraplength=820, justify="left",
        ).grid(row=2, column=0, columnspan=3, sticky="w", pady=(4, 0))

        mensagem = ttk.LabelFrame(self, text="2. Mensagem", padding=10)
        mensagem.grid(row=1, column=0, sticky="nsew", pady=6)
        mensagem.columnconfigure(1, weight=1)
        mensagem.rowconfigure(1, weight=1)
        ttk.Label(mensagem, text="Assunto:").grid(row=0, column=0, sticky="w")
        ttk.Entry(mensagem, textvariable=self._var_assunto).grid(row=0, column=1, sticky="ew", padx=(8, 0))
        ttk.Label(mensagem, text="Texto:").grid(row=1, column=0, sticky="nw", pady=(6, 0))
        self._texto_corpo = tk.Text(mensagem, height=7, wrap="word", font=("Segoe UI", 10))
        self._texto_corpo.grid(row=1, column=1, sticky="nsew", padx=(8, 0), pady=(6, 0))
        self._texto_corpo.insert("1.0", corpo)
        rodape_mensagem = ttk.Frame(mensagem)
        rodape_mensagem.grid(row=2, column=1, sticky="ew", pady=(4, 0))
        ttk.Label(
            rodape_mensagem, text="{nome} e {palestra} são trocados pelos dados de cada pessoa. O PDF vai anexado.",
            foreground="#666666",
        ).pack(side="left")
        ttk.Button(rodape_mensagem, text="Texto padrão", command=self._restaurar_texto).pack(side="right")

        lote = ttk.LabelFrame(self, text="3. Lote", padding=10)
        lote.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        lote.columnconfigure(0, weight=1)
        ttk.Label(lote, textvariable=self._var_execucao, wraplength=700, justify="left").grid(
            row=0, column=0, sticky="w"
        )
        botoes_execucao = ttk.Frame(lote)
        botoes_execucao.grid(row=0, column=1, sticky="e")
        ttk.Button(botoes_execucao, text="Abrir outra execução...", command=self._abrir_execucao).pack(side="left")
        ttk.Button(botoes_execucao, text="Abrir pasta", command=self._abrir_pasta).pack(side="left", padx=(6, 0))
        ttk.Label(lote, textvariable=self._var_contagem).grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))

        acoes = ttk.Frame(lote)
        acoes.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Label(acoes, text="Pausa entre e-mails (s):").pack(side="left")
        ttk.Spinbox(acoes, from_=0.5, to=30, increment=0.5, width=5, textvariable=self._var_pausa).pack(
            side="left", padx=(4, 16)
        )
        self._botao_teste = ttk.Button(acoes, text="Enviar teste para mim", command=self._enviar_teste)
        self._botao_teste.pack(side="left")
        self._botao_enviar = ttk.Button(acoes, text="Enviar", command=self._enviar, style="Primario.TButton")
        self._botao_enviar.pack(side="left", padx=(8, 0))
        self._botao_cancelar = ttk.Button(acoes, text="Cancelar", command=self.cancelar, state="disabled")
        self._botao_cancelar.pack(side="left", padx=(8, 0))

        ttk.Progressbar(lote, variable=self._var_progresso, maximum=100).grid(
            row=3, column=0, columnspan=2, sticky="ew", pady=(8, 0)
        )
        ttk.Label(lote, textvariable=self._var_status, foreground="#555555").grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(4, 0)
        )

    # ------------------------------------------------------------------
    # Estado
    # ------------------------------------------------------------------
    def _corpo(self) -> str:
        return self._texto_corpo.get("1.0", "end-1c")

    def _guardar_preferencias(self) -> None:
        try:
            pausa = max(0.5, float(self._var_pausa.get()))
        except (tk.TclError, ValueError):
            pausa = envio.PAUSA_PADRAO
        try:
            envio.salvar_preferencias(
                remetente=self._var_remetente.get().strip(),
                assunto=self._var_assunto.get(),
                corpo=self._corpo(),
                pausa=pausa,
            )
        except OSError as erro:
            self._registrar(f"Não foi possível salvar as preferências de envio: {erro}", "aviso")

    def _atualizar_conta(self) -> None:
        if not envio.caminho_credenciais().exists():
            texto = "⚠ Falta o credentials.json (cliente OAuth \"App para computador\"). Veja o README."
        elif envio.tem_autorizacao():
            texto = "✓ Conta Google autorizada neste computador (permissão: só enviar)."
        else:
            texto = "credentials.json ok. Falta autorizar a conta Google (abre o navegador uma vez)."
        self._var_conta.set(texto)

    def _atualizar_contagem(self) -> None:
        recentes = envio.envios_24h()
        if self._pasta is None or not self._itens:
            self._var_contagem.set(
                f"Enviados nas últimas 24 horas (todas as execuções): {recentes} de {envio.LIMITE_SEGURO_DIA}."
            )
            self._botao_enviar.configure(text="Enviar", state="disabled")
            self._botao_teste.configure(state="disabled")
            return
        faltam = envio.pendentes(self._itens, self._pasta)
        duvidosos = envio.incertos(self._itens, self._pasta)
        sem_email = sum(1 for item in self._itens if not item.email)
        feitos = len([item for item in self._itens if item.email]) - len(faltam) - len(duvidosos)
        texto = (
            f"{len(self._itens)} certificado(s)  •  {feitos} já enviado(s)  •  {len(faltam)} pendente(s)"
            f"  •  {sem_email} sem e-mail"
        )
        if duvidosos:
            texto += f"  •  {len(duvidosos)} incerto(s)"
        self._var_contagem.set(f"{texto}  •  últimas 24 h: {recentes} de {envio.LIMITE_SEGURO_DIA}")
        livre = not self._ocupada
        self._botao_enviar.configure(
            text=f"Enviar {len(faltam)} e-mail(s)" if faltam else "Enviar...",
            state="normal" if (faltam or duvidosos) and livre else "disabled",
        )
        self._botao_teste.configure(state="normal" if livre else "disabled")

    def _travar(self, ocupada: bool) -> None:
        self._ocupada = ocupada
        estado = "disabled" if ocupada else "normal"
        self._botao_autorizar.configure(state=estado)
        self._botao_cancelar.configure(state="normal" if ocupada else "disabled")
        self._atualizar_contagem()

    # ------------------------------------------------------------------
    # Conta
    # ------------------------------------------------------------------
    def _escolher_credenciais(self) -> None:
        caminho = filedialog.askopenfilename(
            title="Escolha o credentials.json baixado do Google Cloud",
            filetypes=[("JSON", "*.json"), ("Todos os arquivos", "*.*")],
        )
        if not caminho:
            return
        try:
            destino = envio.importar_credenciais(caminho)
        except envio.ErroEnvio as erro:
            messagebox.showerror("credentials.json", str(erro))
            return
        self._registrar(f"credentials.json guardado em {destino.parent}.", "sucesso")
        self._atualizar_conta()

    def _autorizar(self) -> None:
        if self._ocupada:
            return
        self._var_status.set("Abrindo o navegador para autorizar... (conclua lá; até 5 minutos)")
        self._rodar(self._trabalho_autorizar, "autorizar-gmail")

    def _trabalho_autorizar(self) -> None:
        try:
            envio.obter_credenciais(autorizar=True)
        except Exception as erro:  # noqa: BLE001
            self._fila.put(("erro", "Autorização", str(erro)))
            return
        self._fila.put(("autorizado",))

    def _desconectar(self) -> None:
        if self._ocupada:
            return
        if not messagebox.askyesno(
            "Desconectar",
            "Apagar a autorização guardada neste computador?\n\n"
            "Para revogar também no Google: myaccount.google.com > Segurança > "
            "Apps de terceiros com acesso à conta.",
        ):
            return
        envio.desconectar()
        self._registrar("Autorização do Gmail apagada deste computador.", "aviso")
        self._atualizar_conta()

    # ------------------------------------------------------------------
    # Execução
    # ------------------------------------------------------------------
    def _abrir_execucao(self) -> None:
        if self._ocupada:
            return
        pasta = filedialog.askdirectory(
            title="Escolha a pasta de uma execução (dentro de 'saida')",
            initialdir=str(gerador.obter_pasta_saida()),
        )
        if not pasta:
            return
        try:
            itens = envio.carregar_lista(pasta)
        except (envio.ErroEnvio, OSError, KeyError) as erro:
            messagebox.showerror("Abrir execução", str(erro))
            return
        faltando = [item.arquivo.name for item in itens if not item.arquivo.exists()]
        if faltando:
            messagebox.showwarning(
                "Abrir execução",
                f"{len(faltando)} PDF(s) da lista não estão na pasta (ex.: {faltando[0]}). "
                "Eles vão falhar no envio.",
            )
        self.definir_execucao(Path(pasta), itens)

    def _abrir_pasta(self) -> None:
        if self._pasta is not None and self._pasta.exists():
            _abrir_no_sistema(self._pasta)

    def _restaurar_texto(self) -> None:
        self._var_assunto.set(envio.ASSUNTO_PADRAO)
        self._texto_corpo.delete("1.0", "end")
        self._texto_corpo.insert("1.0", envio.CORPO_PADRAO)

    # ------------------------------------------------------------------
    # Envio
    # ------------------------------------------------------------------
    def _remetente_ok(self) -> str | None:
        remetente = self._var_remetente.get().strip()
        if "@" not in remetente:
            messagebox.showwarning("Seu e-mail", "Informe o e-mail da conta Google autorizada.")
            return None
        if not envio.caminho_credenciais().exists():
            messagebox.showwarning("Conta Google", "Escolha o credentials.json primeiro (veja o README).")
            return None
        return remetente

    def _enviar_teste(self) -> None:
        if self._ocupada or not self._itens:
            return
        remetente = self._remetente_ok()
        if remetente is None:
            return
        com_email = [item for item in self._itens if item.email] or self._itens
        exemplo = (envio.pendentes(self._itens, self._pasta) or com_email)[0]
        self._guardar_preferencias()
        assunto, corpo = self._var_assunto.get(), self._corpo()
        self._var_status.set(f"Enviando teste para {remetente}...")

        def trabalho() -> None:
            try:
                servico = envio.construir_servico(envio.obter_credenciais(autorizar=True))
                envio.enviar_teste(servico, exemplo, remetente, assunto, corpo, cancelar=self._cancelar)
            except Exception as erro:  # noqa: BLE001
                self._fila.put(("erro", "Teste", envio.descrever_erro(erro)))
                return
            self._fila.put(("teste_ok", remetente, exemplo.nome))

        self._rodar(trabalho, "teste-gmail")

    def _enviar(self) -> None:
        if self._ocupada or self._pasta is None:
            return
        remetente = self._remetente_ok()
        if remetente is None:
            return
        faltam = envio.pendentes(self._itens, self._pasta)
        duvidosos = envio.incertos(self._itens, self._pasta)
        reenviar_incertos = False
        if duvidosos:
            resposta = messagebox.askyesnocancel(
                "E-mails incertos",
                f"{len(duvidosos)} e-mail(s) ficaram INCERTOS numa tentativa anterior "
                f"(ex.: {duvidosos[0].email}): o Gmail não confirmou o envio, mas eles podem "
                "ter saído.\n\n"
                "Confira antes na pasta \"Enviados\" do Gmail.\n\n"
                "Sim = reenviar também esses (quem já recebeu vai receber de novo).\n"
                "Não = enviar só os pendentes e deixar os incertos de fora.\n"
                "Cancelar = não enviar agora.",
                icon="warning",
            )
            if resposta is None:
                return
            reenviar_incertos = bool(resposta)
        lote = faltam + duvidosos if reenviar_incertos else faltam
        if not lote:
            return
        recentes = envio.envios_24h()
        cabem = max(0, envio.LIMITE_SEGURO_DIA - recentes)
        texto = (
            f"Enviar {len(lote)} e-mail(s), um por pessoa, com o certificado em anexo?\n\n"
            f"Remetente: a conta Google autorizada neste computador ({remetente}).\n"
            f"Assunto: {envio.preencher(self._var_assunto.get(), lote[0])}\n\n"
            f"Quem já recebeu (send_log.csv) é pulado. Nas últimas 24 horas já foram {recentes} envio(s)."
        )
        if len(lote) > cabem:
            texto += (
                f"\n\n⚠ Isso passa do limite seguro de {envio.LIMITE_SEGURO_DIA} e-mails em 24 horas "
                f"(o Gmail aceita cerca de {envio.LIMITE_GMAIL_DIA} e conta 24 horas corridas, não o dia "
                f"do calendário). Agora saem {cabem}; o lote para sozinho e o resto fica pendente. "
                "Depois, abra esta mesma execução (\"Abrir outra execução...\") e clique em Enviar: "
                "o send_log.csv pula quem já recebeu."
            )
        if cabem == 0:
            quando = envio.libera_em()
            if quando is not None:
                texto += f"\n\nVolta a caber envio a partir de {_quando(quando)}."
            messagebox.showwarning("Limite de 24 horas", texto)
            return
        if not messagebox.askyesno("Confirmar envio", texto, icon="warning"):
            return

        self._guardar_preferencias()
        assunto, corpo = self._var_assunto.get(), self._corpo()
        try:
            pausa = max(0.5, float(self._var_pausa.get()))
        except (tk.TclError, ValueError):
            pausa = envio.PAUSA_PADRAO
        itens, pasta = list(self._itens), self._pasta
        self._var_progresso.set(0.0)
        self._var_status.set(f"Enviando 0/{len(lote)}...")
        self._registrar(f"Envio iniciado: {len(lote)} e-mail(s) de {remetente}.", "info")

        def progresso(feitos: int, total: int, item: ItemEnvio, status: str) -> None:
            self._fila.put(("progresso", feitos, total, item.email, status))

        def trabalho() -> None:
            try:
                servico = envio.construir_servico(envio.obter_credenciais(autorizar=True))
                resumo = envio.enviar_lote(
                    servico, itens, pasta, assunto, corpo,
                    pausa=pausa, cancelar=self._cancelar, progresso=progresso,
                    reenviar_incertos=reenviar_incertos,
                )
            except Exception as erro:  # noqa: BLE001
                self._fila.put(("erro", "Envio", envio.descrever_erro(erro)))
                return
            self._fila.put(("lote_ok", resumo))

        self._rodar(trabalho, "enviar-gmail")

    # ------------------------------------------------------------------
    # Thread e fila
    # ------------------------------------------------------------------
    def _rodar(self, alvo: Callable[[], None], nome: str) -> None:
        self._cancelar.clear()
        self._tarefa = nome
        self._travar(True)
        threading.Thread(target=alvo, name=nome, daemon=True).start()
        self.after(_INTERVALO_FILA, self._ler_fila)

    def _ler_fila(self) -> None:
        try:
            while True:
                evento = self._fila.get_nowait()
                if self._tratar(evento):
                    return
        except queue.Empty:
            pass
        except tk.TclError:
            return
        self.after(_INTERVALO_FILA, self._ler_fila)

    def _tratar(self, evento: tuple[Any, ...]) -> bool:
        """Trata um evento; devolve True quando a tarefa terminou."""
        tipo = evento[0]
        if tipo == "progresso":
            _, feitos, total, email, status = evento
            self._var_progresso.set(100.0 * feitos / max(1, total))
            self._var_status.set(f"{feitos}/{total} — {email}: {status}")
            if status == envio.STATUS_INCERTO:
                self._registrar(
                    f"Sem confirmação do Gmail para {email}: pode ter saído (detalhe no send_log.csv).", "aviso"
                )
            elif status != envio.STATUS_ENVIADO:
                self._registrar(f"Falha ao enviar para {email} (detalhe no send_log.csv).", "aviso")
            return False

        self._tarefa = ""
        self._travar(False)
        if self._ao_terminar is not None:
            # A janela pediu para fechar: sem caixas de diálogo, só fecha.
            ao_terminar, self._ao_terminar = self._ao_terminar, None
            ao_terminar()
            return True
        self._atualizar_conta()
        if tipo == "autorizado":
            self._var_status.set("Conta autorizada.")
            self._registrar("Conta Google autorizada para envio (escopo gmail.send).", "sucesso")
        elif tipo == "teste_ok":
            _, remetente, nome = evento
            self._var_status.set(f"Teste enviado para {remetente}.")
            self._registrar(f"E-mail de teste (certificado de {nome}) enviado para {remetente}.", "sucesso")
            messagebox.showinfo(
                "Teste enviado",
                f"Enviado para {remetente}, com o certificado de {nome}.\n\n"
                "Confira a caixa de entrada: o remetente que aparecer lá é a conta que vai "
                "enviar o lote. Se não for a esperada, use \"Desconectar\" e autorize a conta certa.",
            )
        elif tipo == "lote_ok":
            self._concluir_lote(evento[1])
        elif tipo == "erro":
            _, titulo, mensagem = evento
            self._var_status.set(f"{titulo}: falhou.")
            self._registrar(f"{titulo} (Gmail): {mensagem}", "erro")
            messagebox.showerror(titulo, mensagem)
        return True

    def _concluir_lote(self, resumo: envio.ResumoEnvio) -> None:
        linhas = [f"{resumo.enviados} e-mail(s) enviado(s)."]
        if resumo.pulados:
            linhas.append(f"{resumo.pulados} já tinham recebido (pulados).")
        if resumo.sem_email:
            linhas.append(f"{resumo.sem_email} sem e-mail (não enviados).")
        if resumo.erros:
            linhas.append(f"{len(resumo.erros)} falha(s) — rode de novo para tentar só essas:")
            linhas += [f"• {item.email}: {motivo}" for item, motivo in resumo.erros[:8]]
        if resumo.incertos:
            linhas.append(
                f"{len(resumo.incertos)} INCERTO(s): o Gmail não confirmou, mas o e-mail pode ter saído. "
                "Confira na pasta \"Enviados\" do Gmail. Eles não são reenviados sozinhos: ao clicar "
                "em Enviar de novo, o programa pergunta se deve incluí-los."
            )
            linhas += [f"• {item.email}" for item, _motivo in resumo.incertos[:8]]
        if resumo.incertos_de_fora:
            linhas.append(f"{resumo.incertos_de_fora} incerto(s) de tentativas anteriores ficaram de fora.")
        if resumo.cancelado:
            linhas.append(f"Cancelado: {resumo.restantes} ficaram pendentes.")
        if resumo.limite_atingido:
            quando = f" a partir de {_quando(resumo.libera_em)}" if resumo.libera_em else " mais tarde"
            if resumo.limite_gmail:
                linhas.append(
                    f"O Gmail recusou mais envios: a conta chegou ao limite dela. {resumo.restantes} "
                    "pendente(s), nenhum marcado como erro."
                )
            else:
                linhas.append(
                    f"Limite seguro de {envio.LIMITE_SEGURO_DIA} e-mails em 24 horas atingido: "
                    f"{resumo.restantes} pendente(s)."
                )
            linhas.append(
                f"Continue{quando}: abra esta execução e clique em Enviar — quem já recebeu é pulado."
            )
        linhas.append(f"Registro: {self._pasta / envio.ARQUIVO_LOG}" if self._pasta else "")
        texto = "\n".join(linha for linha in linhas if linha)
        self._var_status.set(linhas[0])
        nivel = (
            "aviso"
            if (resumo.erros or resumo.incertos or resumo.cancelado or resumo.limite_atingido)
            else "sucesso"
        )
        self._registrar(" ".join(texto.splitlines()), nivel)
        (messagebox.showwarning if nivel == "aviso" else messagebox.showinfo)("Envio concluído", texto)
        self._atualizar_contagem()
