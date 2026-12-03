# FDFS one-click startup. Loads your saved Telegram credentials securely,
# starts the background worker and the browser app, and opens FDFS at
# http://localhost:8501. Stop everything with Ctrl+C in this window.
#
#   .\start.ps1            # start with notifications (requires .\setup.ps1 first)
#   .\start.ps1 -NoNotify  # start monitoring only, without notifications

param([switch]$NoNotify)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"

if (-not (Test-Path $python)) {
    Write-Host "Virtual environment not found at .venv" -ForegroundColor Red
    Write-Host "Create it first from the project root:"
    Write-Host "  uv venv --python 3.12 .venv"
    Write-Host "  uv pip install --python .\.venv\Scripts\python.exe -e `".[app]`""
    exit 1
}

$fdfsArgs = @()
if ($NoNotify) { $fdfsArgs += "--no-notify" }

& $python -m seatfinder.launcher @fdfsArgs
exit $LASTEXITCODE
