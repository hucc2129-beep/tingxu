@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Missing .venv. Follow README.md to create the Python environment first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" "deploy\run_local.py"
if errorlevel 1 pause
