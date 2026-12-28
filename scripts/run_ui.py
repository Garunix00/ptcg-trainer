from __future__ import annotations

import argparse
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import uvicorn


def _find_open_port(host: str, preferred: int) -> int:
    for port in range(preferred, preferred + 15):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    return preferred


def _open_browser(url: str) -> None:
    time.sleep(1.0)
    webbrowser.open(url)


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch PTCG Trainer Local Browser UI.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    port = _find_open_port(args.host, args.port)
    if port != args.port:
        print(f"Note: Port {args.port} is already in use; launching on port {port} instead.")

    url = f"http://{args.host}:{port}"
    print(f"Starting PTCG Trainer Local UI at {url} (Press Ctrl+C to stop)")
    if not args.no_browser:
        threading.Thread(target=_open_browser, args=(url,), daemon=True).start()

    uvicorn.run("src.web.app:app", host=args.host, port=port, reload=False, log_level="info")


if __name__ == "__main__":
    main()
