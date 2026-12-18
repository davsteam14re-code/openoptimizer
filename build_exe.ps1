# Gera dist\Open.exe (onefile) e dist\Open-onedir\ (variante em pasta).
# Uso: .\build_exe.ps1
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

Write-Host "== Open - build do executavel ==" -ForegroundColor Cyan

$common = @(
    "--noconfirm", "--clean", "--windowed", "--name", "Open",
    "--icon", "assets\icon.ico",
    "--version-file", "version_info.txt",
    "--add-data", "web;web",
    "--add-data", "assets;assets"
)

Write-Host "== onefile (padrao da release) ==" -ForegroundColor Cyan
python -m PyInstaller @common --onefile --workpath "build\onefile" --distpath "dist" app.py

if (-not (Test-Path -LiteralPath "dist\Open.exe")) {
    throw "Falha: dist\Open.exe nao foi gerado."
}

$exe = Get-Item -LiteralPath "dist\Open.exe"
Write-Host ("Gerado: {0} ({1:N1} MB)" -f $exe.FullName, ($exe.Length / 1MB)) -ForegroundColor Green

Write-Host "== onedir (menos heuristica de empacotado) ==" -ForegroundColor Cyan
$tmp = "dist\_onedir_tmp"
python -m PyInstaller @common --onedir --workpath "build\onedir" --distpath $tmp app.py

if (-not (Test-Path -LiteralPath "$tmp\Open\Open.exe")) {
    throw "Falha: a variante onedir nao foi gerada."
}
if (Test-Path -LiteralPath "dist\Open-onedir") {
    Remove-Item -LiteralPath "dist\Open-onedir" -Recurse -Force
}
Move-Item -LiteralPath "$tmp\Open" -Destination "dist\Open-onedir"
Remove-Item -LiteralPath $tmp -Recurse -Force

$folderExe = Get-Item -LiteralPath "dist\Open-onedir\Open.exe"
$folderSize = (Get-ChildItem -LiteralPath "dist\Open-onedir" -Recurse -File | Measure-Object Length -Sum).Sum
Write-Host ("Gerado: {0} (pasta {1:N1} MB)" -f $folderExe.FullName, ($folderSize / 1MB)) -ForegroundColor Green
