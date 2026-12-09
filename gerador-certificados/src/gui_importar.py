"""
gui_importar.py
Aba "Importar modelo": transforma um PDF com marcadores "[...]" em modelo.

Fluxo
-----
    1. "Escolher PDF..." copia o arquivo para a pasta de modelos.
    2. Uma thread lê os marcadores (`marcadores.analisar_pdf`) e as fontes.
    3. A aba lista um marcador por linha, cada um com um seletor de campo já
       preenchido com a sugestão automática. Qualquer troca SALVA o JSON v2
       na hora (não existe botão "salvar" para esquecer de apertar).
    4. As fontes usadas são conferidas: sem o arquivo em `fontes/`, a aba
       avisa qual substituta será usada.
    5. PDF sem marcadores: a aba avisa e devolve o operador ao editor manual
       (aba "Editar Template").

A aba é independente da janela principal: conversa com ela por callbacks e
tem a própria fila/thread, com a mesma regra do resto da interface — a
thread de trabalho nunca toca em widget.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from . import armazenamento, marcadores, templates
from .trava_pdf import TRAVA_PDF

# Rótulos do seletor, na ordem de `CAMPOS_MARCADOR`.
_ROTULOS = [rotulo for rotulo, _ in marcadores.CAMPOS_MARCADOR.values()]
_CAMPO_POR_ROTULO = {rotulo: campo for campo, (rotulo, _) in marcadores.CAMPOS_MARCADOR.items()}

# Intervalo de leitura da fila enquanto a análise roda (ms).
_INTERVALO_FILA = 100


def _abrir_no_sistema(caminho: Path) -> None:
    """Abre uma pasta no explorador de arquivos do sistema."""
    if sys.platform == "win32":
        os.startfile(str(caminho))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(caminho)])
    else:
        subprocess.Popen(["xdg-open", str(caminho)])


def _mapeamento_salvo(caminho_json: Path, analise: marcadores.AnaliseModelo) -> dict[int, str]:
    """Recupera as escolhas de um JSON gerado antes por esta aba, se houver."""
    try:
        dados = json.loads(caminho_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if dados.get("origem") != "marcadores" or not isinstance(dados.get("marcadores"), dict):
        return {}
    escolhas: dict[int, str] = {}
    for marcador in analise.marcadores:
        salvo = dados["marcadores"].get(str(marcador.indice))
        if (
            isinstance(salvo, dict)
            and salvo.get("texto") == marcador.bruto
            and salvo.get("campo") in marcadores.CAMPOS_MARCADOR
        ):
            escolhas[marcador.indice] = salvo["campo"]
    return escolhas


class AbaImportarModelo(ttk.Frame):
    """
    A aba "Importar modelo".

    Args:
        pai: Notebook (ou frame) que recebe a aba.
        ao_modelo_salvo: Chamado com o nome do arquivo do modelo (ex.:
            "evento.pdf") quando o JSON é gravado; a janela principal usa
            para selecionar o modelo na geração.
        ao_sem_marcadores: Chamado com o nome do arquivo quando o PDF não tem
            marcadores; a janela principal abre o editor manual.
        registrar: Função de log da janela principal `(mensagem, nivel)`.
        ao_usar: Chamado pelo botão "Usar este modelo na geração".
    """

    def __init__(
        self,
        pai: tk.Misc,
        ao_modelo_salvo: Callable[[str], None],
        ao_sem_marcadores: Callable[[str], None],
        registrar: Callable[[str, str], None] | None = None,
        ao_usar: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(pai, padding=10)
        self._ao_modelo_salvo = ao_modelo_salvo
        self._ao_usar = ao_usar or ao_modelo_salvo
        self._ao_sem_marcadores = ao_sem_marcadores
        self._registrar = registrar or (lambda _m, _n="info": None)
        self._fila: queue.Queue[tuple[Any, ...]] = queue.Queue()
        self._analise: marcadores.AnaliseModelo | None = None
        self._caminho_pdf: Path | None = None
        self._variaveis: dict[int, tk.StringVar] = {}

        self._var_arquivo = tk.StringVar(value="Nenhum PDF escolhido.")
        self._var_status = tk.StringVar(value="")
        self._var_fontes = tk.StringVar(value="")
        self._var_aviso = tk.StringVar(value="")
        self._montar()

    # ------------------------------------------------------------------
    # Montagem
    # ------------------------------------------------------------------
    def _montar(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        ttk.Label(
            self,
            text=(
                "Escolha o PDF do certificado com os campos escritos entre colchetes, por "
                "exemplo [Nome do Participante] ou [Data de emissão]. O programa encontra os "
                "marcadores e sugere o que cada um é; confira e troque se precisar. "
                "Tudo é salvo automaticamente."
            ),
            wraplength=900,
            justify="left",
        ).grid(row=0, column=0, sticky="ew")

        topo = ttk.Frame(self)
        topo.grid(row=1, column=0, sticky="ew", pady=(10, 8))
        topo.columnconfigure(1, weight=1)
        self._botao_escolher = ttk.Button(topo, text="Escolher PDF...", command=self.escolher_pdf)
        self._botao_escolher.grid(row=0, column=0, sticky="w")
        ttk.Label(topo, textvariable=self._var_arquivo).grid(row=0, column=1, sticky="w", padx=(10, 0))

        # Lista rolável de marcadores.
        moldura = ttk.LabelFrame(self, text="Marcadores encontrados", padding=8)
        moldura.grid(row=2, column=0, sticky="nsew")
        moldura.columnconfigure(0, weight=1)
        moldura.rowconfigure(0, weight=1)
        self._canvas = tk.Canvas(moldura, highlightthickness=0, height=260)
        barra = ttk.Scrollbar(moldura, orient="vertical", command=self._canvas.yview)
        self._lista = ttk.Frame(self._canvas)
        self._lista.bind(
            "<Configure>", lambda _e: self._canvas.configure(scrollregion=self._canvas.bbox("all"))
        )
        self._janela_lista = self._canvas.create_window((0, 0), window=self._lista, anchor="nw")
        self._canvas.bind(
            "<Configure>", lambda e: self._canvas.itemconfigure(self._janela_lista, width=e.width)
        )
        self._canvas.configure(yscrollcommand=barra.set)
        self._canvas.grid(row=0, column=0, sticky="nsew")
        barra.grid(row=0, column=1, sticky="ns")

        ttk.Label(self, textvariable=self._var_aviso, foreground="#9a5b00", wraplength=900, justify="left").grid(
            row=3, column=0, sticky="ew", pady=(8, 0)
        )

        fontes = ttk.LabelFrame(self, text="Fontes", padding=8)
        fontes.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        fontes.columnconfigure(0, weight=1)
        ttk.Label(fontes, textvariable=self._var_fontes, wraplength=880, justify="left").grid(
            row=0, column=0, columnspan=3, sticky="ew"
        )
        ttk.Button(fontes, text="Abrir pasta de fontes", command=self._abrir_pasta_fontes).grid(
            row=1, column=0, sticky="w", pady=(6, 0)
        )
        ttk.Button(fontes, text="Verificar fontes de novo", command=self._atualizar_fontes).grid(
            row=1, column=1, sticky="w", padx=(8, 0), pady=(6, 0)
        )

        rodape = ttk.Frame(self)
        rodape.grid(row=5, column=0, sticky="ew", pady=(10, 0))
        rodape.columnconfigure(0, weight=1)
        ttk.Label(rodape, textvariable=self._var_status, foreground="#2e7d32").grid(row=0, column=0, sticky="w")
        self._botao_usar = ttk.Button(
            rodape, text="Usar este modelo na geração", command=self._usar_modelo, state="disabled"
        )
        self._botao_usar.grid(row=0, column=1, sticky="e")

    # ------------------------------------------------------------------
    # Ações
    # ------------------------------------------------------------------
    def escolher_pdf(self) -> None:
        """Pede o PDF, copia para a pasta de modelos e inicia a análise."""
        origem = filedialog.askopenfilename(
            title="Escolher o PDF do certificado", filetypes=(("PDF", "*.pdf"),)
        )
        if origem:
            self.importar(Path(origem))

    def importar(self, origem: Path) -> None:
        """
        Copia `origem` para a pasta de modelos e analisa os marcadores.

        Um JSON de mesmo nome ao lado do PDF (feito no editor manual) vem
        junto; se o PDF também tiver marcadores, a aba pergunta qual usar.
        """
        try:
            pasta = armazenamento.obter_pasta_modelos()
        except OSError as erro:
            messagebox.showerror("Não foi possível importar", f"Pasta de modelos indisponível:\n{erro}")
            return

        destino = pasta / origem.name
        mesmo = destino.exists() and destino.resolve() == origem.resolve()
        if destino.exists() and not mesmo:
            if not messagebox.askyesno(
                "Modelo já existe",
                f"Já existe um modelo chamado '{destino.name}'.\n\nSubstituir pelo arquivo escolhido?",
            ):
                return
        try:
            if not mesmo:
                shutil.copy2(origem, destino)
            json_origem = origem.with_suffix(".json")
            if json_origem.is_file() and json_origem.resolve() != destino.with_suffix(".json").resolve():
                shutil.copy2(json_origem, destino.with_suffix(".json"))
        except OSError as erro:
            messagebox.showerror("Não foi possível importar", f"Falha ao copiar o arquivo:\n{erro}")
            return

        armazenamento.registrar_caminho_recente("modelo", destino)
        self._caminho_pdf = destino
        self._var_arquivo.set(f"{destino.name}  —  analisando...")
        self._var_status.set("")
        self._botao_escolher.configure(state="disabled")
        self._limpar_lista()

        def trabalho() -> None:
            try:
                with TRAVA_PDF:
                    analise = marcadores.analisar_pdf(destino)
                self._fila.put(("ok", analise))
            except Exception as erro:  # noqa: BLE001 - vira mensagem na tela
                self._fila.put(("erro", f"{type(erro).__name__}: {erro}"))

        threading.Thread(target=trabalho, name="analisar-marcadores", daemon=True).start()
        self.after(_INTERVALO_FILA, self._ler_fila)

    def _ler_fila(self) -> None:
        try:
            evento = self._fila.get_nowait()
        except queue.Empty:
            self.after(_INTERVALO_FILA, self._ler_fila)
            return
        self._botao_escolher.configure(state="normal")
        if evento[0] == "erro":
            self._var_arquivo.set("Falha ao ler o PDF.")
            messagebox.showerror("Não foi possível ler o PDF", evento[1])
            return
        self._ao_analisar(evento[1])

    def _ao_analisar(self, analise: marcadores.AnaliseModelo) -> None:
        assert self._caminho_pdf is not None
        self._analise = analise
        nome = self._caminho_pdf.name
        total = len(analise.marcadores)
        self._var_arquivo.set(f"{nome}  —  {total} marcador(es) encontrado(s)")

        if total == 0:
            self._var_status.set("")
            self._botao_usar.configure(state="disabled")
            messagebox.showinfo(
                "Nenhum marcador encontrado",
                f"'{nome}' não tem nenhum campo entre colchetes, como [Nome do Participante].\n\n"
                "O modelo foi importado e o editor manual vai abrir para você posicionar os "
                "campos à mão.",
            )
            self._ao_sem_marcadores(nome)
            return

        caminho_json = self._caminho_pdf.with_suffix(".json")
        escolhas = _mapeamento_salvo(caminho_json, analise)
        if caminho_json.exists() and not escolhas:
            usar_marcadores = messagebox.askyesno(
                "Já existe um JSON para este modelo",
                f"'{caminho_json.name}' já tem posições feitas no editor manual.\n\n"
                "Sim = refazer o modelo pelos marcadores do PDF (o JSON atual vira .json.bak).\n"
                "Não = manter o JSON atual e não usar os marcadores.",
            )
            if not usar_marcadores:
                self._var_status.set("JSON existente mantido.")
                self._botao_usar.configure(state="normal")
                self._ao_modelo_salvo(nome)
                return

        self._montar_lista(analise, escolhas)
        self._salvar()

    # ------------------------------------------------------------------
    # Lista de marcadores
    # ------------------------------------------------------------------
    def _limpar_lista(self) -> None:
        for filho in self._lista.winfo_children():
            filho.destroy()
        self._variaveis.clear()
        self._var_fontes.set("")
        self._var_aviso.set("")

    def _montar_lista(self, analise: marcadores.AnaliseModelo, escolhas: dict[int, str]) -> None:
        self._limpar_lista()
        self._lista.columnconfigure(2, weight=1)
        for coluna, titulo in enumerate(("Marcador no PDF", "É o campo", "Detalhes")):
            ttk.Label(self._lista, text=titulo, font=("Segoe UI", 9, "bold")).grid(
                row=0, column=coluna, sticky="w", padx=(0, 12), pady=(0, 4)
            )
        for linha, marcador in enumerate(analise.marcadores, start=1):
            campo = escolhas.get(marcador.indice, marcador.sugestao)
            variavel = tk.StringVar(value=marcadores.CAMPOS_MARCADOR[campo][0])
            self._variaveis[marcador.indice] = variavel
            ttk.Label(self._lista, text=marcador.bruto).grid(row=linha, column=0, sticky="w", padx=(0, 12), pady=2)
            combo = ttk.Combobox(self._lista, textvariable=variavel, values=_ROTULOS, state="readonly", width=28)
            combo.grid(row=linha, column=1, sticky="w", padx=(0, 12), pady=2)
            combo.bind("<<ComboboxSelected>>", lambda _e: self._salvar())
            detalhe = (
                f"{marcador.fonte or '?'} {marcador.tamanho:.1f} pt"
                f"{', negrito' if marcador.negrito else ''} — parágrafo {marcador.paragrafo + 1}"
                f"{', quebrado em ' + str(len(marcador.linhas)) + ' linhas' if len(marcador.linhas) > 1 else ''}"
            )
            ttk.Label(self._lista, text=detalhe, foreground="#666666").grid(row=linha, column=2, sticky="w", pady=2)

    def _mapeamento_atual(self) -> dict[int, str]:
        return {
            indice: _CAMPO_POR_ROTULO.get(variavel.get(), "ignorar")
            for indice, variavel in self._variaveis.items()
        }

    def _salvar(self) -> None:
        """Grava o JSON v2 com o mapeamento atual e atualiza avisos e fontes."""
        if self._analise is None or self._caminho_pdf is None:
            return
        mapeamento = self._mapeamento_atual()
        try:
            with TRAVA_PDF:
                caminho = templates.salvar_config_por_marcadores(
                    self._caminho_pdf, mapeamento, analise=self._analise
                )
        except Exception as erro:  # noqa: BLE001
            messagebox.showerror("Não foi possível salvar o modelo", f"{type(erro).__name__}: {erro}")
            return

        ignorados = [m.bruto for m in self._analise.marcadores if mapeamento.get(m.indice) == "ignorar"]
        campos = [c for c in mapeamento.values() if c != "ignorar"]
        repetidos = sorted({c for c in campos if campos.count(c) > 1 and c != "nome"})
        avisos = []
        if ignorados:
            avisos.append(
                "Marcadores ignorados continuam aparecendo no certificado como estão: "
                + ", ".join(ignorados)
            )
        if "nome" not in campos:
            avisos.append("Nenhum marcador foi associado ao nome do participante.")
        if repetidos:
            avisos.append("Campos usados em mais de um marcador (confira): " + ", ".join(repetidos))
        self._var_aviso.set("\n".join(avisos))

        self._atualizar_fontes()
        self._var_status.set(f"Salvo automaticamente: {Path(caminho).name}")
        self._botao_usar.configure(state="normal")
        self._registrar(f"Modelo por marcadores salvo: {Path(caminho).name}.", "sucesso")
        self._ao_modelo_salvo(self._caminho_pdf.name)

    def _atualizar_fontes(self) -> None:
        """Mostra, para cada fonte dos parágrafos com marcadores, o arquivo ou a substituta."""
        if self._analise is None:
            return
        paragrafos = {m.paragrafo for m in self._analise.marcadores}
        linhas: list[str] = []
        vistos: set[tuple[str, str | None]] = set()
        for paragrafo in self._analise.paragrafos:
            if paragrafo.indice not in paragrafos:
                continue
            chave = (paragrafo.fonte, paragrafo.fonte_negrito)
            if chave in vistos:
                continue
            vistos.add(chave)
            with TRAVA_PDF:  # abre os arquivos de fonte com o PyMuPDF
                resolvidas = marcadores.resolver_fontes(paragrafo.fonte, paragrafo.fonte_negrito, paragrafo.serifada)
            if resolvidas.arquivo_regular is not None:
                linhas.append(f"✓ {paragrafo.fonte}: {resolvidas.arquivo_regular}")
                if resolvidas.arquivo_negrito is not None:
                    linhas.append(f"✓ {paragrafo.fonte_negrito}: {resolvidas.arquivo_negrito}")
            elif not resolvidas.avisos:
                linhas.append(f"✓ {paragrafo.fonte}: fonte-padrão do PDF (embutida no programa)")
            linhas.extend(f"⚠ {aviso}" for aviso in resolvidas.avisos)
        self._var_fontes.set("\n".join(linhas) or "Nenhuma fonte a conferir.")

    def _abrir_pasta_fontes(self) -> None:
        try:
            _abrir_no_sistema(marcadores.pasta_fontes_usuario())
        except OSError as erro:
            messagebox.showerror("Não foi possível abrir a pasta", str(erro))

    def _usar_modelo(self) -> None:
        if self._caminho_pdf is not None:
            self._ao_usar(self._caminho_pdf.name)
