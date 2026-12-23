@echo off
rem ===========================================================================
rem instalar_atalho.bat — Cria o atalho "Gerador de Certificados" no Desktop.
rem
rem Roda SEM privilegio de administrador: o atalho vai para a Area de
rem Trabalho do usuario atual, nao para a de todos.
rem
rem Pode ser executado de dois lugares:
rem     - dentro da distribuicao (dist\GeradorCertificados\): procura o .exe
rem       ao lado dele mesmo;
rem     - dentro de scripts\ do repositorio: procura ..\dist\GeradorCertificados.
rem
rem Uso:
rem     instalar_atalho.bat
rem ===========================================================================
setlocal

set "DIR=%~dp0"
set "EXE=%DIR%GeradorCertificados.exe"

rem Fora da pasta da distribuicao: tenta o caminho do repositorio.
if not exist "%EXE%" if exist "%DIR%..\dist\GeradorCertificados\GeradorCertificados.exe" (
    set "EXE=%DIR%..\dist\GeradorCertificados\GeradorCertificados.exe"
)

if not exist "%EXE%" (
    echo [ERRO] GeradorCertificados.exe nao encontrado.
    echo        Coloque este arquivo ao lado do GeradorCertificados.exe,
    echo        dentro da pasta dist\GeradorCertificados, e rode de novo.
    echo.
    pause
    exit /b 1
)

rem Caminhos absolutos: o atalho precisa sobreviver a mudanca de diretorio.
for %%I in ("%EXE%") do set "EXE=%%~fI"
for %%I in ("%EXE%") do set "PASTA_EXE=%%~dpI"

rem Icone: o .ico ao lado do exe (copiado pelo build); se nao existir,
rem o proprio .exe ja carrega o icone embutido.
set "ICO=%PASTA_EXE%icone.ico"
if not exist "%ICO%" set "ICO=%EXE%,0"

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$sh = New-Object -ComObject WScript.Shell;" ^
    "$lnk = $sh.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\Gerador de Certificados.lnk');" ^
    "$lnk.TargetPath = '%EXE%';" ^
    "$lnk.WorkingDirectory = '%PASTA_EXE%';" ^
    "$lnk.IconLocation = '%ICO%';" ^
    "$lnk.Description = 'Gerador de Certificados';" ^
    "$lnk.Save()"

if errorlevel 1 (
    echo [ERRO] Nao foi possivel criar o atalho. Veja as mensagens acima.
    echo.
    pause
    exit /b 1
)

echo [OK] Atalho "Gerador de Certificados" criado na Area de Trabalho.
echo      Alvo: %EXE%
echo.
pause
exit /b 0
