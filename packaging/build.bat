@echo off
rem Builds dist\Event-TRAINer.exe. Needs Python with requirements.txt and pyinstaller installed.
cd /d "%~dp0.."
python -m PyInstaller --noconfirm --clean --onefile --console --name Event-TRAINer --icon packaging\icon.ico ^
  --paths . --collect-submodules app --collect-submodules uvicorn --collect-all curl_cffi --collect-all garminconnect --collect-all ua_generator ^
  --add-data "app/locales;app/locales" --add-data "templates;templates" ^
  --add-data "static/app.js;static" --add-data "static/style.css;static" --add-data "static/loco.svg;static" --add-data "static/loco-dark.svg;static" ^
  --exclude-module PIL --exclude-module tkinter packaging\start_app.py
