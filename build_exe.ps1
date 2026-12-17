# Gera dist\OtimizadorPC.exe (executável único, sem console).
# Uso: .\build_exe.ps1
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

Write-Host "== Otimizador do Notebook - build do executavel ==" -ForegroundColor Cyan

python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name OtimizadorPC `
    --icon "assets\icon.ico" `
    --add-data "web;web" `
    app.py

if (-not (Test-Path -LiteralPath "dist\OtimizadorPC.exe")) {
    throw "Falha: dist\OtimizadorPC.exe nao foi gerado."
}

$exe = Get-Item -LiteralPath "dist\OtimizadorPC.exe"
Write-Host ("Gerado: {0} ({1:N1} MB)" -f $exe.FullName, ($exe.Length / 1MB)) -ForegroundColor Green
