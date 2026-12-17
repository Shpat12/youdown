"""Starts YouDown: updates libraries, launches the server, opens the UI, shows a tray icon."""
import argparse
import logging
import logging.handlers
import os
import socket
import sys
import threading
import time
import webbrowser

from . import APP_NAME, __version__
from .paths import FROZEN, LOG_FILE


def setup_logging(verbose=False):
    handlers = [logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=2_000_000, backupCount=2, encoding="utf-8")]
    if sys.stdout and not FROZEN:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def _fix_std_streams():
    # windowed PyInstaller builds have no console: give libraries somewhere to write
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")


def _already_running(port: int) -> bool:
    from . import net
    try:
        with net.open_url(f"http://127.0.0.1:{port}/api/ping", timeout=2) as r:
            return APP_NAME.encode() in r.read()
    except Exception:
        return False


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if os.name != "nt":  # ignore sockets of a just-closed instance (TIME_WAIT)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False


def main():
    _fix_std_streams()
    parser = argparse.ArgumentParser(prog="youdown", description=f"{APP_NAME} {__version__}")
    parser.add_argument("--port", type=int, help="port for the web server")
    parser.add_argument("--host", default="0.0.0.0", help="interface to listen on (default: all)")
    parser.add_argument("--no-browser", action="store_true", help="don't open the browser")
    parser.add_argument("--no-tray", action="store_true", help="don't show a tray icon")
    parser.add_argument("--verbose", action="store_true")
    args, _ = parser.parse_known_args()
    setup_logging(args.verbose)
    log = logging.getLogger("youdown")
    log.info("Starting %s %s", APP_NAME, __version__)

    from . import settings
    settings.load()

    # use the newest downloaded yt-dlp before anything imports it
    from . import libs
    libs.activate()

    port = args.port or int(settings.get("port") or 8765)
    url = f"http://127.0.0.1:{port}"
    if _already_running(port):
        log.info("Already running - opening the browser")
        webbrowser.open(url)
        return
    while not _port_free(port):
        port += 1
    url = f"http://127.0.0.1:{port}"

    from . import appupdate, library, server, tools, tunnel
    library.load()
    server.PORT["value"] = port

    # downloads waiting for a device don't survive a restart (the queue is gone too)
    import shutil
    from . import jobs
    for d in jobs.OUTBOX.iterdir():
        shutil.rmtree(d, ignore_errors=True)

    def housekeeping():
        while True:
            time.sleep(600)
            jobs.cleanup_outbox()

    threading.Thread(target=housekeeping, daemon=True).start()
    threading.Thread(target=tools.prefetch, daemon=True).start()
    threading.Thread(target=libs.background_loop, daemon=True).start()
    if settings.get("auto_update_app"):
        threading.Thread(target=appupdate.check, daemon=True).start()
    import uvicorn
    config = uvicorn.Config(server.app, host=args.host, port=port, log_level="warning",
                            access_log=False, log_config=None, timeout_keep_alive=30)
    srv = uvicorn.Server(config)

    # second listener, only on this PC, used by the internet tunnel: everything arriving
    # here counts as "remote" and must log in with the PIN
    from . import auth
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        tport = s.getsockname()[1]
    auth.TUNNEL_PORT["value"] = tport
    tsrv = uvicorn.Server(uvicorn.Config(server.app, host="127.0.0.1", port=tport, log_level="warning",
                                         access_log=False, log_config=None, timeout_keep_alive=30))
    threading.Thread(target=tsrv.run, daemon=True).start()
    if settings.get("auto_tunnel"):
        tunnel.start(tport)

    def open_browser():
        for _ in range(50):
            if srv.started:
                break
            time.sleep(0.1)
        webbrowser.open(url)

    if settings.get("open_browser") and not args.no_browser:
        threading.Thread(target=open_browser, daemon=True).start()

    def shutdown():
        tunnel.stop()
        srv.should_exit = True

    use_tray = not args.no_tray
    if use_tray:
        try:
            from .tray import run_tray
        except Exception as e:  # no GUI available
            log.info("Tray not available: %s", e)
            use_tray = False

    if use_tray:
        t = threading.Thread(target=srv.run, daemon=True)
        t.start()
        try:
            run_tray(url, port, shutdown)  # blocks until "Quit"
        except Exception as e:
            log.info("Tray failed (%s) - running without it", e)
            t.join()
        shutdown()
        t.join(timeout=5)
    else:
        try:
            srv.run()
        finally:
            tunnel.stop()
    log.info("Bye")
    os._exit(0)


if __name__ == "__main__":
    main()
