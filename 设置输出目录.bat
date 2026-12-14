@echo off
:: ============================================================
::  StemSaw - 设置分轨输出目录
:: ============================================================
title StemSaw - Output Folder
chcp 65001 > nul 2>&1

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0set_output_dir.ps1"

pause
exit /b %ERRORLEVEL%
