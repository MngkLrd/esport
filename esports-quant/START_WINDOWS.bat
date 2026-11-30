@echo off
setlocal
cd /d "%~dp0"

if not exist "frontend\out\index.html" (
  if exist "frontend\package.json" (
    call BUILD_UI_WINDOWS.bat
    if errorlevel 1 (
      echo Frontend build failed. See the error above.
      pause
      exit /b 1
    )
  ) else (
    echo The packaged frontend is missing.
    echo Extract the complete Esports Quant ZIP again, preserving the frontend folder.
    pause
    exit /b 1
  )
)

call SETUP_PYTHON_WINDOWS.bat
if errorlevel 1 (
  pause
  exit /b 1
)

".venv\Scripts\python.exe" -m esports_quant.webui
pause
