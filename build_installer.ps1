# Gera o instalador (dist\OpenSetup-<versao>.exe) a partir de dist\Open.exe.
# Requer Inno Setup 6 (ISCC.exe) e o EXE já compilado por build_exe.ps1.
# Uso: .\build_installer.ps1
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$iscc = @(
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1

if (-not $iscc) {
    throw "Inno Setup 6 nao encontrado. Instale com: winget install JRSoftware.InnoSetup"
}
if (-not (Test-Path -LiteralPath "dist\Open.exe")) {
    throw "dist\Open.exe nao existe: rode .\build_exe.ps1 primeiro."
}

& $iscc "installer.iss"
if ($LASTEXITCODE -ne 0) {
    throw "O Inno Setup retornou erro $LASTEXITCODE."
}

Get-ChildItem "dist\OpenSetup-*.exe" | Sort-Object LastWriteTime -Descending |
    Select-Object -First 1 | ForEach-Object {
        Write-Host ("Gerado: {0} ({1:N1} MB)" -f $_.FullName, ($_.Length / 1MB)) -ForegroundColor Green
    }
