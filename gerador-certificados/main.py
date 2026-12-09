"""
main.py
Ponto de entrada do gerador de certificados.

Responsabilidades:
    - preparar a pasta de dados do usuário (e as subpastas `modelos/`,
      `saida/`, `fontes/` e `assinaturas/`), migrando o que já existia na
      pasta `templates/` do projeto;
    - garantir o modelo de exemplo da primeira execução (só quando a pasta
      de modelos está vazia);
    - configurar o logging em stderr (INFO, ou DEBUG com `GERADOR_DEBUG=1`);
    - iniciar a interface por `src.gui.iniciar_app()`;
    - traduzir qualquer falha em uma mensagem compreensível, sem esconder o
      traceback do console.

Códigos de saída:
    0   — a janela foi fechada normalmente;
    1   — erro inesperado (o traceback completo vai para o console);
    130 — execução interrompida com Ctrl+C.

Uso:
    python main.py
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from src import armazenamento  # noqa: E402 - import após o ajuste do caminho

# Nenhum caminho de arquivo é calculado a partir de `__file__` aqui: o ajuste
# acima só serve ao `import` de `src` em desenvolvimento. Recursos empacotados
# e dados do usuário vêm de `src.caminhos` (recurso / dados_usuario).

# Nível de log padrão; `GERADOR_DEBUG=1` sobe para DEBUG.
NIVEL_PADRAO = logging.INFO
NIVEL_DEBUG = logging.DEBUG

# Texto exibido na caixa de erro quando algo dá errado.
MENSAGEM_ERRO_AMIGAVEL = "Erro inesperado. Veja o console para detalhes."

# Título da janela de erro.
TITULO_ERRO = "Gerador de Certificados"

# Registro usado por todo o ponto de entrada.
log = logging.getLogger("gerador_certificados")


def _debug_ativado() -> bool:
    """
    Diz se a variável de ambiente `GERADOR_DEBUG` pede log detalhado.

    Returns:
        bool: True quando `GERADOR_DEBUG=1`.
    """
    return os.environ.get("GERADOR_DEBUG", "").strip() == "1"


def _configurar_logging() -> None:
    """
    Configura o logging básico em stderr.

    O formato é curto (hora, nível, módulo) porque a saída vai para o console
    ao lado do traceback: o usuário precisa achar rápido a linha do erro.
    """
    nivel = NIVEL_DEBUG if _debug_ativado() else NIVEL_PADRAO
    logging.basicConfig(
        stream=sys.stderr,
        level=nivel,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    if nivel == NIVEL_DEBUG:
        log.debug("GERADOR_DEBUG=1: log detalhado ativado.")


def _preparar_dados() -> Path:
    """
    Cria a pasta de dados do usuário e suas subpastas.

    A pasta de dados fica fora do projeto de propósito: num `.exe` empacotado
    com PyInstaller, a pasta de instalação é somente-leitura e o conteúdo ao
    lado do executável é extraído para um diretório temporário a cada start.
    Ver `src.armazenamento` para os caminhos por sistema operacional.

    A chamada a `obter_pasta_modelos()` também copia o modelo de
    `templates/` para a pasta de dados quando ela ainda não tem modelos.

    Returns:
        Path: A pasta de dados, com as subpastas já criadas.

    Raises:
        OSError: Se o sistema não permitir criar a pasta (permissão, disco).
    """
    pasta = armazenamento.obter_pasta_dados()
    log.info("Pasta de dados: %s", pasta)

    modelos = armazenamento.obter_pasta_modelos()
    log.debug("Pasta de modelos: %s", modelos)

    return pasta


def _mostrar_erro(erro: BaseException) -> None:
    """
    Mostra o erro na tela e garante que ele também fique no console.

    Se o próprio Tkinter estiver indisponível, o erro vai só para o console:
    é melhor um traceback sem caixa de diálogo do que um traceback com uma
    segunda exceção por causa da caixa de diálogo.

    Args:
        erro: Exceção que derrubou a aplicação.
    """
    log.exception("Falha inesperada ao rodar o gerador de certificados.")

    try:
        from tkinter import messagebox  # import tardio: só no caminho do erro
    except Exception:  # noqa: BLE001 - sem Tkinter, resta o console
        print(f"[ERRO] {MENSAGEM_ERRO_AMIGAVEL}", file=sys.stderr)
        return

    try:
        messagebox.showerror(
            TITULO_ERRO,
            f"{MENSAGEM_ERRO_AMIGAVEL}\n\n"
            f"{type(erro).__name__}: {erro}",
        )
    except Exception as falha:  # noqa: BLE001 - a caixa pode não abrir
        log.warning("Não foi possível abrir a caixa de erro: %s", falha)
        print(f"[ERRO] {MENSAGEM_ERRO_AMIGAVEL}", file=sys.stderr)


def main() -> int:
    """
    Prepara o ambiente e abre a interface gráfica.

    Returns:
        int: Código de saída do processo (0 = sucesso, 1 = erro, 130 = Ctrl+C).
    """
    _configurar_logging()

    try:
        _preparar_dados()
    except OSError as erro:
        # Sem a pasta de dados o programa não serve para nada, e nem dá para
        # abrir a janela para avisar: o erro vai direto para o console.
        log.exception("Não foi possível preparar a pasta de dados do usuário.")
        print(f"[ERRO] Falha ao criar a pasta de dados do usuário: {erro}", file=sys.stderr)
        return 1

    # Modelo de exemplo do primeiro uso: criado só se a pasta de modelos
    # estiver vazia. A função já engole a falha e registra em stderr — um
    # exemplo perdido não pode impedir a interface de abrir.
    armazenamento.garantir_modelo_exemplo()

    try:
        # O `import` fica dentro do `try` de propósito: uma dependência
        # faltando (tkinter, PyMuPDF) é justamente o tipo de erro que o
        # usuário precisa ver com uma mensagem, não um traceback cru.
        from src.gui import iniciar_app

        iniciar_app()
    except KeyboardInterrupt:
        # Ctrl+C: o usuário pediu para sair, não é erro. 130 é o código
        # convencionado para "interrompido por sinal". Silencioso, por
        # definição — nada é impresso.
        return 130
    except Exception as erro:  # noqa: BLE001 - última linha de defesa
        # Um `SystemExit` da própria GUI (ambiente inválido) não entra aqui:
        # ele não é `Exception` e segue o seu próprio código de saída.
        _mostrar_erro(erro)
        return 1

    log.info("Aplicação encerrada sem erros.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
