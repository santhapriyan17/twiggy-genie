<#
.SYNOPSIS
  One-time local setup on Windows: Python venv, backend + dev dependencies, frontend packages, .env, dataset check,
  database migration and seed.
.EXAMPLE
  .\scripts\setup.ps1
  .\scripts\setup.ps1 -DatabaseUrl "postgresql+psycopg://postgres:secret@127.0.0.1:5432/twiggy"
.NOTES
  PostgreSQL 16+ is required. Use Docker (`docker compose up -d db`) if you have it, or install PostgreSQL
  (for example `winget install PostgreSQL.PostgreSQL.16`) and create a database named twiggy.
#>
param(
    [string]$DatabaseUrl = $env:DATABASE_URL,
    [switch]$SkipFrontend
)
$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
Set-Location $Repo

function Step($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }

# Percent-encode the password so characters such as @ : / # % in it cannot break the URL.
function Format-DbUrl([string]$url) {
    if ($url -match '^([^:]+://)([^:@/]+):(.*)@([^@]+)$') {
        $pw = [Uri]::EscapeDataString([Uri]::UnescapeDataString($Matches[3]))
        return "$($Matches[1])$($Matches[2]):$pw@$($Matches[4])"
    }
    return $url
}
if ($DatabaseUrl) { $DatabaseUrl = Format-DbUrl $DatabaseUrl }

Step "Python virtual environment (.venv)"
if (-not (Test-Path .venv\Scripts\python.exe)) {
    if (Get-Command py -ErrorAction SilentlyContinue) { py -3 -m venv .venv } else { python -m venv .venv }
}
$Py = Join-Path $Repo ".venv\Scripts\python.exe"
& $Py -c "import sys; assert sys.version_info >= (3, 13), 'Python 3.13+ required'; print(sys.version)"
if ($LASTEXITCODE -ne 0) { throw "Python 3.13 or newer is required" }

Step "Backend dependencies"
& $Py -m pip install --upgrade pip
& $Py -m pip install -e "backend[dev]"
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

if (-not $SkipFrontend) {
    Step "Frontend dependencies"
    Push-Location frontend
    npm ci --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { Pop-Location; throw "npm ci failed" }
    Pop-Location
}

Step ".env"
if (-not (Test-Path .env)) {
    $hmac = & $Py -c "import os,base64;print('v1:'+base64.b64encode(os.urandom(32)).decode())"
    $admin = & $Py -c "import secrets;print(secrets.token_urlsafe(32))"
    (Get-Content .env.example) `
        -replace '^CONFIRMATION_HMAC_KEYS=.*', "CONFIRMATION_HMAC_KEYS=$hmac" `
        -replace '^ADMIN_TOKEN=.*', "ADMIN_TOKEN=$admin" |
        Set-Content -Encoding utf8 .env
    if ($DatabaseUrl) { Add-Content -Encoding utf8 .env "DATABASE_URL=$DatabaseUrl" }
    Write-Host "Created .env with fresh random secrets (never commit it)."
}
# Migration and seed run from backend\, so load the repo-root .env into this process (shell values win).
foreach ($line in Get-Content .env) {
    if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$' -and -not [Environment]::GetEnvironmentVariable($Matches[1])) {
        [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2].Trim().Trim('"'))
    }
}
if ($DatabaseUrl) { $env:DATABASE_URL = $DatabaseUrl }
if (-not $env:DATABASE_URL) { throw "Set DATABASE_URL in .env or pass -DatabaseUrl" }
$env:DATABASE_URL = Format-DbUrl $env:DATABASE_URL

Step "Dataset (TWIGGY_DATA_DIR, default data\source\original)"
& $Py scripts\fetch_dataset.py
if ($LASTEXITCODE -ne 0) { throw "Dataset missing or not identical to the official archive. See data\source\README.md" }

Step "Database migration and seed"
Push-Location backend
try {
    & $Py -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw "migration failed: is PostgreSQL running and DATABASE_URL correct?" }
    & $Py ..\scripts\seed_database.py --if-empty
    if ($LASTEXITCODE -ne 0) { throw "seed failed" }
    & $Py ..\scripts\verify_seed.py
} finally { Pop-Location }

Write-Host "`nSetup complete. Start the app with .\scripts\run-local.ps1" -ForegroundColor Green
