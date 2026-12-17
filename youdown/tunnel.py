"""Internet access through a free Cloudflare quick tunnel (no account, no port forwarding).

cloudflared is downloaded automatically. It prints a random
https://<words>.trycloudflare.com address which works from anywhere.

The address is only shown once the tunnel is registered with Cloudflare AND
answers from the internet: phones that look up a name too early cache the
"does not exist" answer (DNS_PROBE_FINISHED_NXDOMAIN) for a while.
"""
import logging
import re
import subprocess
import threading
import time

from . import events, net, tools
from .paths import IS_WINDOWS

log = logging.getLogger("youdown.tunnel")
URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")

state = {"status": "off", "url": "", "error": "", "note": ""}   # off, starting, on, error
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
        _set(status="starting", url="", error="", note="Starting the tunnel…")
    threading.Thread(target=_run, daemon=True).start()
    return dict(state)


def _verify(url: str, proc) -> bool:
    """Wait until the public address really reaches this app."""
    time.sleep(4)  # give Cloudflare's DNS a moment before the first lookup
    for _ in range(20):
        if proc.poll() is not None or state["status"] == "off":
            return False
        try:
            with net.open_url(url + "/api/ping", timeout=8) as r:
                if b"YouDown" in r.read():
                    return True
        except Exception:
            pass
        time.sleep(3)
    return False


def _run():
    global _proc
    try:
        _set(note="Downloading the tunnel helper (first time only)…" if not tools.find("cloudflared") else "Connecting to Cloudflare…")
        exe = tools.ensure("cloudflared")
        _set(note="Connecting to Cloudflare…")
        flags = subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0
        _proc = proc = subprocess.Popen(
            [str(exe), "tunnel", "--no-autoupdate", "--protocol", "http2", "--url", f"http://127.0.0.1:{_port}"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
            creationflags=flags)
        url, last_err, verifying = "", "", False
        for line in proc.stdout:
            low = line.lower()
            if "failed" in low or " err " in line.lower():
                last_err = line.strip()[-220:]
            m = URL_RE.search(line)
            if m and not url:
                url = m.group(0)
                _set(note="Registering the address…")
            if url and not verifying and ("registered tunnel connection" in low or "connection registered" in low):
                verifying = True
                _set(note="Checking the address works from the internet…")

                def check(u=url, p=proc):
                    if _verify(u, p):
                        _set(status="on", url=u, note="", error="")
                        log.info("Tunnel up at %s", u)
                    elif p.poll() is None and state["status"] == "starting":
                        # registered but our own check failed (e.g. the PC's DNS): show it anyway
                        _set(status="on", url=u, error="",
                             note="If it doesn't open yet, wait a minute and reload.")
                threading.Thread(target=check, daemon=True).start()
        code = proc.wait()
        if state["status"] != "off" and _proc is proc:
            msg = f"Tunnel stopped (code {code}). Check your internet connection."
            if last_err:
                msg += " Details: " + last_err
            _set(status="error", url="", error=msg, note="")
    except Exception as e:
        log.error("Tunnel failed: %s", e)
        _set(status="error", url="", error=str(e), note="")


def stop():
    global _proc
    with _lock:
        _set(status="off", url="", error="", note="")
        p, _proc = _proc, None
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(5)
            except Exception:
                p.kill()
    return dict(state)
