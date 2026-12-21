@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" (
  echo Once "kur.bat" dosyasini calistirin.
  pause
  exit /b 1
)
echo YouTube girisi: tarayicida videolari yuklemek istedigin KANALIN hesabini sec.
".venv\Scripts\python.exe" -m app.auto --giris
echo.
pause
