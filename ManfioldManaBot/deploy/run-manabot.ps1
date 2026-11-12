<#
.SYNOPSIS
    Starts ManaBot (trading loop + dashboard) from the project's virtual environment.

.DESCRIPTION
    Run it directly in a terminal, or let Task Scheduler run it (see register-task.ps1).
    Console output is appended to data\logs\console.log; the structured log is
    data\logs\manabot.jsonl. Exit code 1 means another copy is already running.

    The script reads no secrets: ManaBot loads them from .env in the project root.
#>
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$exe = Join-Path $root ".venv\Scripts\manabot.exe"
if (-not (Test-Path $exe)) {
    throw "ManaBot is not installed in $root\.venv. Run: python -m venv .venv; .venv\Scripts\pip install -e ."
}

$logDir = Join-Path $root "data\logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

Set-Location $root
$env:PYTHONUNBUFFERED = "1"
$console = Join-Path $logDir "console.log"
# cmd does the redirection so the log is plain UTF-8 and stderr lines are not turned
# into PowerShell errors (Windows PowerShell 5.1 would stop the script on the first one).
cmd /c "`"$exe`" run >> `"$console`" 2>&1"
exit $LASTEXITCODE
