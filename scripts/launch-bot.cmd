@echo off
rem Launcher used by run-bot.ps1. BOT_LOG_FILE must point at the log to append to.
rem cmd handles the redirection so PowerShell does not wrap Python's stderr
rem (where all logging goes) into NativeCommandError records.
if "%BOT_LOG_FILE%"=="" exit /b 2
"%~dp0..\.venv\Scripts\python.exe" -m app >> "%BOT_LOG_FILE%" 2>&1
