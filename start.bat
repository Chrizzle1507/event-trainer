@echo off
cd /d "%~dp0"
echo Starte Garmin Event Trainer auf http://localhost:8771 ...
start "" http://localhost:8771
.venv\Scripts\python.exe -m uvicorn app.main:app --port 8771
