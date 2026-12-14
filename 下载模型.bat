@echo off
:: ============================================================
::  StemSaw - 下载 AI 模型
:: ============================================================
title StemSaw - Download Models
chcp 65001 > nul 2>&1

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0get_models.ps1"

pause
exit /b %ERRORLEVEL%
