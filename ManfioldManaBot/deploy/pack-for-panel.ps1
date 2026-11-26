# Build a slim upload folder for free panel hosts (Enzonic / Pterodactyl-style).
# Output: %TEMP%\manabot-panel-pack\  — zip that folder and upload.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Out = Join-Path $env:TEMP "manabot-panel-pack"
if (Test-Path $Out) { Remove-Item -Recurse -Force $Out }
New-Item -ItemType Directory -Path $Out | Out-Null

$excludeDirs = @(
    '.venv', '__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache',
    'node_modules', '.git', 'agent', 'manabot.egg-info', 'logs', 'scratch',
    'frontend\logs', 'data\backtests', 'data\history', 'data\logs', '.github', 'tests'
)
robocopy $Root $Out /E /XD @excludeDirs /XF *.pyc "New Text Document.txt" /NFL /NDL /NJH /NJS /nc /ns /np | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy failed $LASTEXITCODE" }

New-Item -ItemType Directory -Force -Path (Join-Path $Out "data") | Out-Null
Copy-Item (Join-Path $Root ".env") (Join-Path $Out ".env") -Force
$db = Join-Path $Root "data\manabot.sqlite3"
if (Test-Path $db) {
    # Compact copy for free-tier disk/RAM
    $dst = Join-Path $Out "data\manabot.sqlite3"
    Copy-Item $db $dst -Force
    python -c "import sqlite3; c=sqlite3.connect(r'$dst'); c.execute('VACUUM'); c.close()"
}
Write-Host "Pack ready: $Out"
Write-Host "Startup command: pip install -e . && python -m manabot.cli run --host 127.0.0.1"
