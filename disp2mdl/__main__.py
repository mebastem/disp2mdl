"""Start disp2mdl:  python -m disp2mdl [map.bsp] [--port N] [--no-window]"""
import argparse
import logging
import multiprocessing
import os
import subprocess
import threading
import webbrowser
from pathlib import Path
from urllib.parse import quote


def open_window(url):
    """A plain app window from Edge or Chrome when there is one, otherwise a browser tab."""
    for root in (os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")):
        for exe in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
            if root and (Path(root) / exe).is_file():
                subprocess.Popen([str(Path(root) / exe), f"--app={url}", "--window-size=1500,920"])
                return
    webbrowser.open(url)


def main():
    ap = argparse.ArgumentParser(prog="disp2mdl", description="Turn Source displacements into GoldSrc models.")
    ap.add_argument("map", nargs="?", help="open this .bsp straight away")
    ap.add_argument("--port", type=int, default=0, help="fixed port (default: any free one)")
    ap.add_argument("--no-window", action="store_true", help="only print the address")
    a = ap.parse_args()
    from werkzeug.serving import make_server
    from .server import app
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    server = make_server("127.0.0.1", a.port, app, threaded=True)
    url = f"http://127.0.0.1:{server.server_port}/" + (f"#open={quote(str(Path(a.map).resolve()))}" if a.map else "")
    print(f"disp2mdl is running at {url}\nClose this window to quit.", flush=True)
    if not a.no_window:
        threading.Timer(0.3, open_window, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
