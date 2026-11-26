# Pack ManaBot and upload to an Oracle Ubuntu VM, then bootstrap systemd.
# Usage: .\deploy\pack-and-upload.ps1 -VmIp 1.2.3.4 [-User ubuntu]
param(
    [Parameter(Mandatory = $true)][string]$VmIp,
    [string]$User = "ubuntu",
    [string]$SshKey = "$env:USERPROFILE\.ssh\id_ed25519"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$PackDir = Join-Path $env:TEMP "manabot-pack-$Stamp"
$Tar = Join-Path $env:TEMP "manabot-$Stamp.tar.gz"

Write-Host "Packing $Root -> $Tar"
if (Test-Path $PackDir) { Remove-Item -Recurse -Force $PackDir }
New-Item -ItemType Directory -Path $PackDir | Out-Null

$excludeDirs = @(
    '.venv', '__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache',
    'node_modules', '.git', 'agent', 'manabot.egg-info', 'logs', 'scratch',
    'frontend\logs', 'data\backtests', 'data\history', 'data\logs', '.github'
)
robocopy $Root $PackDir /E /XD @excludeDirs /XF *.pyc "New Text Document.txt" /NFL /NDL /NJH /NJS /nc /ns /np | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy failed with code $LASTEXITCODE" }

$dataSrc = Join-Path $Root "data"
$dataDst = Join-Path $PackDir "data"
New-Item -ItemType Directory -Force -Path $dataDst | Out-Null
Copy-Item (Join-Path $Root ".env") (Join-Path $PackDir ".env") -Force
foreach ($f in @("manabot.sqlite3", "dashboard_token.txt")) {
    $p = Join-Path $dataSrc $f
    if (Test-Path $p) { Copy-Item $p (Join-Path $dataDst $f) -Force }
}

# Drop WAL sidecars from the pack so the remote opens a clean DB
Get-ChildItem $dataDst -Filter "manabot.sqlite3-*" -ErrorAction SilentlyContinue | Remove-Item -Force

tar -czf $Tar -C $PackDir .
if ($LASTEXITCODE -ne 0) { throw "tar failed" }

Write-Host "Uploading to ${User}@${VmIp} ..."
scp -i $SshKey -o StrictHostKeyChecking=accept-new $Tar "${User}@${VmIp}:/tmp/manabot.tar.gz"
if ($LASTEXITCODE -ne 0) { throw "scp failed" }

$remote = @'
set -euo pipefail
sudo mkdir -p /opt/manabot/app
sudo rm -rf /opt/manabot/app/*
sudo tar -xzf /tmp/manabot.tar.gz -C /opt/manabot/app
sudo chmod +x /opt/manabot/app/deploy/bootstrap-oracle.sh
sudo bash /opt/manabot/app/deploy/bootstrap-oracle.sh
rm -f /tmp/manabot.tar.gz
'@
ssh -i $SshKey -o StrictHostKeyChecking=accept-new "${User}@${VmIp}" $remote
if ($LASTEXITCODE -ne 0) { throw "remote bootstrap failed" }

Remove-Item -Recurse -Force $PackDir
Remove-Item -Force $Tar
Write-Host "Done. Tunnel: ssh -i $SshKey -L 8787:127.0.0.1:8787 ${User}@${VmIp}"
