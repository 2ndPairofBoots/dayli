<#
.SYNOPSIS
    Registers (or removes) a Windows scheduled task that keeps ManaBot running.

.DESCRIPTION
    The task starts at logon, restarts ManaBot if it exits, and runs as the current
    user without elevated rights. It does not change the trading mode: the bot starts
    in whatever mode it was left in, which is paper unless you enabled live trading.

    Nothing is registered until you run this script yourself.

.EXAMPLE
    .\deploy\register-task.ps1              # register and start
    .\deploy\register-task.ps1 -Remove      # stop and unregister
#>
param(
    [string]$TaskName = "ManaBot",
    [switch]$Remove
)
$ErrorActionPreference = "Stop"

if ($Remove) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed scheduled task '$TaskName'."
    return
}

$script = Join-Path $PSScriptRoot "run-manabot.ps1"
$shell = (Get-Command pwsh -ErrorAction SilentlyContinue).Source
if (-not $shell) { $shell = (Get-Command powershell).Source }

$action = New-ScheduledTaskAction -Execute $shell -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 2) `
    -ExecutionTimeLimit ([TimeSpan]::Zero)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName
Write-Host "Registered and started scheduled task '$TaskName'."
Write-Host "Dashboard: http://127.0.0.1:8787/    Stop: Stop-ScheduledTask -TaskName $TaskName"
