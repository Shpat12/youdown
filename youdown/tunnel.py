"""Internet access ("From anywhere") without router setup or accounts.

Providers, tried in order (Settings can pin one):
  1. Cloudflare quick tunnel  -> https://<words>.trycloudflare.com   (cloudflared, auto-downloaded)
  2. localhost.run            -> https://<id>.lhr.life                (the ssh client built into Windows 10/11)

The tunnel points at a separate internal port (see main.py), so every request
coming through it is treated as remote and needs the PIN, whatever headers
the provider adds or leaves out.

An address is only shown once a public DNS resolver knows it and it answers;
a phone that looks a name up too early caches "does not exist"
(DNS_PROBE_FINISHED_NXDOMAIN / ERR_NAME_NOT_RESOLVED) for a while. When a
provider's address never becomes resolvable we stop it and try the next one.
"""
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse

from . import events, net, settings, tools
from .paths import DATA_DIR, IS_WINDOWS

log = logging.getLogger("youdown.tunnel")

CF_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
LHR_RE = re.compile(r"https://[a-z0-9-]+\.(?:lhr\.life|localhost\.run)")
PROVIDERS = {"cloudflare": "Cloudflare", "localhostrun": "localhost.run"}

state = {"status": "off", "url": "", "error": "", "note": "", "provider": ""}   # off, starting, on, error
_proc = None
_lock = threading.Lock()
_port = 0          # internal port the tunnel forwards to
_gen = 0           # increments on every start/stop so old threads quit


def _set(**kw):
    state.update(kw)
    events.publish("tunnel", dict(state))


def start(port: int):
    global _port, _gen
    _port = port
    with _lock:
        if state["status"] in ("starting", "on"):
            return dict(state)
        _gen += 1
        _set(status="starting", url="", error="", note="Starting…", provider="")
    threading.Thread(target=_run, args=(_gen,), daemon=True).start()
    return dict(state)


def stop():
    global _gen
    with _lock:
        _gen += 1
        _set(status="off", url="", error="", note="", provider="")
        _kill()
    return dict(state)


def _kill():
    global _proc
    p, _proc = _proc, None
    if p and p.poll() is None:
        p.terminate()
        try:
            p.wait(5)
        except Exception:
            p.kill()


# ---------------------------------------------------------------- checks

def resolves_publicly(host: str) -> bool:
    """Ask public DNS-over-HTTPS resolvers (not the PC's DNS) whether the name exists."""
    for url in (f"https://cloudflare-dns.com/dns-query?name={urllib.parse.quote(host)}&type=A",
                f"https://dns.google/resolve?name={urllib.parse.quote(host)}&type=A"):
        try:
            d = net.get_json(url, timeout=8, headers={"Accept": "application/dns-json"})
            if d.get("Status") == 0 and any(a.get("type") in (1, 5) for a in d.get("Answer") or []):
                return True
        except Exception:
            continue
    return False


def answers(url: str) -> bool:
    try:
        with net.open_url(url + "/api/ping", timeout=10) as r:
            return b"YouDown" in r.read()
    except Exception:
        return False


def _wait_ready(url: str, proc, gen, timeout=75) -> str:
    """'ok', 'dns-only' (resolvable but this PC can't reach it) or '' (never became resolvable)."""
    host = urllib.parse.urlparse(url).hostname
    time.sleep(3)
    deadline = time.time() + timeout
    seen_dns = False
    while time.time() < deadline:
        if gen != _gen or proc.poll() is not None:
            return ""
        if answers(url):
            return "ok"
        if not seen_dns and resolves_publicly(host):
            seen_dns = True
        if seen_dns and time.time() > deadline - timeout / 2:
            return "dns-only"
        time.sleep(4)
    return "dns-only" if seen_dns else ""


# ---------------------------------------------------------------- providers

def _popen(args):
    flags = subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0
    return subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace", creationflags=flags)


def _find_ssh():
    p = shutil.which("ssh")
    if p:
        return p
    if IS_WINDOWS:
        c = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "OpenSSH", "ssh.exe")
        if os.path.exists(c):
            return c
    return None


def _launch(provider: str):
    """Start a provider; returns (process, regex for its address)."""
    if provider == "cloudflare":
        if not tools.find("cloudflared"):
            _set(note="Downloading the Cloudflare helper (first time only)…")
        exe = tools.ensure("cloudflared")
        return _popen([str(exe), "tunnel", "--no-autoupdate", "--protocol", "http2",
                       "--url", f"http://127.0.0.1:{_port}"]), CF_RE
    ssh = _find_ssh()
    if not ssh:
        raise RuntimeError("the ssh client is not installed (Windows: Settings → Apps → Optional features → OpenSSH Client)")
    known = DATA_DIR / "known_hosts"
    return _popen([ssh, "-T", "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={known}",
                   "-o", "ServerAliveInterval=30", "-o", "ExitOnForwardFailure=yes", "-o", "BatchMode=yes",
                   "-R", f"80:127.0.0.1:{_port}", "nokey@localhost.run", "--", "--output", "json"]), LHR_RE


def _address(line: str, rx):
    m = rx.search(line)
    if m:
        return m.group(0)
    if line.lstrip().startswith("{"):
        try:
            d = json.loads(line)
            addr = d.get("address") or d.get("listen_host") or ""
            if addr:
                return addr if addr.startswith("http") else "https://" + addr
        except Exception:
            pass
    return ""


def _try(provider: str, gen: int):
    """Run one provider. Returns True if it came up (and keeps running until stopped)."""
    global _proc
    name = PROVIDERS[provider]
    _set(note=f"Connecting through {name}…", provider=name)
    proc, rx = _launch(provider)
    _proc = proc
    url, last_err = "", ""

    def reader():
        nonlocal url, last_err
        for line in proc.stdout:
            low = line.lower()
            if "error" in low or "failed" in low or "denied" in low:
                last_err = line.strip()[-220:]
            if not url:
                url = _address(line, rx)
                if url:
                    _set(note=f"Checking {name} address works from the internet…")

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    deadline = time.time() + 45
    while not url and time.time() < deadline and proc.poll() is None and gen == _gen:
        time.sleep(0.5)
    if gen != _gen:
        return True
    if not url:
        _kill()
        raise RuntimeError(f"{name} gave no address" + (f": {last_err}" if last_err else ""))
    ready = _wait_ready(url, proc, gen)
    if gen != _gen:
        return True
    if not ready:
        _kill()
        raise RuntimeError(f"{name} address never became reachable")
    note = "" if ready == "ok" else "Works from the internet, but this PC's network can't open it — try it on your phone."
    _set(status="on", url=url, note=note, error="")
    log.info("Tunnel up via %s at %s", name, url)
    code = proc.wait()
    if gen == _gen:
        msg = f"{name} disconnected (code {code})."
        if last_err:
            msg += " " + last_err
        raise RuntimeError(msg)
    return True


def _run(gen: int):
    choice = settings.get("tunnel_provider") or "auto"
    order = [choice] if choice in PROVIDERS else ["cloudflare", "localhostrun"]
    errors = []
    for provider in order:
        if gen != _gen:
            return
        try:
            _try(provider, gen)
            return
        except Exception as e:
            log.warning("Tunnel via %s failed: %s", provider, e)
            errors.append(f"{PROVIDERS[provider]}: {e}")
            _kill()
    if gen == _gen:
        _set(status="error", url="", note="", provider="",
             error=" · ".join(errors) + " — check the PC's internet connection or firewall, then try again.")
