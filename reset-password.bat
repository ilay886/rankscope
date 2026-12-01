@echo off
REM Reset your RankScope password
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Run run.bat once first.
  pause
  exit /b 1
)
.venv\Scripts\python -m app.reset_password
echo.
pause
