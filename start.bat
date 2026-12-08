@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Virtual environment missing. Run install.ps1 first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" run.py %*
pause
