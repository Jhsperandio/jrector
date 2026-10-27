# Gera o Jrector e o instalador (build\out\Jrector-Setup.exe).
#
#   powershell -ExecutionPolicy Bypass -File build\build.ps1 [-Ffmpeg C:\Jcut\ffmpeg]
#
# Antes: a versão nova em autocut\version.py. O Jrector não tem atualização automática: atualiza instalando por cima.
param([string]$Ffmpeg = "C:\Jcut\ffmpeg")
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$out = Join-Path $PSScriptRoot "out"

pyinstaller --noconfirm (Join-Path $PSScriptRoot "Jrector.spec") --distpath (Join-Path $out "dist") --workpath (Join-Path $out "work")
if ($LASTEXITCODE) { throw "pyinstaller (Jrector) falhou" }

python (Join-Path $PSScriptRoot "make_payload.py") (Join-Path $out "dist\Jrector") $Ffmpeg $out (Join-Path $root "autocut\assets")
if ($LASTEXITCODE) { throw "make_payload falhou" }
pyinstaller --noconfirm (Join-Path $PSScriptRoot "Jrector Setup.spec") --distpath $out --workpath (Join-Path $out "work-setup")
if ($LASTEXITCODE) { throw "pyinstaller (Setup) falhou" }

Copy-Item (Join-Path $out "Jrector Setup.exe") (Join-Path $out "Jrector-Setup.exe") -Force
$version = (Select-String -Path (Join-Path $root "autocut\version.py") -Pattern 'VERSION = "(.+)"').Matches[0].Groups[1].Value
Write-Host "Pronto: $out\Jrector-Setup.exe (versão $version)."
