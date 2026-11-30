@echo off
rem Starts Daily Log on this computer only and opens it in Google Chrome.
rem Optional: set ANTHROPIC_API_KEY first to let Claude read your notes.
cd /d "%~dp0"
title Daily Log - keep this window open
set "CHROME=C:\Program Files\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"

rem Open Chrome 2 seconds later, once the server is up.
if exist "%CHROME%" (
  start "" /min cmd /c "timeout /t 2 /nobreak >nul & start "" "%CHROME%" http://127.0.0.1:4747"
  python server.py --no-browser
) else (
  echo Chrome not found, opening your default browser instead.
  python server.py
)
pause
