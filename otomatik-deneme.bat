@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
echo DENEME: kanal taranir, hangi videolarin secilecegi gosterilir. Hicbir sey indirilmez/yuklenmez.
".venv\Scripts\python.exe" -m app.auto --deneme
echo.
pause
