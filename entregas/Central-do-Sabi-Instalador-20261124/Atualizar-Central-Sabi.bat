@echo off
setlocal
chcp 65001 >nul
title Atualizar Central do Sabi
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Atualizar-Central-Sabi.ps1" %*
set "result=%errorlevel%"
if not "%result%"=="0" (
  echo.
  echo A atualizacao nao foi concluida. O backup foi preservado.
)
echo.
pause
exit /b %result%
