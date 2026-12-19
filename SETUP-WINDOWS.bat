@echo off
setlocal
cd /d "%~dp0"

echo CensusETL M3 - local setup
echo Python 3.11 is preferred. Python 3.11 or newer is required.
echo Setup installs pinned DuckDB and Polars runtime packages.
echo.

py -3.11 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 goto use_py311

python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 goto use_python

py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 goto use_py3

echo ERROR: Python 3.11 or newer was not found.
echo If it is already installed, use its full path to run scripts\setup.py.
echo See docs\INSTALLATION.md for instructions.
set "RESULT=1"
goto finish

:use_py311
py -3.11 scripts\setup.py %*
set "RESULT=%ERRORLEVEL%"
goto finish

:use_python
python scripts\setup.py %*
set "RESULT=%ERRORLEVEL%"
goto finish

:use_py3
py -3 scripts\setup.py %*
set "RESULT=%ERRORLEVEL%"

:finish
echo.
if not "%RESULT%"=="0" echo Setup did not complete. Review the error above.
pause
exit /b %RESULT%
