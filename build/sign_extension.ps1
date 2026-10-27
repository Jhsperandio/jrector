# Assina a extensão Jrector Link (Premiere) e grava a assinatura (META-INF) de volta em autocut\assets\premiere_ext.
# Rode sempre que mudar o host.jsx, o index.html ou o manifest (suba a versão no CSXS\manifest.xml antes).
#
#   $env:JRECTOR_CERT_PASSWORD = "..."   # senha do certificado (fica fora do git)
#   powershell -ExecutionPolicy Bypass -File build\sign_extension.ps1 -Cert C:\caminho\cert.p12 -ZXPSignCmd C:\caminho\ZXPSignCmd.exe
param(
    [Parameter(Mandatory = $true)][string]$Cert,
    [Parameter(Mandatory = $true)][string]$ZXPSignCmd
)
$ErrorActionPreference = "Stop"
if (-not $env:JRECTOR_CERT_PASSWORD) { throw "Defina a senha do certificado em JRECTOR_CERT_PASSWORD." }
$root = Split-Path -Parent $PSScriptRoot
$ext = Join-Path $root "autocut\assets\premiere_ext"
$work = Join-Path $PSScriptRoot "out\zxp"
$stage = Join-Path $work "stage"
$zxp = Join-Path $work "JrectorLink.zxp"

Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $stage | Out-Null
Copy-Item (Join-Path $ext "index.html"), (Join-Path $ext "host.jsx") $stage
Copy-Item (Join-Path $ext "CSXS") $stage -Recurse
& $ZXPSignCmd -sign $stage $zxp $Cert $env:JRECTOR_CERT_PASSWORD
if ($LASTEXITCODE) { throw "ZXPSignCmd não assinou" }
& $ZXPSignCmd -verify $zxp
if ($LASTEXITCODE) { throw "A assinatura não confere" }

# a pasta da extensão no programa leva a assinatura junto (o Premiere confere)
Remove-Item (Join-Path $ext "META-INF") -Recurse -Force -ErrorAction SilentlyContinue
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [System.IO.Compression.ZipFile]::OpenRead($zxp)
try {
    foreach ($entry in $zip.Entries | Where-Object { $_.FullName -like "META-INF/*" -and $_.Name }) {
        $dest = Join-Path $ext $entry.FullName
        New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
        [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $dest, $true)
    }
} finally { $zip.Dispose() }
Write-Host "Extensão assinada: $ext\META-INF"
