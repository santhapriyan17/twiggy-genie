<#
.SYNOPSIS
  Run the backend test suite. Unit tests always run; integration, protocol, agent and security tests need an empty,
  disposable PostgreSQL database in TEST_DATABASE_URL (the suite drops and recreates its schema).
.EXAMPLE
  $env:TEST_DATABASE_URL = "postgresql+psycopg://postgres:secret@127.0.0.1:5432/twiggy_test"; .\scripts\test.ps1
  .\scripts\test.ps1 -UnitOnly
#>
param([switch]$UnitOnly, [string]$K = "")
$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Repo ".venv\Scripts\python.exe"
$pyArgs = @("-m", "pytest", "-q")
if ($UnitOnly) { $pyArgs += "tests/unit" } elseif (-not $env:TEST_DATABASE_URL) {
    Write-Warning "TEST_DATABASE_URL is not set; using the default postgresql+psycopg://postgres@127.0.0.1:5432/twiggy_test"
}
if ($K) { $pyArgs += @("-k", $K) }
Push-Location (Join-Path $Repo "backend")  # restored afterwards, so the shell stays where it was
try { & $Py @pyArgs; $code = $LASTEXITCODE } finally { Pop-Location }
exit $code
