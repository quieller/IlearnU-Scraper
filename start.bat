@echo off
cd /d "%~dp0"
if exist "dist\2BYTE-Sync.exe" (
    start "" "dist\2BYTE-Sync.exe"
) else (
    start "" "https://sd2bblockhub-production.up.railway.app/downloads/2BYTE-Sync.exe"
)
