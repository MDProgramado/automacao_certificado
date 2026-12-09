#!/usr/bin/env bash
# ============================================================================
# build.sh — Constrói o executável do Gerador de Certificados (Linux/macOS).
#
# Uso:
#     ./scripts/build.sh
#
# Resultado:
#     dist/GeradorCertificados/GeradorCertificados
#
# Pré-requisitos:
#     python -m pip install -r requirements-dev.txt
#
# Observação: o atalho de Área de Trabalho (instalar_atalho.bat) é apenas
# para Windows. Nesta plataforma a distribuição é a pasta
# dist/GeradorCertificados/ inteira.
# ============================================================================
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$RAIZ"

# Python 3 no PATH: python3 na maioria das plataformas, python em outras.
if [ -n "${PYTHON:-}" ]; then
    PY="$PYTHON"
elif command -v python3 >/dev/null 2>&1; then
    PY="python3"
else
    PY="python"
fi

if ! command -v "$PY" >/dev/null 2>&1; then
    echo "[ERRO] Python nao encontrado no PATH." >&2
    echo "       Instale o Python 3.10+ e tente de novo." >&2
    exit 1
fi

if ! "$PY" -m PyInstaller --version >/dev/null 2>&1; then
    echo "[ERRO] PyInstaller nao instalado." >&2
    echo "       Instale as dependencias de desenvolvimento com:" >&2
    echo "           $PY -m pip install -r requirements-dev.txt" >&2
    exit 1
fi

# O .ico é gerado uma vez; depois disso o build o reutiliza.
if [ ! -f "assets/icone.ico" ]; then
    echo "Gerando o icone em assets/icone.ico ..."
    "$PY" scripts/gerar_icone.py
fi

echo
echo "Construindo dist/GeradorCertificados/ ..."
echo
"$PY" -m PyInstaller --noconfirm --onedir --windowed \
    --name "GeradorCertificados" \
    --icon assets/icone.ico \
    --exclude-module numba --exclude-module llvmlite \
    --hidden-import openpyxl --hidden-import PIL.ImageTk \
    --collect-submodules openpyxl main.py

cp -f "assets/icone.ico" "dist/GeradorCertificados/icone.ico"
cp -f "assets/leia-me_distribuicao.txt" "dist/GeradorCertificados/"

echo
echo "[OK] Build concluido: $RAIZ/dist/GeradorCertificados/GeradorCertificados"
echo
echo "Para distribuir, envie a pasta dist/GeradorCertificados inteira."
