@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
echo Otomatik mod simdi calisiyor (uzun surebilir). Bu pencereyi kapatma.
".venv\Scripts\python.exe" -m app.auto
echo.
pause
