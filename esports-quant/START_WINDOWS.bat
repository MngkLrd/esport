@echo off
cd /d "%~dp0"
if exist "frontend\out\index.html" goto run
call BUILD_UI_WINDOWS.bat
if errorlevel 1 (
  echo Frontend build failed. See the error above. No automatic legacy fallback.
  echo You may explicitly use START_LEGACY_WINDOWS.bat instead.
  pause
  exit /b 1
)
:run
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  python -m esports_quant.webui
) else (
  py -3 -m esports_quant.webui
)
pause
