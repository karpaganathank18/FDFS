# Stop the FDFS worker and app started by a previous .\start.ps1.
#
#   .\stop.ps1
#
# The cleanest way to stop FDFS is Ctrl+C in the window where .\start.ps1 is
# running. Use this only if that window was closed. It stops just the FDFS
# processes recorded at launch (after verifying each is really an FDFS process)
# and never touches unrelated Python programs. Your alerts and history are kept.

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"

if (-not (Test-Path $python)) {
    Write-Host "Virtual environment not found at .venv" -ForegroundColor Red
    exit 1
}

& $python -m seatfinder.launcher --stop
exit $LASTEXITCODE
