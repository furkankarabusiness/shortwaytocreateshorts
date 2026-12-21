@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "SAAT=03:00"
set /p SAAT="Her gun saat kacta calissin? (ornek 03:00, Enter = 03:00): "
if "%SAAT%"=="" set "SAAT=03:00"
set "KLASOR=%~dp0"
if "%KLASOR:~-1%"=="\" set "KLASOR=%KLASOR:~0,-1%"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Once "kur.bat" dosyasini calistirin.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "$a=New-ScheduledTaskAction -Execute ($env:KLASOR+'\.venv\Scripts\pythonw.exe') -Argument '-X utf8 -m app.auto' -WorkingDirectory $env:KLASOR; $t=New-ScheduledTaskTrigger -Daily -At $env:SAAT; $s=New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 5) -MultipleInstances IgnoreNew; Register-ScheduledTask -TaskName 'KlipAtolyesi-Otomatik' -Action $a -Trigger $t -Settings $s -Force | Out-Null; Write-Host 'Tamam. Her gun saat' $env:SAAT 'de calisacak (bilgisayar kapaliysa acilinca calisir).'"
echo.
echo Kaldirmak icin: otomatik-kaldir.bat
pause
