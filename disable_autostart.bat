@echo off
title Disable iLearnU Task Bot Auto-Start
cd /d "%~dp0"

python startup.py remove
echo.
pause