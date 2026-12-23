from __future__ import annotations

import inspect
import os
import socket
import sys
import threading
import time
import traceback
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = ROOT_DIR / "backend"
CRASH_LOG = ROOT_DIR / "desktop_crash.log"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.chdir(str(BACKEND_DIR))


def find_free_port(preferred: int = 18765) -> int:
    for port in (preferred, preferred + 1, preferred + 2, 0):
        if port != 0:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                probe.settimeout(0.2)
                if probe.connect_ex(("127.0.0.1", port)) == 0:
                    continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return int(sock.getsockname()[1])
            except OSError:
                continue
    return 18765


def wait_for_server(port: int, timeout_s: float = 15.0) -> bool:
    import urllib.request

    url = f"http://127.0.0.1:{port}/api/health"
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.15)
    return False


def main() -> None:
    from app.core.subprocess_utils import install_windows_no_window_patch

    install_windows_no_window_patch()

    import uvicorn
    import webview
    from app.main import app

    port = find_free_port(18765)
    config = uvicorn.Config(
        app=app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(config)
    server_thread = threading.Thread(target=server.run, daemon=True, name="studio-uvicorn")
    server_thread.start()

    if not wait_for_server(port, timeout_s=18.0):
        raise RuntimeError(f"FastAPI server không phản hồi trên cổng {port}.")

    window = webview.create_window(
        title="ShortVideo 9:16 Studio",
        url=f"http://127.0.0.1:{port}/",
        width=1440,
        height=920,
        min_size=(1120, 720),
        background_color="#0E0F12",
        text_select=True,
    )

    def _on_closed() -> None:
        server.should_exit = True

    window.events.closed += _on_closed

    icon_file = ROOT_DIR / "app_icon.ico"
    start_kwargs: dict[str, object] = {"debug": False}
    try:
        sig = inspect.signature(webview.start)
        if "icon" in sig.parameters and icon_file.exists():
            start_kwargs["icon"] = str(icon_file)
    except Exception:
        pass

    webview.start(**start_kwargs)  # type: ignore[arg-type]
    server.should_exit = True
    server_thread.join(timeout=3.0)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        CRASH_LOG.write_text(traceback.format_exc(), encoding="utf-8")
        sys.exit(1)
