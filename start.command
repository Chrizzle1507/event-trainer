#!/bin/bash
# Double-click on a Mac to start Event TRAINer. Works on Linux from a terminal as well.
cd "$(dirname "$0")" || exit 1

stop() { echo; echo "$1"; read -r -p "Press Enter to close. "; exit 1; }

if [ ! -x .venv/bin/python ]; then
  found=
  for p in python3.14 python3.13 python3.12 python3; do
    if "$p" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then found=$p; break; fi
  done
  [ -n "$found" ] || stop "Python 3.12 or newer was not found. Install it from https://www.python.org and try again."
  echo "First start: creating a virtual environment and installing the packages ..."
  "$found" -m venv .venv || stop "The virtual environment could not be created, see the message above."
fi
.venv/bin/python -c "import garminconnect, uvicorn, fastapi" 2>/dev/null \
  || .venv/bin/python -m pip install -r requirements.txt \
  || stop "The packages could not be installed, see the message above."

url=http://127.0.0.1:8771
echo "Event TRAINer is running at $url - close this window to stop it."
(sleep 3; open "$url" 2>/dev/null || xdg-open "$url" 2>/dev/null) &
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8771 || stop "The app has stopped, see the message above."
