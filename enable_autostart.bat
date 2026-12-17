@echo off
title Enable iLearnU Task Bot Auto-Start
cd /d "%~dp0"

if not exist ".env" (
    echo Please run start.bat once first to create and fill in your .env file.
    pause
    exit /b
)

python startup.py install
echo.
echo You can close this window now. The bot will keep running silently.
pause