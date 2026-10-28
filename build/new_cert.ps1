# Cria um certificado autoassinado novo (.p12) para assinar a extensão Jrector Link (Premiere) com o sign_extension.ps1.
# A senha é pedida na hora (não aparece na tela) e não fica salva em lugar nenhum: guarde-a num gerenciador de senhas.
# Guarde o .p12 fora da pasta do repositório (o .gitignore bloqueia *.p12, mas não deixe nem perto).
#
#   powershell -ExecutionPolicy Bypass -File build\new_cert.ps1 -Out C:\caminho\jrector-link.p12 -ZXPSignCmd C:\caminho\ZXPSignCmd.exe
#
# O ZXPSignCmd é o da Adobe: https://github.com/Adobe-CEP/CEP-Resources/tree/master/ZXPSignCMD (4.1.103, win64).
param(
    [Parameter(Mandatory = $true)][string]$Out,
    [Parameter(Mandatory = $true)][string]$ZXPSignCmd,
    [string]$Name = "Joao Henrique Sperandio",   # sem acento: o ZXPSignCmd 4.1 grava acentos errado
    [string]$State = "SC",
    [string]$Country = "BR",
    [int]$Days = 3650
)
$ErrorActionPreference = "Stop"
if (Test-Path $Out) { throw "Já existe um arquivo em $Out. Escolha outro caminho: o script não sobrescreve certificado." }
if (-not (Test-Path $ZXPSignCmd)) { throw "ZXPSignCmd não encontrado em $ZXPSignCmd." }

function Read-Secret($prompt) {
    $secure = Read-Host $prompt -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
}

$password = Read-Secret "Senha nova do certificado (mínimo 8 caracteres, sem aspas)"
if ($password.Length -lt 8) { throw "Use pelo menos 8 caracteres." }
if ($password.Contains('"')) { throw "Não use aspas na senha (o ZXPSignCmd recebe a senha pela linha de comando)." }
if ((Read-Secret "Repita a senha") -ne $password) { throw "As senhas não conferem." }

New-Item -ItemType Directory -Force (Split-Path -Parent ([IO.Path]::GetFullPath($Out))) | Out-Null
& $ZXPSignCmd -selfSignedCert $Country $State $Name $Name $password $Out -validityDays $Days
if ($LASTEXITCODE -or -not (Test-Path $Out)) { throw "O ZXPSignCmd não criou o certificado." }

# confere que o arquivo abre com a senha e mostra para quem ele foi emitido
$cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2((Resolve-Path $Out).Path, $password)
$password = $null
Write-Host ""
Write-Host "Certificado criado: $((Resolve-Path $Out).Path)"
Write-Host "  Para: $($cert.Subject)"
Write-Host "  Válido até: $($cert.NotAfter.ToString('dd/MM/yyyy'))"
Write-Host "Guarde a senha num gerenciador de senhas: sem ela o certificado não assina nada."
