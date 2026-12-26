<#
.SYNOPSIS
  Set the three secret variables on the Railway app service without ever displaying them.
  CONFIRMATION_HMAC_KEYS and ADMIN_TOKEN are generated here from the OS random generator; the Groq key is read
  from a hidden prompt. Each value goes straight to `railway variable set` (as an argument, so Windows PowerShell
  cannot append a stray newline as it would on stdin). It is never printed, logged or stored in a file. Run it
  yourself after `railway login` and `railway link`.
.EXAMPLE
  .\scripts\set-railway-secrets.ps1 -Service twiggy-genie
#>
param([string]$Service = "twiggy-genie")
$ErrorActionPreference = "Stop"

function New-RandomBytes([int]$n) {
    $b = New-Object byte[] $n
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
    return $b
}

function Set-Secret([string]$Name, [string]$Value) {
    railway variable set "$Name=$Value" --service $Service --skip-deploys | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "railway could not set $Name (exit $LASTEXITCODE)" }
    Write-Host "  set $Name" -ForegroundColor Green
}

$hmac = "v1:" + [Convert]::ToBase64String((New-RandomBytes 32))
$admin = [Convert]::ToBase64String((New-RandomBytes 32)).TrimEnd("=").Replace("+", "-").Replace("/", "_")

$secure = Read-Host "Paste your Groq API key (gsk_..., input is hidden)" -AsSecureString
$ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
try { $groq = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr).Trim() }
finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
if (-not $groq.StartsWith("gsk_") -or $groq -match "\s") { throw "That does not look like a Groq key (it should start with gsk_ and have no spaces)." }

Write-Host "Setting secrets on service '$Service' (values are never shown):"
Set-Secret "CONFIRMATION_HMAC_KEYS" $hmac
Set-Secret "ADMIN_TOKEN" $admin
Set-Secret "GROQ_API_KEY" $groq
Remove-Variable hmac, admin, groq
Write-Host "Done. Tell Claude 'secrets set'." -ForegroundColor Green
