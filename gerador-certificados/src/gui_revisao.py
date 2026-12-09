"""
gui_revisao.py
Janela "Conferir antes de gerar".

Mostra, antes de qualquer certificado ser gravado:
    1. a frase do certificado renderizada com um nome de exemplo (o nome
       incluído mais longo, que é o que mais testa o espaço do modelo);
    2. a tabela "nome na planilha -> nome no certificado", e-mail e status
       (ok / sem e-mail / e-mail inválido / duplicado), com edição de nome e
       e-mail e a caixa de incluir/excluir;
    3. o botão de confirmar.

A padronização de nomes é uma caixa visível na própria janela.
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from collections.abc import Callable
from dataclasses import replace
from tkinter import messagebox, ttk
from typing import Any

import pymupdf

from . import gerador, revisao
from .dados import Participante
from .templates import Modelo
from .trava_pdf import TRAVA_PDF

_LARGURA_EXEMPLO = 900
_INTERVALO_FILA = 100

_MARCA = {True: "☑", False: "☐"}
_CORES_STATUS = {
    revisao.STATUS_OK: "#1b5e20",
    revisao.STATUS_SEM_EMAIL: "#8d6e63",
    revisao.STATUS_EMAIL_INVALIDO: "#b71c1c",
    revisao.STATUS_DUPLICADO: "#e65100",
}


def area_da_frase(modelo: Modelo, pagina: pymupdf.Page) -> pymupdf.Rect:
    """
    Região da página com o texto que leva o nome do participante.

    Args:
        modelo: Modelo em uso.
        pagina: Página do certificado gerado.

    Returns:
        pymupdf.Rect: Área a recortar (a página inteira se não achar).
    """
    margem = 12.0
    if modelo.versao == 2:
        for bloco in modelo.blocos.values():
            if "{nome}" not in str(bloco.get("texto", "")):
                continue
            if bloco.get("tipo") == "paragrafo":
                caixas = [pymupdf.Rect(bloco.get("retangulo", [0, 0, 0, 0])[:4])]
                caixas += [pymupdf.Rect(area[:4]) for area in bloco.get("areas_remocao", [])]
                area = caixas[0]
                for caixa in caixas[1:]:
                    area |= caixa
            else:
                tamanho = float(bloco.get("tamanho", 14.0))
                y = float(bloco.get("y", 0.0))
                area = pymupdf.Rect(0, y - tamanho, pagina.rect.width, y + 2 * tamanho)
            return (area + (-margem, -margem, margem, margem)) & pagina.rect
    campo = modelo.campos.get("nome") if modelo.campos else None
    if campo:
        tamanho = float(campo.get("tamanho", 14.0))
        y = float(campo.get("y", 0.0))
        return pymupdf.Rect(0, y - tamanho, pagina.rect.width, y + 2 * tamanho) & pagina.rect
    return pagina.rect


def renderizar_exemplo(
    modelo: Modelo,
    config: gerador.ConfiguracaoGeracao,
    participante: Participante,
    criar_pasta: Callable[[], Any],
    descartar_pasta: Callable[[Any], None],
) -> Any:
    """
    Gera UM certificado numa pasta de prévia e devolve a imagem da frase.

    Returns:
        PIL.Image.Image: Recorte da frase com o nome.

    Raises:
        Exception: O erro da geração (ex.: nome que não cabe nem no piso).
    """
    from PIL import Image

    pasta = criar_pasta()
    try:
        config_local = replace(config, pasta_saida=str(pasta), pasta_por_execucao=False)
        # Uma prévia da janela principal pode estar rodando (ver `trava_pdf`).
        with TRAVA_PDF:
            caminho = gerador.gerar_certificado(participante, modelo, config_local)
            with pymupdf.open(caminho) as documento:
                pagina = documento.load_page(0)
                recorte = area_da_frase(modelo, pagina)
                zoom = min(3.0, _LARGURA_EXEMPLO / max(1.0, recorte.width))
                pixmap = pagina.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=recorte, alpha=False)
                return Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
    finally:
        descartar_pasta(pasta)


class JanelaRevisao(tk.Toplevel):
    """
    Janela modal de conferência do lote.

    Args:
        pai: Janela principal.
        participantes: Participantes que passaram nos filtros.
        modelo: Modelo já preparado para a geração.
        config: Configuração da geração.
        padronizar: Estado inicial da caixa "Padronizar nomes".
        ao_confirmar: Recebe `(participantes_confirmados, padronizar)`.
        criar_pasta / descartar_pasta: Pasta de prévia (dentro da pasta de
            dados do usuário, nunca na pasta temporária do sistema).
        image_tk: Módulo `PIL.ImageTk` (carregado pela janela principal).
    """

    def __init__(
        self,
        pai: tk.Misc,
        participantes: list[Participante],
        modelo: Modelo,
        config: gerador.ConfiguracaoGeracao,
        padronizar: bool,
        ao_confirmar: Callable[[list[Participante], bool], None],
        criar_pasta: Callable[[], Any],
        descartar_pasta: Callable[[Any], None],
        image_tk: Any,
    ) -> None:
        super().__init__(pai)
        self.title("Conferir antes de gerar")
        self.geometry("1050x760")
        self.minsize(820, 560)
        self.transient(pai)

        self._modelo = modelo
        self._config = config
        self._ao_confirmar = ao_confirmar
        self._criar_pasta = criar_pasta
        self._descartar_pasta = descartar_pasta
        self._image_tk = image_tk
        self._foto: Any = None
        self._fila: queue.Queue[tuple[Any, ...]] = queue.Queue()
        self._geracao_exemplo = 0
        self._exemplo_em_andamento = False

        self._var_padronizar = tk.BooleanVar(value=padronizar)
        self._var_exemplo = tk.StringVar(value="Gerando o exemplo...")
        self._var_resumo = tk.StringVar(value="")
        self._linhas = revisao.montar_revisao(participantes, padronizar)

        self._montar()
        self._preencher_tabela()
        self._atualizar_exemplo()
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.grab_set()
        self.focus_set()

    # ------------------------------------------------------------------
    def _montar(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        quadro_exemplo = ttk.LabelFrame(self, text="1. Como a frase vai sair", padding=8)
        quadro_exemplo.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 6))
        quadro_exemplo.columnconfigure(0, weight=1)
        self._rotulo_imagem = ttk.Label(quadro_exemplo, anchor="center")
        self._rotulo_imagem.grid(row=0, column=0, sticky="ew")
        ttk.Label(quadro_exemplo, textvariable=self._var_exemplo, foreground="#555555").grid(
            row=1, column=0, sticky="w", pady=(4, 0)
        )

        quadro_tabela = ttk.LabelFrame(self, text="2. Quem vai receber", padding=8)
        quadro_tabela.grid(row=1, column=0, sticky="nsew", padx=10, pady=6)
        quadro_tabela.columnconfigure(0, weight=1)
        quadro_tabela.rowconfigure(1, weight=1)

        topo = ttk.Frame(quadro_tabela)
        topo.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        ttk.Checkbutton(
            topo,
            text="Padronizar nomes (ex.: “JOÃO DA SILVA” → “João da Silva”)",
            variable=self._var_padronizar,
            command=self._ao_trocar_padronizacao,
        ).pack(side="left")
        ttk.Label(
            topo,
            text="Duplo clique ou Enter: corrigir nome/e-mail  •  Espaço: incluir/excluir",
            foreground="#666666",
        ).pack(side="right")

        colunas = ("incluir", "original", "final", "email", "status")
        self._tabela = ttk.Treeview(quadro_tabela, columns=colunas, show="headings", selectmode="extended")
        for coluna, titulo, largura, esticar in (
            ("incluir", "Incluir", 60, False),
            ("original", "Nome na planilha", 230, True),
            ("final", "Nome no certificado", 230, True),
            ("email", "E-mail", 230, True),
            ("status", "Status", 260, True),
        ):
            self._tabela.heading(coluna, text=titulo)
            self._tabela.column(coluna, width=largura, stretch=esticar, anchor="center" if coluna == "incluir" else "w")
        for status, cor in _CORES_STATUS.items():
            self._tabela.tag_configure(status, foreground=cor)
        self._tabela.tag_configure("excluido", foreground="#9e9e9e")
        barra = ttk.Scrollbar(quadro_tabela, orient="vertical", command=self._tabela.yview)
        self._tabela.configure(yscrollcommand=barra.set)
        self._tabela.grid(row=1, column=0, sticky="nsew")
        barra.grid(row=1, column=1, sticky="ns")
        self._tabela.bind("<Double-1>", self._ao_duplo_clique)
        self._tabela.bind("<Return>", lambda _e: self._editar_selecionada())
        self._tabela.bind("<space>", lambda _e: self._alternar_selecionadas())

        botoes_tabela = ttk.Frame(quadro_tabela)
        botoes_tabela.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Button(botoes_tabela, text="Corrigir selecionado...", command=self._editar_selecionada).pack(side="left")
        ttk.Button(botoes_tabela, text="Incluir/excluir selecionados", command=self._alternar_selecionadas).pack(
            side="left", padx=(6, 0)
        )

        rodape = ttk.Frame(self, padding=(10, 4, 10, 10))
        rodape.grid(row=2, column=0, sticky="ew")
        rodape.columnconfigure(0, weight=1)
        ttk.Label(rodape, textvariable=self._var_resumo, wraplength=640, justify="left").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Button(rodape, text="Cancelar", command=self.destroy).grid(row=0, column=1, padx=(6, 0))
        self._botao_confirmar = ttk.Button(rodape, text="Confirmar", command=self._confirmar, style="Primario.TButton")
        self._botao_confirmar.grid(row=0, column=2, padx=(6, 0))

    # ------------------------------------------------------------------
    # Tabela
    # ------------------------------------------------------------------
    def _preencher_tabela(self) -> None:
        selecionadas = set(self._tabela.selection())
        self._tabela.delete(*self._tabela.get_children())
        for indice, linha in enumerate(self._linhas):
            tags = (linha.status,) if linha.incluir else ("excluido",)
            status = linha.status + (f" — {linha.detalhe}" if linha.detalhe and linha.status != revisao.STATUS_OK else "")
            iid = str(indice)
            self._tabela.insert(
                "", "end", iid=iid, tags=tags,
                values=(_MARCA[linha.incluir], linha.nome_original, linha.nome_final, linha.email or "—", status),
            )
            if iid in selecionadas:
                self._tabela.selection_add(iid)
        self._atualizar_resumo()

    def _atualizar_resumo(self) -> None:
        contagem = revisao.resumo(self._linhas)
        partes = [f"{contagem['incluidos']} de {contagem['total']} serão gerados."]
        if contagem["sem_email"]:
            partes.append(f"{contagem['sem_email']} sem e-mail")
        if contagem["invalidos"]:
            partes.append(f"{contagem['invalidos']} com e-mail inválido")
        if contagem["duplicados"]:
            partes.append(f"{contagem['duplicados']} com e-mail repetido")
        self._var_resumo.set("  •  ".join(partes))
        n = contagem["incluidos"]
        self._botao_confirmar.configure(
            text=f"Confirmar e gerar {n} certificado(s)", state="normal" if n else "disabled"
        )

    def _ao_duplo_clique(self, evento: Any) -> None:
        iid = self._tabela.identify_row(evento.y)
        if not iid:
            return
        if self._tabela.identify_column(evento.x) == "#1":
            self._alternar([int(iid)])
        else:
            self._editar(int(iid))

    def _alternar_selecionadas(self) -> str:
        self._alternar([int(iid) for iid in self._tabela.selection()])
        return "break"

    def _alternar(self, indices: list[int]) -> None:
        for indice in indices:
            self._linhas[indice].incluir = not self._linhas[indice].incluir
        revisao.recalcular(self._linhas)
        self._preencher_tabela()
        self._atualizar_exemplo()

    def _editar_selecionada(self) -> None:
        selecao = self._tabela.selection()
        if selecao:
            self._editar(int(selecao[0]))

    def _editar(self, indice: int) -> None:
        linha = self._linhas[indice]
        janela = tk.Toplevel(self)
        janela.title("Corrigir participante")
        janela.transient(self)
        janela.resizable(False, False)
        quadro = ttk.Frame(janela, padding=12)
        quadro.pack(fill="both", expand=True)
        ttk.Label(quadro, text=f"Na planilha: {linha.nome_original}", foreground="#666666").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 8)
        )
        var_nome = tk.StringVar(value=linha.nome_final)
        var_email = tk.StringVar(value=linha.email)
        ttk.Label(quadro, text="Nome no certificado:").grid(row=1, column=0, sticky="w")
        entrada_nome = ttk.Entry(quadro, textvariable=var_nome, width=48)
        entrada_nome.grid(row=1, column=1, sticky="ew", pady=2)
        ttk.Label(quadro, text="E-mail:").grid(row=2, column=0, sticky="w")
        ttk.Entry(quadro, textvariable=var_email, width=48).grid(row=2, column=1, sticky="ew", pady=2)

        def fechar(_evento: Any = None) -> None:
            # O grab volta para a revisão: sem isso, a janela principal
            # ficaria clicável (e "Gerar" abriria uma segunda revisão).
            janela.grab_release()
            janela.destroy()
            if self.winfo_exists():
                self.grab_set()

        def salvar(_evento: Any = None) -> None:
            revisao.editar(linha, nome=var_nome.get(), email=var_email.get())
            revisao.recalcular(self._linhas)
            fechar()
            self._preencher_tabela()
            self._atualizar_exemplo()

        botoes = ttk.Frame(quadro)
        botoes.grid(row=3, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(botoes, text="Cancelar", command=fechar).pack(side="right")
        ttk.Button(botoes, text="Salvar", command=salvar).pack(side="right", padx=(0, 6))
        janela.protocol("WM_DELETE_WINDOW", fechar)
        janela.bind("<Return>", salvar)
        janela.bind("<Escape>", fechar)
        entrada_nome.focus_set()
        janela.grab_set()

    def _ao_trocar_padronizacao(self) -> None:
        revisao.recalcular(self._linhas, padronizar=self._var_padronizar.get())
        self._preencher_tabela()
        self._atualizar_exemplo()

    # ------------------------------------------------------------------
    # Exemplo renderizado
    # ------------------------------------------------------------------
    def _atualizar_exemplo(self) -> None:
        """
        Pede um exemplo novo com a lista atual.

        Um exemplo por vez: o PyMuPDF não pode ser usado por duas threads ao
        mesmo tempo, e cada clique em incluir/excluir pede um exemplo novo.
        Se já há um em andamento, este só marca que, ao terminar, é preciso
        gerar de novo (com a lista de então). Assim também existe um único
        laço de leitura da fila, que para quando o último exemplo chega.
        """
        incluidas = [linha for linha in self._linhas if linha.incluir] or self._linhas
        if not incluidas:
            self._var_exemplo.set("Nenhum participante para mostrar.")
            return
        self._geracao_exemplo += 1
        if self._exemplo_em_andamento:
            self._var_exemplo.set("Atualizando o exemplo...")
            return
        self._iniciar_exemplo()

    def _iniciar_exemplo(self) -> None:
        incluidas = [linha for linha in self._linhas if linha.incluir] or self._linhas
        exemplo = max(incluidas, key=lambda linha: len(linha.nome_final))
        participante = exemplo.para_participante()
        geracao = self._geracao_exemplo
        self._exemplo_em_andamento = True
        self._var_exemplo.set(f"Gerando o exemplo com “{participante.nome}”...")

        def trabalho() -> None:
            try:
                imagem = renderizar_exemplo(
                    self._modelo, self._config, participante, self._criar_pasta, self._descartar_pasta
                )
                self._fila.put(("ok", geracao, imagem, participante.nome))
            except Exception as erro:  # noqa: BLE001 - vira aviso na janela
                self._fila.put(("erro", geracao, f"{type(erro).__name__}: {erro}", participante.nome))

        threading.Thread(target=trabalho, name="exemplo-revisao", daemon=True).start()
        self.after(_INTERVALO_FILA, self._ler_fila)

    def _ler_fila(self) -> None:
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        try:
            tipo, geracao, carga, nome = self._fila.get_nowait()
        except queue.Empty:
            self.after(_INTERVALO_FILA, self._ler_fila)
            return
        self._exemplo_em_andamento = False
        if geracao != self._geracao_exemplo:
            # A lista mudou enquanto este exemplo era gerado.
            self._iniciar_exemplo()
            return
        if tipo == "erro":
            self._foto = None
            self._rotulo_imagem.configure(image="")
            self._var_exemplo.set(f"⚠ O certificado de “{nome}” não pôde ser gerado: {carga}")
            return
        self._foto = self._image_tk.PhotoImage(carga)
        self._rotulo_imagem.configure(image=self._foto)
        self._var_exemplo.set(f"Exemplo com o nome mais longo da lista: “{nome}”.")

    # ------------------------------------------------------------------
    def _confirmar(self) -> None:
        confirmados = revisao.participantes_confirmados(self._linhas)
        if not confirmados:
            return
        problemas = [
            linha for linha in self._linhas
            if linha.incluir and linha.status in (revisao.STATUS_EMAIL_INVALIDO, revisao.STATUS_DUPLICADO)
        ]
        if problemas and not messagebox.askyesno(
            "Confirmar mesmo assim?",
            f"{len(problemas)} pessoa(s) incluída(s) com e-mail inválido ou repetido.\n\n"
            "Os certificados serão gerados, mas o envio por e-mail pode falhar ou ir para a "
            "mesma caixa. Gerar mesmo assim?",
            parent=self,
        ):
            return
        padronizar = self._var_padronizar.get()
        self.destroy()
        self._ao_confirmar(confirmados, padronizar)
