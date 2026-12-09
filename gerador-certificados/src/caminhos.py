"""
caminhos.py
As duas raízes de arquivo do programa: recursos empacotados e dados do usuário.

Por que existe
--------------
    Num `.exe` do PyInstaller, `Path(__file__)` aponta para a pasta de
    extração (`sys._MEIPASS`), que é somente leitura e, no modo onefile,
    some ao fechar o programa. Por isso o programa separa:

    recurso(rel)       Arquivos que VÊM com o programa (modelo de exemplo,
                       LEIA-ME). Somente leitura. No `.exe` ficam em
                       `sys._MEIPASS`; em desenvolvimento, na raiz do projeto.

    dados_usuario()    Pasta gravável que persiste entre execuções:
                           Windows  %APPDATA%/GeradorCertificados
                           macOS    ~/Library/Application Support/GeradorCertificados
                           Linux    $XDG_CONFIG_HOME/GeradorCertificados
                                    (padrão ~/.config/GeradorCertificados)
                       Modelos, saída, fontes, config_evento.json e o token
                       do Gmail moram aqui. Nada é gravado ao lado do `.exe`.

    A variável de ambiente GERADOR_CERTIFICADOS_DADOS substitui a pasta de
    dados inteira (os testes usam isso para rodar numa pasta temporária).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Nome da pasta de dados, o mesmo em todos os sistemas operacionais.
NOME_APLICACAO = "GeradorCertificados"

# Variável de ambiente que substitui a pasta de dados.
VARIAVEL_PASTA_DADOS = "GERADOR_CERTIFICADOS_DADOS"

# Usada quando o sistema não informa onde fica a pasta de dados.
PASTA_FALLBACK = ".gerador_certificados"


def empacotado() -> bool:
    """True quando o programa roda de dentro de um executável do PyInstaller."""
    return bool(getattr(sys, "frozen", False)) and hasattr(sys, "_MEIPASS")


def raiz_recursos() -> Path:
    """
    Pasta-base dos recursos somente leitura.

    Returns:
        Path: `sys._MEIPASS` no executável; a raiz do projeto (a pasta que
        contém `src/`) em desenvolvimento.
    """
    if empacotado():
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parent.parent


def recurso(relativo: str | Path) -> Path:
    """
    Caminho de um arquivo empacotado com o programa (somente leitura).

    Args:
        relativo: Caminho relativo à raiz dos recursos, ex.: "templates".

    Returns:
        Path: Caminho absoluto. Pode não existir; quem chama confere.
    """
    return raiz_recursos() / Path(relativo)


def _pasta_dados_do_sistema() -> Path:
    """Calcula a pasta de dados padrão do sistema operacional, sem criar."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        if base:
            return Path(base) / NOME_APLICACAO
    elif sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / NOME_APLICACAO
    else:
        base = os.environ.get("XDG_CONFIG_HOME")
        if base:
            return Path(base) / NOME_APLICACAO
        return Path.home() / ".config" / NOME_APLICACAO

    return Path.home() / PASTA_FALLBACK


def caminho_dados_usuario() -> Path:
    """
    Caminho da pasta de dados do usuário, SEM criá-la.

    Returns:
        Path: A pasta indicada por GERADOR_CERTIFICADOS_DADOS, ou a padrão do
        sistema operacional.
    """
    substituta = os.environ.get(VARIAVEL_PASTA_DADOS, "").strip()
    if substituta:
        return Path(substituta)
    return _pasta_dados_do_sistema()


def dados_usuario(*partes: str) -> Path:
    """
    Pasta (ou subpasta) gravável de dados do usuário, criada se necessário.

    Args:
        *partes: Subpastas opcionais, ex.: dados_usuario("saida").

    Returns:
        Path: Caminho absoluto da pasta, já existente.

    Raises:
        OSError: Se o sistema não permitir criar a pasta.
    """
    pasta = caminho_dados_usuario().joinpath(*partes)
    pasta.mkdir(parents=True, exist_ok=True)
    return pasta
