@echo off
rem ===========================================================================
rem build.bat — Constrói o executável do Gerador de Certificados (Windows).
rem
rem Uso:
rem     scripts\build.bat
rem
rem Resultado:
rem     dist\GeradorCertificados\GeradorCertificados.exe
rem     + instalar_atalho.bat, icone.ico e leia-me_distribuicao.txt
rem     copiados para a mesma pasta.
rem
rem Pré-requisitos:
rem     python -m pip install -r requirements-dev.txt
rem ===========================================================================
setlocal
set "RAIZ=%~dp0.."

rem Python no PATH? O .bat roda de qualquer diretório, por isso o pushd.
where python >nul 2>nul
if errorlevel 1 (
    echo [ERRO] Python nao encontrado no PATH.
    echo        Instale o Python 3.10+ e tente de novo.
    pause
    exit /b 1
)

pushd "%RAIZ%"
if errorlevel 1 (
    echo [ERRO] Nao foi possivel acessar a pasta do projeto: %RAIZ%
    pause
    exit /b 1
)

rem PyInstaller instalado?
python -m PyInstaller --version >nul 2>nul
if errorlevel 1 (
    echo [ERRO] PyInstaller nao instalado.
    echo        Instale as dependencias de desenvolvimento com:
    echo            python -m pip install -r requirements-dev.txt
    popd
    pause
    exit /b 1
)

rem O .ico e gerado uma vez; depois disso o build o reutiliza.
if not exist "assets\icone.ico" (
    echo Gerando o icone em assets\icone.ico ...
    python scripts\gerar_icone.py
    if errorlevel 1 (
        popd
        pause
        exit /b 1
    )
)

echo.
echo Construindo dist\GeradorCertificados\ ...
echo.
python -m PyInstaller --noconfirm --onedir --windowed ^
    --name "GeradorCertificados" ^
    --icon assets\icone.ico ^
    --exclude-module numba --exclude-module llvmlite ^
    --hidden-import openpyxl --hidden-import PIL.ImageTk ^
    --collect-submodules openpyxl main.py

if errorlevel 1 (
    echo.
    echo [ERRO] O build falhou. Veja as mensagens acima.
    popd
    pause
    exit /b 1
)

rem A distribuicao precisa do instalador de atalho, do icone e do LEIA-ME
rem ao lado do exe.
copy /Y "scripts\instalar_atalho.bat" "dist\GeradorCertificados\" >nul
copy /Y "assets\icone.ico" "dist\GeradorCertificados\icone.ico" >nul
copy /Y "assets\leia-me_distribuicao.txt" "dist\GeradorCertificados\" >nul

echo.
echo [OK] Build concluido:
echo      %RAIZ%\dist\GeradorCertificados\GeradorCertificados.exe
echo.
echo Para distribuir, envie a pasta dist\GeradorCertificados inteira.
echo Quem receber deve rodar instalar_atalho.bat uma vez.
echo.
popd
pause
exit /b 0
