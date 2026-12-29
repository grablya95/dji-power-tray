@echo off
setlocal
cd /d "%~dp0"

set "PYTHON_CMD="
set "PYTHON_ARGS="

py -3 --version >nul 2>nul
if not errorlevel 1 (
  set "PYTHON_CMD=py"
  set "PYTHON_ARGS=-3"
) else (
  python --version >nul 2>nul
  if not errorlevel 1 set "PYTHON_CMD=python"
)

if not defined PYTHON_CMD goto no_python

if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" --version >nul 2>nul
  if errorlevel 1 (
    echo Repairing incomplete virtual environment...
    %PYTHON_CMD% %PYTHON_ARGS% -m venv --clear ".venv"
    if errorlevel 1 goto venv_failed
  )
) else (
  echo Creating virtual environment...
  %PYTHON_CMD% %PYTHON_ARGS% -m venv --clear ".venv"
  if errorlevel 1 goto venv_failed
)

".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed

start "" ".venv\Scripts\pythonw.exe" "%~dp0start_app.py"
exit /b 0

:no_python
echo No usable Python 3 installation was found.
echo Install Python 3.10 or newer from https://www.python.org/downloads/windows/
pause
exit /b 1

:venv_failed
echo Could not create the virtual environment with: %PYTHON_CMD% %PYTHON_ARGS%
%PYTHON_CMD% %PYTHON_ARGS% --version
echo Check that Python is installed correctly, then run this file again.
pause
exit /b 1

:failed
echo Setup failed. Check your internet connection and Python installation.
pause
exit /b 1

