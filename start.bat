@echo off
rem Starts Daily Log on this computer only and opens it in Google Chrome.
rem Optional: set ANTHROPIC_API_KEY first to let Claude read your notes.
cd /d "%~dp0"
title Daily Log - keep this window open
set "CHROME=C:\Program Files\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"

rem Find a real Python. Plain "python" can be the Microsoft Store placeholder, which does nothing.
set "PY="
py --version >nul 2>&1 && set "PY=py"
if not defined PY if exist "%LOCALAPPDATA%\Python\bin\python.exe" set "PY=%LOCALAPPDATA%\Python\bin\python.exe"
if not defined PY python --version >nul 2>&1 && set "PY=python"
if not defined PY (
  echo Python was not found. Install it from https://www.python.org/downloads/ and try again.
  pause
  exit /b 1
)

rem Open Chrome 2 seconds later, once the server is up.
if exist "%CHROME%" (
  start "" /min cmd /c "timeout /t 2 /nobreak >nul & start "" "%CHROME%" http://127.0.0.1:4747"
  "%PY%" server.py --no-browser
) else (
  echo Chrome not found, opening your default browser instead.
  "%PY%" server.py
)
pause
