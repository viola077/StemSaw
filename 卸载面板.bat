@echo off
setlocal EnableDelayedExpansion
set "DEST=%APPDATA%\Adobe\CEP\extensions\StemSaw"
set "BAK=%~dp0playerdebugmode_backup.txt"

if exist "%BAK%" (
  for /f "usebackq tokens=1,2,3 delims==" %%a in ("%BAK%") do (
    set "KEY=%%a"
    if "!KEY:~0,1!" neq "#" (
      if "%%b"=="ABSENT" (
        reg delete "HKCU\Software\Adobe\%%a" /v PlayerDebugMode /f >nul 2>&1
      ) else (
        reg add "HKCU\Software\Adobe\%%a" /v PlayerDebugMode /t %%b /d %%c /f >nul
      )
    )
  )
  del "%BAK%"
  echo 注册表 PlayerDebugMode 已恢复原值。
) else (
  echo [提示] 未找到备份文件，跳过注册表恢复。
)

if exist "%DEST%" rmdir /s /q "%DEST%"
echo 扩展目录已删除。重启 Premiere 生效。
pause
