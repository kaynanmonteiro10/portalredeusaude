@echo off
setlocal EnableExtensions
title Portal Rede Saude - atualizar pelo Git
cd /d "%~dp0"

echo ============================================
echo  Atualizando o portal a partir do GitHub
echo ============================================
echo.

if not exist ".git" (
  echo ERRO: esta pasta nao e um repositorio Git.
  echo Baixe o projeto do GitHub ou copie a pasta inteira.
  pause
  exit /b 1
)

echo Baixando ultimas alteracoes...
git pull origin main
if errorlevel 1 (
  echo.
  echo ERRO no git pull. Verifique a internet e tente de novo.
  pause
  exit /b 1
)

echo.
echo Reiniciando o portal para carregar o codigo novo...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*portal_server.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"

echo.
echo Pronto. Se o portal estiver rodando pelo Servidor-Portal.bat,
echo ele volta sozinho em alguns segundos.
echo Se nao estiver, abra o Servidor-Portal.bat de novo.
echo.
pause
