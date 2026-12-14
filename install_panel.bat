@echo off
chcp 936 >nul 2>&1
setlocal EnableDelayedExpansion
rem ============================================================
rem  StemSaw - Premiere Pro panel installer (M6 / pr-preview)
rem  by viola
rem  用法：双击即可；或由 setup.bat 静默调用（/silent）
rem ============================================================
set "SRC=%~dp0panel"
set "DEST=%APPDATA%\Adobe\CEP\extensions\StemSaw"
set "BAK=%~dp0playerdebugmode_backup.txt"

if not exist "%SRC%\CSXS\manifest.xml" (
  echo [错误] 找不到 panel 目录。请把本脚本放在分发包根目录下运行。
  if /i not "%~1"=="/silent" pause
  exit /b 1
)

rem 首次安装才写备份；重装不覆盖原值记录
if not exist "%BAK%" (
  > "%BAK%" echo # PlayerDebugMode 原值备份（卸载时恢复；ABSENT=原本不存在）
  for %%V in (11 12) do (
    set "VAL=ABSENT"
    set "TYP=REG_SZ"
    for /f "tokens=2,3" %%a in ('reg query "HKCU\Software\Adobe\CSXS.%%V" /v PlayerDebugMode 2^>nul ^| findstr /i PlayerDebugMode') do (
      set "TYP=%%a"
      set "VAL=%%b"
    )
    >> "%BAK%" echo CSXS.%%V=!TYP!=!VAL!
  )
)

for %%V in (11 12) do reg add "HKCU\Software\Adobe\CSXS.%%V" /v PlayerDebugMode /t REG_SZ /d 1 /f >nul

if exist "%DEST%" rmdir /s /q "%DEST%"
xcopy /e /i /y "%SRC%" "%DEST%" >nul
if errorlevel 1 (
  echo [错误] 复制面板失败。
  if /i not "%~1"=="/silent" pause
  exit /b 1
)

rem 写入分发包根目录（面板据此定位包内 runtime / models / tools / src）
set "PKGROOT=%~dp0"
if "%PKGROOT:~-1%"=="\" set "PKGROOT=%PKGROOT:~0,-1%"
set "DESTDIR=%DEST%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p=[Environment]::GetEnvironmentVariable('PKGROOT'); $d=[Environment]::GetEnvironmentVariable('DESTDIR'); [System.IO.File]::WriteAllText((Join-Path $d 'pkgpath.txt'), $p, (New-Object System.Text.UTF8Encoding($false)))" >nul 2>&1
if errorlevel 1 echo [警告] 写入包路径失败，面板将回落到开发期路径。

echo.
echo 安装完成。重启 Premiere Pro：窗口 → 扩展 → 音轨锯
if /i not "%~1"=="/silent" pause
exit /b 0