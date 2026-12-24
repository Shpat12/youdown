"""Entry point used by the Android app (called from Kotlin through Chaquopy).

The phone runs the very same server as the PC. The app's WebView shows the UI
from http://127.0.0.1:<port>, and other devices on the Wi-Fi can use it too.
"""
import logging
import os
import shutil
import threading
import time

_started = False


def start(data_dir: str, download_dir: str, native_dir: str, port: int = 8765) -> int:
    """Start the server in a background thread. Safe to call more than once."""
    global _started
    if _started:
        return port
    _started = True
    os.environ["YOUDOWN_DATA"] = data_dir
    os.environ["YOUDOWN_PLATFORM"] = "android"
    os.environ["YOUDOWN_NATIVE_DIR"] = native_dir
    os.environ.setdefault("HOME", data_dir)

    from . import main as desktop_main
    desktop_main.setup_logging()
    log = logging.getLogger("youdown")

    from . import settings
    from .paths import SETTINGS_FILE
    first_run = not SETTINGS_FILE.exists()
    data = settings.load()
    if first_run or not os.access(os.path.dirname(data.get("download_dir") or "/") or "/", os.W_OK):
        settings.update({"download_dir": download_dir, "open_browser": False})

    from . import libs
    libs.activate()

    from . import jobs, library, server, tools
    library.load()
    server.PORT["value"] = port
    for d in jobs.OUTBOX.iterdir():
        shutil.rmtree(d, ignore_errors=True)
    tools.prefetch_android()

    def housekeeping():
        while True:
            time.sleep(600)
            jobs.cleanup_outbox()

    threading.Thread(target=housekeeping, daemon=True).start()
    threading.Thread(target=libs.background_loop, daemon=True).start()

    def serve():
        import uvicorn
        config = uvicorn.Config(server.app, host="0.0.0.0", port=port, log_level="warning",
                                access_log=False, log_config=None, timeout_keep_alive=30)
        log.info("YouDown (Android) serving on port %s", port)
        uvicorn.Server(config).run()

    threading.Thread(target=serve, daemon=True, name="youdown-server").start()
    return port
