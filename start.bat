@echo off
setlocal enabledelayedexpansion
title iLearnU Task Bot
cd /d "%~dp0"

if not exist ".env" goto first_time_setup
goto check_python

:first_time_setup
(
echo # Fill in your details below, then save ^(Ctrl+S^) and close Notepad.
echo DISCORD_BOT_TOKEN=
echo TARGET_CHANNEL_ID=
echo ILEARNU_ID=
echo ILEARNU_PASS=
echo CHECK_INTERVAL_MINUTES=15
echo ILEARNU_BASE_URL=https://www.ilearnu.lu.edu.ph
echo HEADLESS=true
) > ".env"

echo.
echo ============================================================
echo   FIRST-TIME SETUP
echo ============================================================
echo   A new .env file has been created and opened in Notepad.
echo   Fill in the 4 blank lines, save ^(Ctrl+S^), then run start.bat again.
echo ============================================================
start "" notepad ".env"
pause
exit /b 0

:check_python
set "PY_CMD="

:: 1. Try Windows Python launcher (py -3)
where py >nul 2>&1
if %errorlevel%==0 (
    py -3 --version >nul 2>&1 && set "PY_CMD=py -3"
)

:: 2. Try python in PATH (skip Microsoft Store WindowsApps stub)
if not defined PY_CMD (
    for /f "delims=" %%I in ('where python 2^>nul') do (
        echo %%I | findstr /i "WindowsApps" >nul
        if errorlevel 1 (
            "%%I" --version >nul 2>&1 && if not defined PY_CMD set "PY_CMD="%%I""
        )
    )
)

:: 3. Fallback: scan standard Windows install folders
if not defined PY_CMD (
    for /d %%D in ("%LocalAppData%\Programs\Python\Python*" "C:\Python*" "%ProgramFiles%\Python*") do (
        if exist "%%D\python.exe" (
            if not defined PY_CMD set "PY_CMD="%%D\python.exe""
        )
    )
)

if not defined PY_CMD (
    echo.
    echo [!] Python was not found.
    echo     Install Python 3.11+ from https://www.python.org/downloads/
    echo     Check "Add Python to PATH" during installation, then try again.
    echo.
    pause
    exit /b 1
)

echo [OK] Using Python: %PY_CMD%

%PY_CMD% -c "import discord, dotenv, playwright" >nul 2>&1
if errorlevel 1 (
    echo Installing required packages for the first time...
    %PY_CMD% -m pip install discord.py python-dotenv playwright
    if errorlevel 1 (
        echo.
        echo [!] pip install failed. Check your internet connection.
        pause
        exit /b 1
    )
    %PY_CMD% -m playwright install chromium
)

cls
echo ============================================================
echo   iLearnU Task Bot
echo ============================================================
echo.
echo   Commands in Discord:
echo     /check    - Scan iLearnU now for new tasks
echo     /tasks    - View latest saved tasks
echo     /status   - Check bot status
echo.
echo   Files:
echo     .env                  - Edit your token, ID, or password
echo     enable_autostart.bat  - Run silently on Windows login
echo     disable_autostart.bat - Stop and disable auto-start
echo.
echo   To stop the bot: close this window or press Ctrl+C.
echo ============================================================
echo.

%PY_CMD% bot.py
echo.
echo [Bot stopped]
pause