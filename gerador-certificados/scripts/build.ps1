<#
build.ps1 — Constrói o executável do Gerador de Certificados (Windows).

Uso (PowerShell, na pasta do projeto ou em qualquer outra):
    powershell -ExecutionPolicy Bypass -File scripts\build.ps1
    powershell -ExecutionPolicy Bypass -File scripts\build.ps1 -PularTestes

Resultado:
    dist\GeradorCertificados\GeradorCertificados.exe
    + instalar_atalho.bat, icone.ico e leia-me_distribuicao.txt

Pré-requisitos:
    python -m pip install -r requirements.txt -r requirements-dev.txt

Antes de empacotar roda os testes (unittest + smoke test). O build usa
GeradorCertificados.spec (modo --onedir).
#>
param(
    [switch]$PularTestes,
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
$Raiz = Split-Path -Parent $PSScriptRoot
Push-Location $Raiz
try {
    & $Python -m PyInstaller --version *> $null
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller não instalado. Rode: $Python -m pip install -r requirements-dev.txt"
    }

    if (-not $PularTestes) {
        Write-Host "Rodando os testes..." -ForegroundColor Cyan
        & $Python -m unittest discover -s tests -t .
        if ($LASTEXITCODE -ne 0) { throw "Os testes unitários falharam: build cancelado." }
        & $Python -m tests.smoke_test
        if ($LASTEXITCODE -ne 0) { throw "O smoke test falhou: build cancelado." }
    }

    if (-not (Test-Path "assets\icone.ico")) {
        Write-Host "Gerando o ícone em assets\icone.ico..."
        & $Python scripts\gerar_icone.py
        if ($LASTEXITCODE -ne 0) { throw "Falha ao gerar o ícone." }
    }

    Write-Host "Construindo dist\GeradorCertificados\ ..." -ForegroundColor Cyan
    & $Python -m PyInstaller --noconfirm --clean GeradorCertificados.spec
    if ($LASTEXITCODE -ne 0) { throw "O build falhou. Veja as mensagens acima." }

    $Destino = Join-Path $Raiz "dist\GeradorCertificados"
    Copy-Item "scripts\instalar_atalho.bat" $Destino -Force
    Copy-Item "assets\icone.ico" (Join-Path $Destino "icone.ico") -Force
    Copy-Item "assets\leia-me_distribuicao.txt" $Destino -Force

    $Tamanho = (Get-ChildItem $Destino -Recurse -File | Measure-Object Length -Sum).Sum / 1MB
    Write-Host ""
    Write-Host ("[OK] {0}\GeradorCertificados.exe  ({1:N0} MB na pasta)" -f $Destino, $Tamanho) -ForegroundColor Green
    Write-Host "Distribua a pasta dist\GeradorCertificados inteira (compactada em .zip)."
}
finally {
    Pop-Location
}
