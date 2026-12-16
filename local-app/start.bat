@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONUNBUFFERED=1"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -c "import sys; sys.exit(sys.version_info[:2] != (3,12))" >nul 2>&1
  if not errorlevel 1 goto ready
)
if defined PUNKT_PYTHON goto custom
set "PUNKT_PYTHON=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%PUNKT_PYTHON%" (
  "%PUNKT_PYTHON%" -c "import sys; sys.exit(sys.version_info[:2] != (3,12))" >nul 2>&1
  if not errorlevel 1 goto custom
)
py -3.12 -c "import sys" >nul 2>&1
if not errorlevel 1 goto pylauncher
python -c "import sys; sys.exit(sys.version_info[:2] != (3,12))" >nul 2>&1
if not errorlevel 1 goto python
echo Python 3.12 is required. Install it from python.org or set PUNKT_PYTHON.
if "%~1"=="" if not defined CI pause
exit /b 1

:ready
".venv\Scripts\python.exe" -X utf8 launcher.py %*
goto finish
:custom
"%PUNKT_PYTHON%" -X utf8 launcher.py %*
goto finish
:pylauncher
py -3.12 -X utf8 launcher.py %*
goto finish
:python
python -X utf8 launcher.py %*
:finish
if errorlevel 1 (
  if "%~1"=="" if not defined CI pause
  exit /b 1
)
exit /b 0
