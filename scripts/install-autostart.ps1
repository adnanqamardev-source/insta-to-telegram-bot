#requires -Version 5.1
<#
.SYNOPSIS
    Makes the bot start automatically on this Windows PC and stay running.

.DESCRIPTION
    Registers a scheduled task that starts scripts\run-bot.ps1 when you sign in and
    re-checks it every five minutes, so the bot comes back after a crash, a reboot,
    or a wrapper that was closed. The wrapper restarts the bot itself when Python
    exits, so the task only has to keep one wrapper alive.

    By default the PC is also set to never sleep or hibernate while plugged in, so
    the bot stays reachable. The display may still turn off.

    Run this script from a normal PowerShell window; administrator rights are not
    required for the task, and power settings only affect the current user's plan.

.PARAMETER TaskName
    Scheduled task name. Default: InstaToTelegramBot.

.PARAMETER SkipPowerSettings
    Do not change sleep/hibernate settings.
#>
[CmdletBinding()]
param(
    [string]$TaskName = 'InstaToTelegramBot',
    [switch]$SkipPowerSettings
)

$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$runner = Join-Path $PSScriptRoot 'run-bot.ps1'
$python = Join-Path $root '.venv\Scripts\python.exe'

if (-not (Test-Path $python)) {
    throw "Virtual environment not found at $python. Create it and install requirements first."
}
if (-not (Test-Path $runner)) {
    throw "Runner script not found at $runner."
}

$action = New-ScheduledTaskAction `
    -Execute 'powershell.exe' `
    -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$runner`"" `
    -WorkingDirectory $root

# Start at sign-in, then re-check every five minutes as a watchdog.
$logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$watchdog = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 5) `
    -RepetitionDuration (New-TimeSpan -Days 3650)
$logon.Repetition = $watchdog.Repetition

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger @($logon, $watchdog) `
    -Settings $settings `
    -Description 'Runs the Instagram to Telegram bot and keeps it alive.' `
    -Force | Out-Null

Write-Host "Registered scheduled task '$TaskName'."

if (-not $SkipPowerSettings) {
    foreach ($setting in @('standby-timeout-ac', 'hibernate-timeout-ac', 'disk-timeout-ac')) {
        powercfg /change $setting 0 2>&1 | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "Could not set $setting to 0. The PC may still sleep while plugged in."
        }
    }
    Write-Host 'Power plan updated: no sleep or hibernate while plugged in.'
}

Start-ScheduledTask -TaskName $TaskName
Write-Host "Started '$TaskName'. Logs: $root\logs\bot-YYYYMMDD.log"
Write-Host "Check it with: Get-ScheduledTask -TaskName '$TaskName' | Get-ScheduledTaskInfo"
