@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Klip Atolyesi
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" (
  echo Once "kur.bat" dosyasini calistirin.
  pause
  exit /b 1
)
echo Klip Atolyesi aciliyor... Tarayicida acilmazsa adres: http://127.0.0.1:8765
echo (Bu pencereyi acik birakin. Isiniz bitince kapatabilirsiniz.)
echo.
".venv\Scripts\python.exe" -m app.server
echo.
echo Program kapandi.
pause
