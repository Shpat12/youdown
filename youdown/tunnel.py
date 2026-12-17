"""Internet access through a free Cloudflare quick tunnel (no account, no port forwarding).

cloudflared is downloaded automatically. It prints a random
https://<words>.trycloudflare.com address which works from anywhere.
"""
import logging
import re
import subprocess
import threading
import time

from . import events, tools
from .paths import IS_WINDOWS

log = logging.getLogger("youdown.tunnel")
URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")

state = {"status": "off", "url": "", "error": ""}   # off, starting, on, error
_proc = None
_lock = threading.Lock()
_port = 8765


def _set(**kw):
    state.update(kw)
    events.publish("tunnel", dict(state))


def start(port: int):
    global _port
    _port = port
    with _lock:
        if state["status"] in ("starting", "on"):
            return dict(state)
        _set(status="starting", url="", error="")
    threading.Thread(target=_run, daemon=True).start()
    return dict(state)


def _run():
    global _proc
    try:
        exe = tools.ensure("cloudflared")
        flags = subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0
        _proc = subprocess.Popen(
            [str(exe), "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{_port}"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
            creationflags=flags)
        deadline = time.time() + 60
        last_err = ""
        for line in _proc.stdout:
            if "failed" in line.lower() or " ERR " in line:
                last_err = line.strip()[-220:]
            m = URL_RE.search(line)
            if m and state["status"] != "on":
                _set(status="on", url=m.group(0))
                log.info("Tunnel up at %s", m.group(0))
            if state["status"] == "starting" and time.time() > deadline:
                break
        code = _proc.wait()
        if state["status"] != "off":
            msg = f"Tunnel stopped (code {code}). Check your internet connection."
            if last_err:
                msg += " Details: " + last_err
            _set(status="error", url="", error=msg)
    except Exception as e:
        log.error("Tunnel failed: %s", e)
        _set(status="error", url="", error=str(e))


def stop():
    global _proc
    with _lock:
        _set(status="off", url="", error="")
        if _proc and _proc.poll() is None:
            _proc.terminate()
            try:
                _proc.wait(5)
            except Exception:
                _proc.kill()
        _proc = None
    return dict(state)
