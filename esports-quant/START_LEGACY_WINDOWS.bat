@echo off
setlocal
cd /d "%~dp0"
call SETUP_PYTHON_WINDOWS.bat
if errorlevel 1 (
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m esports_quant.webui --legacy
pause
