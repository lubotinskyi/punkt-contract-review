@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "GIGACHAT_CREDENTIALS="
set "CI=true"
if not exist ".venv\Scripts\python.exe" (
  call start.bat --smoke
  if errorlevel 1 goto failed
)
if not exist "reports\local-tests" mkdir "reports\local-tests"
echo Checking contracts, API, logs and export. No paid requests.
".venv\Scripts\python.exe" -X utf8 -m pytest -q --tb=short --junitxml=reports/local-tests/results.xml
if errorlevel 1 goto failed
if not exist "node_modules\playwright" (
  echo Browser tests skipped. Run npm ci --ignore-scripts to enable them.
  goto done
)
if not defined CHROME_PATH if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" set "CHROME_PATH=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
".venv\Scripts\python.exe" -X utf8 tests\run_browser.py
if errorlevel 1 goto failed
:done
echo Done. Python test report: reports\local-tests\results.xml
if "%~1"=="" pause
exit /b 0
:failed
echo Tests failed. See the first error above.
if "%~1"=="" pause
exit /b 1
