@echo off
chcp 65001 >nul
powershell -NoProfile -Command "Unregister-ScheduledTask -TaskName 'KlipAtolyesi-Otomatik' -Confirm:$false; Write-Host 'Otomatik gorev kaldirildi.'"
pause
