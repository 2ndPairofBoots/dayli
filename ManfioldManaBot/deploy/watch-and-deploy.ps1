# Watches deploy/vm_ip.txt. When a reachable SSH host appears, packs and deploys ManaBot,
# then opens an SSH tunnel to the dashboard. Safe to leave running while you finish Oracle signup.
param(
    [string]$User = "ubuntu",
    [string]$SshKey = "$env:USERPROFILE\.ssh\id_ed25519",
    [int]$PollSeconds = 15
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$IpFile = Join-Path $PSScriptRoot "vm_ip.txt"
$PubKey = Get-Content "$SshKey.pub" -ErrorAction SilentlyContinue

Write-Host "SSH public key (paste into Oracle VM create dialog):"
Write-Host $PubKey
Write-Host ""
Write-Host "Waiting for IP in $IpFile ..."
Write-Host "Create the Always Free Ampere VM, then save its public IP as one line in that file."

while ($true) {
    if (Test-Path $IpFile) {
        $ip = (Get-Content $IpFile -Raw).Trim()
        if ($ip -match '^\d{1,3}(\.\d{1,3}){3}$') {
            Write-Host "Found $ip — probing SSH..."
            $probe = ssh -i $SshKey -o StrictHostKeyChecking=accept-new -o ConnectTimeout=8 -o BatchMode=yes "${User}@${ip}" "echo ok" 2>&1
            if ($LASTEXITCODE -eq 0) {
                Write-Host "SSH works. Stopping local manabot, then deploying..."
                Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'manabot\.cli run|manabot run' } | ForEach-Object {
                    Write-Host "Stopping PID $($_.ProcessId)"
                    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
                }
                Start-Sleep -Seconds 3
                & (Join-Path $PSScriptRoot "pack-and-upload.ps1") -VmIp $ip -User $User -SshKey $SshKey
                Write-Host "Opening dashboard tunnel on http://127.0.0.1:8787/ ..."
                ssh -i $SshKey -N -L 8787:127.0.0.1:8787 "${User}@${ip}"
                exit 0
            }
            Write-Host "SSH not ready yet: $probe"
        }
    }
    Start-Sleep -Seconds $PollSeconds
}
