@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title Klip Atolyesi - YouTube bileseni guncelle
if not exist ".venv\Scripts\python.exe" (
  echo Once kur.bat dosyasina cift tiklayin.
  pause
  exit /b 1
)
echo YouTube indirme bileseni guncelleniyor...
".venv\Scripts\python.exe" -m pip install -U "yt-dlp[default]" deno
echo.
echo Bitti. Simdi baslat.bat ile tekrar acin.
pause
