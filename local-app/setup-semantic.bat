@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" py -3.12 -m venv .venv
.venv\Scripts\python.exe -X utf8 -m pip install -r requirements-semantic.txt
if errorlevel 1 goto error
.venv\Scripts\python.exe -X utf8 setup_semantic.py
if errorlevel 1 goto error
echo Restart the app to enable local MiniLM.
pause
exit /b
:error
echo Semantic dependencies installation failed.
pause
exit /b 1
