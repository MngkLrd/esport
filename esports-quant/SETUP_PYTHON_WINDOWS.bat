@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" goto verify

where py >nul 2>nul
if not errorlevel 1 goto launcher

where python >nul 2>nul
if errorlevel 1 (
  echo Python 3.11 or 3.12 is required. Install Python from https://www.python.org/downloads/
  exit /b 1
)
python -c "import sys; raise SystemExit(0 if sys.version_info[:2] in ((3,11),(3,12)) else 1)" >nul 2>nul
if errorlevel 1 (
  echo Python 3.11 or 3.12 is required. Install Python 3.12 from https://www.python.org/downloads/
  exit /b 1
)
python -m venv .venv
if errorlevel 1 exit /b 1
goto verify

:launcher
py -3.12 --version >nul 2>nul
if not errorlevel 1 (
  py -3.12 -m venv .venv
  if errorlevel 1 exit /b 1
  goto verify
)
py -3.11 --version >nul 2>nul
if not errorlevel 1 (
  py -3.11 -m venv .venv
  if errorlevel 1 exit /b 1
  goto verify
)
echo Python 3.11 or 3.12 is required. Install Python 3.12 from https://www.python.org/downloads/
exit /b 1

:verify
".venv\Scripts\python.exe" -c "import lightgbm, river, websockets" >nul 2>nul
if not errorlevel 1 exit /b 0

echo Installing Esports Quant Python dependencies. This may take a few minutes...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo Dependency installation failed. Check your internet connection and try again.
  exit /b 1
)
".venv\Scripts\python.exe" -c "import lightgbm, river, websockets"
if errorlevel 1 (
  echo Python dependencies are still unavailable. Check the installation output above.
  exit /b 1
)
exit /b 0
