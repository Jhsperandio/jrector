# Gera o Jrector e o instalador (build\out\Jrector-Setup.exe), pronto para anexar numa release do jrector-releases.
#
#   powershell -ExecutionPolicy Bypass -File build\build.ps1 [-Ffmpeg C:\Jcut\ffmpeg]
#
# Antes: a versão nova em autocut\version.py, e a extensão assinada (sign_extension.ps1) se o host.jsx mudou.
# O token do atualizador vem de %APPDATA%\Jrector\update_token.txt: entra no build e sai do código logo depois.
param([string]$Ffmpeg = "C:\Jcut\ffmpeg")
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$out = Join-Path $PSScriptRoot "out"
$token = Join-Path $env:APPDATA "Jrector\update_token.txt"
$bundled = Join-Path $root "autocut\assets\update_token.txt"
if (-not (Test-Path $token)) { throw "Falta o token do atualizador em $token (só leitura do repositório jrector-releases)." }

Copy-Item $token $bundled -Force
try {
    pyinstaller --noconfirm (Join-Path $PSScriptRoot "Jrector.spec") --distpath (Join-Path $out "dist") --workpath (Join-Path $out "work")
    if ($LASTEXITCODE) { throw "pyinstaller (Jrector) falhou" }
} finally {
    Remove-Item $bundled -ErrorAction SilentlyContinue   # o token nunca fica no código
}

python (Join-Path $PSScriptRoot "make_payload.py") (Join-Path $out "dist\Jrector") $Ffmpeg $out (Join-Path $root "autocut\assets")
if ($LASTEXITCODE) { throw "make_payload falhou" }
pyinstaller --noconfirm (Join-Path $PSScriptRoot "Jrector Setup.spec") --distpath $out --workpath (Join-Path $out "work-setup")
if ($LASTEXITCODE) { throw "pyinstaller (Setup) falhou" }

Copy-Item (Join-Path $out "Jrector Setup.exe") (Join-Path $out "Jrector-Setup.exe") -Force
$version = (Select-String -Path (Join-Path $root "autocut\version.py") -Pattern 'VERSION = "(.+)"').Matches[0].Groups[1].Value
Write-Host "Pronto: $out\Jrector-Setup.exe (versão $version). Crie a release v$version no repositório jrector-releases e anexe esse arquivo."
