# FDFS one-time setup: store your Telegram credentials securely in Windows
# Credential Manager. Run this once; afterwards use .\start.ps1 to launch.
#
#   .\setup.ps1
#
# The bot token is entered masked and passed to Python over stdin (never as a
# command-line argument), validated against the Telegram API, then saved. It is
# never printed, logged or written to a file.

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

Write-Host "FDFS - Telegram notification setup" -ForegroundColor Cyan
Write-Host "Create a bot with @BotFather to get the token; get your numeric"
Write-Host "chat id from @userinfobot. Nothing you type here is shown back."
Write-Host ""

# Masked token entry. We convert the SecureString to plain text only in memory,
# just long enough to hand it to Python, then wipe it.
$secureToken = Read-Host "Telegram Bot Token" -AsSecureString
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureToken)
try {
    $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
} finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
}

$chatId = Read-Host "Telegram Chat ID"
$answer = Read-Host "Send a test notification now? (y/N)"
$sendTest = $answer -match '^(y|yes)$'

# Build the payload and pipe it to Python over stdin (not as an argument).
$payload = @{
    token     = $token
    chat_id   = $chatId
    send_test = [bool]$sendTest
} | ConvertTo-Json -Compress

try {
    $payload | & $python -m seatfinder.setup_cli configure
    $code = $LASTEXITCODE
} finally {
    # Wipe the secrets from this shell's memory.
    $token = $null
    $payload = $null
    [System.GC]::Collect()
}

if ($code -eq 0) {
    Write-Host ""
    Write-Host "Setup complete. Launch FDFS any time with:" -ForegroundColor Green
    Write-Host "  .\start.ps1"
}
exit $code
