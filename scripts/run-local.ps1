<#
.SYNOPSIS
  Run the API + MCP server (port 8000) and, unless -NoFrontend, the Vite dev server (port 5173) in a second window.
.EXAMPLE
  .\scripts\run-local.ps1
  .\scripts\run-local.ps1 -NoFrontend -Port 8000
#>
param([int]$Port = 8000, [switch]$NoFrontend)
$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Repo ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { throw "Run .\scripts\setup.ps1 first" }

if (-not $NoFrontend) {
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$Repo\frontend'; npm run dev" | Out-Null
    Write-Host "Frontend: http://localhost:5173 (proxies /api to port $Port)"
}
Write-Host "API: http://127.0.0.1:$Port  MCP: http://127.0.0.1:$Port/mcp  Health: /healthz /readyz"
Set-Location (Join-Path $Repo "backend")
& $Py -m uvicorn app.main:app --host 127.0.0.1 --port $Port --env-file (Join-Path $Repo ".env") --loop app.eventloop:selector_loop_factory
