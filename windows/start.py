"""Start AutoSys on Windows and open it in the browser (used by START.bat)."""
import os
import socket
import sys
import threading
import time
import webbrowser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = int(os.environ.get("PORT", 5001))
URL = f"http://127.0.0.1:{PORT}"


def answers():
    """True if a program is already listening on the port."""
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def open_when_ready():
    """Wait for the server (the first start is slow), then open the browser."""
    for _ in range(180):
        if answers():
            webbrowser.open(URL)
            return
        time.sleep(1)


if __name__ == "__main__":
    os.chdir(ROOT)
    sys.path.insert(0, ROOT)
    if answers():
        print(f"AutoSys (or another program) is already running at {URL}")
        webbrowser.open(URL)
        sys.exit(0)
    print("Starting AutoSys. The first start can take a minute...")
    threading.Thread(target=open_when_ready, daemon=True).start()

    from app import create_app
    # Only this computer can open it. The reloader and debugger are for development.
    create_app().run(host="127.0.0.1", port=PORT, use_reloader=False, use_debugger=False)
