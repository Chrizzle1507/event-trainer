"""Start of the programs for Windows and Mac: no Python needed, the data lives in the user's own folder."""
import multiprocessing
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))     # only matters without PyInstaller

HOST = "127.0.0.1"
PORT = int(os.environ.get("EVENT_TRAINER_PORT", "8771"))
HOME = Path.home() / "Library" / "Application Support" if sys.platform == "darwin" else Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
DATA = Path(os.environ.get("EVENT_TRAINER_DATA") or HOME / "Event TRAINer")


def running(port: int) -> bool:
    """Is this app already answering there?"""
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port}/", timeout=3) as r:
            return b"window.I18N" in r.read()
    except OSError:
        return False


def free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex((HOST, port)) != 0


def show(port: int) -> None:
    if "--no-browser" not in sys.argv:
        webbrowser.open(f"http://{HOST}:{port}")


def show_when_ready(port: int) -> None:
    for _ in range(120):
        if running(port):
            return show(port)
        time.sleep(.5)


def check() -> None:
    """--check: are all parts inside, and does an encrypted connection work? Signs in nowhere."""
    from curl_cffi import requests
    from garminconnect import workout  # noqa: F401
    print("Garmin answers with", requests.get("https://connect.garmin.com", impersonate="chrome", timeout=20).status_code)


def main() -> None:
    if "--check" in sys.argv:
        return check()
    port = PORT
    if not free(port):
        if running(port):
            print("Event TRAINer is already running, opening it in the browser.")
            return show(port)
        port = next(p for p in range(PORT + 1, PORT + 50) if free(p))

    DATA.mkdir(parents=True, exist_ok=True)
    from app import db, garmin_sync                                 # a program file cannot keep data next to itself
    db.DB_PATH, garmin_sync.TOKEN_DIR = DATA / "trainer.db", DATA / ".garmin_token"
    import uvicorn
    from app.main import app

    print(f"Event TRAINer is running at http://{HOST}:{port}\nYour data: {DATA}\nClose this window to stop it.", flush=True)
    threading.Thread(target=show_when_ready, args=(port,), daemon=True).start()
    uvicorn.run(app, host=HOST, port=port, log_level="warning")


if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
        main()
    except Exception as e:  # noqa: BLE001 — the window would close before anybody can read it
        print(f"\nEvent TRAINer could not start: {type(e).__name__}: {e}", flush=True)
        if sys.stdin and sys.stdin.isatty():
            input("Press Enter to close.")
        sys.exit(1)
