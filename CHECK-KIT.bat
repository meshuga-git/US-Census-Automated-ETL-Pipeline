@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo The project environment is missing. Run SETUP-WINDOWS.bat first.
    pause
    exit /b 1
)

echo CensusETL M3 - offline acceptance check
echo This check uses synthetic fixtures and original bundled Census data.
echo It does not contact Census services or download packages.
echo.

".venv\Scripts\python.exe" -m census_etl accept --output output/acceptance
set "RESULT=%ERRORLEVEL%"
echo.
if "%RESULT%"=="0" (
    echo Offline acceptance passed. Read output\acceptance\acceptance-report.md.
    echo Live API and target selection checks have separate reported statuses.
) else (
    echo Acceptance did not pass. Review the report and error above.
)
pause
exit /b %RESULT%
