@echo off
REM Stop starting RankScope with Windows (and stop it now).
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\RankScope.lnk" 2>nul
call "%~dp0stop.bat" nopause
echo RankScope will no longer start with Windows.
pause
