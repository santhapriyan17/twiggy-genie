<#
.SYNOPSIS
  Fast checks that need no database: compile every Python file, lint (if ruff is installed), unit tests, dataset
  audit (deterministic), frontend type check and build (unless -SkipFrontend).
#>
param([switch]$SkipFrontend)
$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Repo ".venv\Scripts\python.exe"
Set-Location $Repo
$failed = @()

Write-Host "==> compileall"
& $Py -m compileall -q backend\app backend\tests scripts eval | Out-Null
if ($LASTEXITCODE -ne 0) { $failed += "compileall" }

& $Py -c "import ruff" 2>$null
if ($LASTEXITCODE -eq 0) {
    Write-Host "==> ruff"
    & $Py -m ruff check backend\app backend\tests scripts eval
    if ($LASTEXITCODE -ne 0) { $failed += "ruff" }
}

Write-Host "==> unit tests"
Push-Location backend; & $Py -m pytest -q tests\unit; if ($LASTEXITCODE -ne 0) { $failed += "unit tests" }; Pop-Location

Write-Host "==> dataset audit"
& $Py scripts\fetch_dataset.py; if ($LASTEXITCODE -ne 0) { $failed += "dataset" }
& $Py scripts\audit_dataset.py | Out-Null; if ($LASTEXITCODE -ne 0) { $failed += "audit" }

if (-not $SkipFrontend) {
    Write-Host "==> frontend build (tsc + vite)"
    Push-Location frontend; npm run build; if ($LASTEXITCODE -ne 0) { $failed += "frontend" }; Pop-Location
}

if ($failed) { Write-Host "FAILED: $($failed -join ', ')" -ForegroundColor Red; exit 1 }
Write-Host "All checks passed" -ForegroundColor Green
