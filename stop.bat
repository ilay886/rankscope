@echo off
REM Stop RankScope if it is running in the background.
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }"
echo RankScope stopped.
if not "%1"=="nopause" pause
