@echo off
:: ============================================================
::  StemSaw 分轨锯 - 一键安装（内置运行环境，无需 Python）
:: ============================================================
title StemSaw - Setup
chcp 65001 > nul 2>&1

echo.
echo ================================================================
echo   StemSaw 分轨锯 - One-click Setup
echo   DaVinci Resolve Studio Plugin
echo ================================================================
echo.

if not exist "%~dp0runtime\python.exe" (
    echo [ERROR] runtime\python.exe not found.
    echo         Make sure the whole archive was extracted to one folder.
    echo.
    pause
    exit /b 1
)
if not exist "%~dp0setup_portable.ps1" (
    echo [ERROR] setup_portable.ps1 not found.
    echo.
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_portable.ps1"

:: ---------- Premiere Pro panel (optional, pr-preview) ----------
if exist "%~dp0panel\CSXS\manifest.xml" (
    echo.
    echo Installing Premiere Pro panel...
    call "%~dp0install_panel.bat" /silent
    chcp 65001 > nul 2>&1
)

pause
exit /b %ERRORLEVEL%
