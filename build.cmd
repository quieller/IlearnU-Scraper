@echo off
setlocal
cd /d "%~dp0"
python -m PyInstaller --noconfirm --onefile --windowed --name 2BYTE-Sync --add-data "index.html;." --add-data "geist.woff2;." --add-data "geist-LICENSE.txt;." client.py
if errorlevel 1 exit /b 1
dist\2BYTE-Sync.exe --check
exit /b %errorlevel%
