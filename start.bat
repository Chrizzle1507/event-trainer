@echo off
cd /d "%~dp0"
echo Starte Garmin Event Trainer auf http://127.0.0.1:8771 ...
start "" http://127.0.0.1:8771
.venv\Scripts\python.exe -m uvicorn app.main:app --port 8771
