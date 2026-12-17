#requires -Version 5.1
<#
.SYNOPSIS
    Stops the bot and removes its autostart scheduled task.

.PARAMETER TaskName
    Scheduled task name. Default: InstaToTelegramBot.

.PARAMETER KeepRunning
    Remove the task but leave the currently running bot alone.
#>
[CmdletBinding()]
param(
    [string]$TaskName = 'InstaToTelegramBot',
    [switch]$KeepRunning
)

$ErrorActionPreference = 'Stop'

$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($task) {
    if (-not $KeepRunning) {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed scheduled task '$TaskName'."
} else {
    Write-Host "Scheduled task '$TaskName' was not registered."
}

if (-not $KeepRunning) {
    # The task's wrapper may be gone while the bot it started is still running.
    $root = Split-Path -Parent $PSScriptRoot
    $running = Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" |
        Where-Object { $_.CommandLine -like '*-m app*' -and $_.CommandLine -like "*$root*" }
    foreach ($process in $running) {
        Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue
    }
    if ($running) {
        Write-Host ("Stopped bot process(es): {0}." -f (($running.ProcessId) -join ', '))
    }
}
