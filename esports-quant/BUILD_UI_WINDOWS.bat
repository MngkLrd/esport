@echo off
cd /d "%~dp0frontend"
where node >nul 2>nul
if errorlevel 1 (
  echo Install Node.js 20.9 or newer: https://nodejs.org/
  exit /b 1
)
where bun >nul 2>nul
if errorlevel 1 (
  echo Install Bun: https://bun.sh/docs/installation
  echo You can also install it with npm install -g bun
  exit /b 1
)
call bun install --frozen-lockfile
if errorlevel 1 exit /b 1
call bun run typecheck
if errorlevel 1 exit /b 1
call bun run build
if errorlevel 1 exit /b 1
if not exist out\index.html exit /b 1
exit /b 0
