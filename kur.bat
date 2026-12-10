@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title Klip Atolyesi - Kurulum
echo.
echo ================================================
echo   Klip Atolyesi kurulumu (bir kez yapilir)
echo ================================================
echo.

set "PY="
for %%V in (3.12 3.13 3.11 3.10) do (
  if not defined PY (
    py -%%V --version >nul 2>nul && set "PY=py -%%V"
  )
)
if not defined PY (
  python -c "import sys; sys.exit(0 if (3,10)<=sys.version_info[:2]<=(3,13) else 1)" >nul 2>nul && set "PY=python"
)

if not defined PY (
  echo Uygun Python bulunamadi. Python 3.12 kuruluyor, internet gerekir...
  where winget >nul 2>nul
  if errorlevel 1 (
    echo.
    echo winget bulunamadi. Lutfen https://www.python.org/downloads/ adresinden
    echo Python 3.12 indirip kurun. Kurulumda "Add python.exe to PATH" kutusunu isaretleyin.
    echo Sonra bu dosyaya tekrar cift tiklayin.
    pause
    exit /b 1
  )
  winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
  echo.
  echo Python kuruldu. Simdi bu pencereyi KAPATIN ve kur.bat dosyasina TEKRAR cift tiklayin.
  pause
  exit /b 0
)

echo Python bulundu: %PY%
if not exist ".venv\Scripts\python.exe" (
  echo Sanal ortam olusturuluyor...
  %PY% -m venv .venv
  if errorlevel 1 (
    echo Sanal ortam olusturulamadi.
    pause
    exit /b 1
  )
)

echo Gerekli paketler indiriliyor ve kuruluyor (birkac dakika surebilir)...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo Paket kurulumu basarisiz oldu. Internet baglantinizi kontrol edip tekrar deneyin.
  echo Sorun surerse bu penceredeki yaziyi bana gonderin.
  pause
  exit /b 1
)

echo.
echo ================================================
echo   Kurulum tamam!
echo   Simdi "baslat.bat" dosyasina cift tiklayin.
echo ================================================
pause
