@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo The project environment is missing. Run SETUP-WINDOWS.bat first.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m census_etl menu
set "RESULT=%ERRORLEVEL%"
echo.
if not "%RESULT%"=="0" echo CensusETL stopped with an error. Review the message above.
pause
exit /b %RESULT%
