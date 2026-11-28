@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  python -m esports_quant.webui --legacy
) else (
  py -3 -m esports_quant.webui --legacy
)
pause
