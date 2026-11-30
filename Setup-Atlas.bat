@echo off
setlocal
title Atlas AI Desktop OS — One-Click Setup
cd /d "%~dp0"
echo ============================================================
echo   Atlas AI Desktop OS — Unified One-Step Installer
echo ============================================================
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install_atlas.ps1"
if errorlevel 1 (
    echo.
    echo [!] Setup encountered an issue. Review the messages above.
    pause
    exit /b 1
)
echo.
echo [OK] Atlas setup finished! Launching Atlas Dashboard...
call "%~dp0Start-Atlas-Dashboard.cmd"
endlocal
