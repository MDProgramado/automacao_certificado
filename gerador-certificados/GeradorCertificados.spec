# -*- mode: python ; coding: utf-8 -*-
"""
GeradorCertificados.spec — receita do PyInstaller (modo --onedir).

Construir:
    scripts\\build.ps1        (ou scripts\\build.bat)
    python -m PyInstaller --noconfirm GeradorCertificados.spec

Resultado:
    dist\\GeradorCertificados\\GeradorCertificados.exe  (+ pasta _internal\\)

Por que --onedir e não --onefile:
    O --onefile se descompacta na pasta TEMPORÁRIA a cada execução. O
    --onedir roda direto da pasta do programa e não grava nada em %TEMP%
    nem ao lado do .exe: tudo o que o programa grava vai para a pasta de
    dados do usuário (src/caminhos.py -> %APPDATA%\\GeradorCertificados).

Arquivos embutidos (lidos com caminhos.recurso(), somente leitura):
    templates/   modelo(s) padrão + LEIA-ME; copiados para a pasta de
                 modelos do usuário na primeira execução.

NUNCA embutir: config_evento.json, credentials*.json, token*.json,
saida/ — são dados do usuário e ficam fora do git e do executável.
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

RAIZ = Path(SPECPATH)

# Só o que existe e é versionado em templates/ (sem .bak).
datas = [
    (str(arquivo), str(Path("templates") / arquivo.relative_to(RAIZ / "templates").parent))
    for arquivo in (RAIZ / "templates").rglob("*")
    if arquivo.is_file() and not arquivo.name.endswith((".bak", ".bak2")) and ".json.bak" not in arquivo.name
]

# Equivalente a --collect-data sv_ttk: o programa usa hoje o tema "clam" do
# próprio Tk e não importa o sv_ttk; se um dia importar, os arquivos do tema
# já vão junto. Sem o pacote instalado, a linha não faz nada.
try:
    datas += collect_data_files("sv_ttk")
except Exception:
    pass

hiddenimports = ["PIL.ImageTk"] + collect_submodules("openpyxl")

# Envio pelo Gmail (src/envio.py). As bibliotecas do Google são importadas
# dentro das funções, então a análise estática precisa das dicas abaixo.
# O googleapiclient lê o "documento de descoberta" da API de um JSON do
# pacote: só o do Gmail vai junto (os 600+ de todas as APIs somam ~110 MB).
try:
    import googleapiclient

    _documentos = Path(googleapiclient.__file__).parent / "discovery_cache" / "documents"
    datas.append((str(_documentos / "gmail.v1.json"), "googleapiclient/discovery_cache/documents"))
    hiddenimports += [
        "googleapiclient.discovery",
        "google.oauth2.credentials",
        "google.auth.transport.requests",
        "google_auth_oauthlib.flow",
    ]
except ImportError:
    pass

# Token no Gerenciador de Credenciais do Windows (keyring). O keyring acha
# os "backends" pelos entry points dos metadados do pacote: sem os metadados
# no executável, ele cai num backend nulo e o token iria para o arquivo. Não
# depende do hook do pyinstaller-hooks-contrib (que pode faltar ou mudar).
try:
    from PyInstaller.utils.hooks import copy_metadata

    datas += copy_metadata("keyring")
    hiddenimports += collect_submodules("keyring.backends") + [
        "win32ctypes.core",
        "win32ctypes.pywin32.win32cred",
    ]
except Exception:
    pass

a = Analysis(
    [str(RAIZ / "main.py")],
    pathex=[str(RAIZ)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["numba", "llvmlite", "matplotlib", "IPython", "pytest", "tests"],
    noarchive=False,
    optimize=0,
)

# O hook do pyinstaller-hooks-contrib para o googleapiclient copia os 600+
# documentos de descoberta de TODAS as APIs do Google (~110 MB). Só o do
# Gmail é usado (`build("gmail", "v1")`): os outros saem daqui.
_DESCOBERTA = "googleapiclient/discovery_cache/documents/"
a.datas = [
    item
    for item in a.datas
    if not item[0].replace("\\", "/").startswith(_DESCOBERTA)
    or item[0].replace("\\", "/") == _DESCOBERTA + "gmail.v1.json"
]

pyz = PYZ(a.pure)

icone = RAIZ / "assets" / "icone.ico"

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="GeradorCertificados",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[str(icone)] if icone.exists() else None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="GeradorCertificados",
)
