@echo off
cd /d "%~dp0"
call start.bat --setup-only
if errorlevel 1 goto error
.venv\Scripts\python.exe -X utf8 -m pip install -r requirements-semantic.txt
if errorlevel 1 goto error
.venv\Scripts\python.exe -X utf8 setup_semantic.py
if errorlevel 1 goto error
echo Restart the app to enable local MiniLM.
if not defined CI pause
exit /b
:error
echo Semantic dependencies installation failed.
if not defined CI pause
exit /b 1
