@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo First start: creating a virtual environment and installing the packages ...
  py -3 -m venv .venv 2>nul || python -m venv .venv
  if not exist .venv\Scripts\python.exe (
    echo Python was not found. Install Python 3.12 or newer from https://www.python.org and try again.
    pause
    exit /b 1
  )
)
.venv\Scripts\python.exe -c "import sys; sys.exit(sys.version_info < (3, 12))"
if errorlevel 1 (
  echo Python 3.12 or newer is needed. Install it from https://www.python.org and try again.
  rmdir /s /q .venv
  pause
  exit /b 1
)
.venv\Scripts\python.exe -c "import garminconnect, uvicorn, fastapi" 2>nul || .venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 (
  echo The packages could not be installed, see the message above.
  pause
  exit /b 1
)
echo Event TRAINer is running at http://127.0.0.1:8771 - close this window to stop it.
start "" /min cmd /c "timeout /t 3 /nobreak >nul & start http://127.0.0.1:8771"
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8771
