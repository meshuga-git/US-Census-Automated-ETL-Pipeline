@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo The project environment is missing. Run SETUP-WINDOWS.bat first.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" deployment\accept_live.py %*
set "RESULT=%ERRORLEVEL%"
echo.
if not "%RESULT%"=="0" echo Live acceptance did not pass. Review the report and error above.
pause
exit /b %RESULT%
