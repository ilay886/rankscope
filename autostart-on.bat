@echo off
REM Run RankScope in the background and start it automatically when Windows starts.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Run run.bat once first so RankScope can set itself up.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup')+'\RankScope.lnk');" ^
  "$s.TargetPath='wscript.exe'; $s.Arguments='\"%~dp0start-background.vbs\"'; $s.WorkingDirectory='%~dp0'; $s.Description='RankScope SEO'; $s.Save()"
powershell -NoProfile -Command "if(Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue){exit 0}else{exit 1}"
if errorlevel 1 wscript.exe "%~dp0start-background.vbs"
timeout /t 4 >nul
start "" http://localhost:8000
echo.
echo  RankScope now runs in the background and starts with Windows.
echo  Open it any time at http://localhost:8000 (bookmark it).
echo  To stop it: stop.bat   To turn off auto-start: autostart-off.bat
echo.
pause
