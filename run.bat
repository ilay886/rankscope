@echo off
REM Start RankScope on http://localhost:8000 (sets itself up on first run)
cd /d "%~dp0"
title RankScope

REM Find Python: prefer the "py" launcher (works even if Python isn't on PATH)
set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY (
  python --version >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo.
  echo  Python is not installed.
  echo  Install it from https://www.python.org/downloads/ ^(tick "Add Python to PATH"^),
  echo  then double-click run.bat again.
  echo.
  pause
  exit /b 1
)

if not exist .venv\Scripts\uvicorn.exe (
  echo First run: setting up RankScope, this takes a minute...
  %PY% -m venv .venv || goto :fail
  .venv\Scripts\python -m pip install -q --disable-pip-version-check --prefer-binary -r requirements.txt || goto :fail
)
REM After an update: install any newly required packages
.venv\Scripts\python -c "import cryptography" >nul 2>&1 || .venv\Scripts\python -m pip install -q --disable-pip-version-check --prefer-binary -r requirements.txt || goto :fail
REM Stronger password storage needs cryptography 44 or newer. If this update fails (no internet), RankScope still starts.
.venv\Scripts\python -c "from cryptography.hazmat.primitives.kdf.argon2 import Argon2id" >nul 2>&1 || .venv\Scripts\python -m pip install -q --disable-pip-version-check --prefer-binary "cryptography>=44" tzdata >nul 2>&1
if not exist .env copy .env.example .env >nul

REM Already running in the background? Just open it.
powershell -NoProfile -Command "if(Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue){exit 0}else{exit 1}"
if not errorlevel 1 (
  start "" http://localhost:8000
  exit /b 0
)

echo.
echo  RankScope is running at http://localhost:8000
echo  Keep this window open while you use it. Close it to stop RankScope.
echo.
start "" http://localhost:8000
.venv\Scripts\uvicorn app.main:app --host 127.0.0.1 --port 8000
echo.
echo RankScope stopped.
pause
exit /b 0

:fail
echo.
echo  Setup failed - see the message above.
rmdir /s /q .venv 2>nul
echo.
pause
exit /b 1
