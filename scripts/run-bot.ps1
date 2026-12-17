#requires -Version 5.1
<#
.SYNOPSIS
    Runs the Instagram -> Telegram bot and restarts it when it exits.

.DESCRIPTION
    Starts `python -m app` from the repository virtual environment. Bot output is
    appended to logs\bot-YYYYMMDD.log; wrapper events (start, exit code, restart
    delay) go to logs\wrapper-YYYYMMDD.log, because the running bot holds the bot
    log open for writing.

    If the bot exits with a non-zero code it is restarted with a short backoff, so
    a crash or a temporary Telegram/Instagram outage recovers without a manual
    restart.

    Only one copy runs at a time: a second launch exits immediately, and so does a
    launch while another bot process from this folder is already polling Telegram.

.PARAMETER RestartDelaySeconds
    Initial delay before restarting a crashed bot. Default: 10.

.PARAMETER MaxRestartDelaySeconds
    Upper bound for the restart delay after repeated fast crashes. Default: 300.
#>
[CmdletBinding()]
param(
    [int]$RestartDelaySeconds = 10,
    [int]$MaxRestartDelaySeconds = 300
)

$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
$launcher = Join-Path $PSScriptRoot 'launch-bot.cmd'
$logDir = Join-Path $root 'logs'

if (-not (Test-Path $python)) {
    throw "Virtual environment not found at $python. Create it and install requirements first."
}
if (-not (Test-Path $launcher)) {
    throw "Launcher not found at $launcher."
}

New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd'
$log = Join-Path $logDir "bot-$stamp.log"
$wrapperLog = Join-Path $logDir "wrapper-$stamp.log"

function Write-Log {
    param([string]$Message)
    $line = "[{0}] [wrapper] {1}" -f (Get-Date -Format 's'), $Message
    try {
        Add-Content -Path $wrapperLog -Value $line -Encoding utf8 -ErrorAction Stop
    } catch {
        # Never let logging problems stop the supervisor.
    }
}

# Single instance: the mutex is held for as long as this wrapper lives.
$mutex = New-Object System.Threading.Mutex($false, 'Local\InstaToTelegramBot')
$acquired = $false
try {
    $acquired = $mutex.WaitOne(0)
} catch [System.Threading.AbandonedMutexException] {
    # A previous wrapper died without releasing the mutex; this one now owns it.
    $acquired = $true
}

if (-not $acquired) {
    Write-Log 'Another wrapper is already running; exiting.'
    return
}

# Refuse to start if a bot is already polling with this token, e.g. a manual run.
$existing = Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" |
    Where-Object { $_.CommandLine -like '*-m app*' -and $_.CommandLine -like "*$root*" }
if ($existing) {
    Write-Log ("A bot process is already running (PID {0}); exiting." -f (($existing.ProcessId) -join ', '))
    $mutex.ReleaseMutex()
    $mutex.Dispose()
    return
}

# Keep two weeks of logs.
Get-ChildItem -Path $logDir -Filter '*-*.log' -File |
    Where-Object { $_.Name -match '^(bot|wrapper)-\d{8}\.log$' -and $_.LastWriteTime -lt (Get-Date).AddDays(-14) } |
    Remove-Item -Force -ErrorAction SilentlyContinue

$env:PYTHONUNBUFFERED = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:BOT_LOG_FILE = $log
Set-Location $root

$delay = $RestartDelaySeconds
Write-Log ("Starting wrapper (PID {0}) with {1}" -f $PID, $python)

try {
    while ($true) {
        $started = Get-Date
        Write-Log 'Bot process starting.'
        & cmd.exe /d /c $launcher
        $code = $LASTEXITCODE
        $ranSeconds = [int]((Get-Date) - $started).TotalSeconds

        Write-Log ("Bot exited with code {0} after {1}s." -f $code, $ranSeconds)

        if ($code -eq 0) {
            Write-Log 'Clean exit; not restarting.'
            break
        }

        # Back off only while the bot keeps crashing quickly; reset after a healthy run.
        if ($ranSeconds -ge 300) { $delay = $RestartDelaySeconds }
        Write-Log ("Restarting in {0}s." -f $delay)
        Start-Sleep -Seconds $delay
        $delay = [Math]::Min($delay * 2, $MaxRestartDelaySeconds)
    }
} finally {
    $mutex.ReleaseMutex()
    $mutex.Dispose()
}
