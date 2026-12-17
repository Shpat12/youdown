"""Keeps yt-dlp (and its helper packages) up to date without a Python install.

The exe bundles a copy of yt-dlp. On start (and every few hours) we ask PyPI
for the newest release. If it is newer we download the pure-python wheel,
unpack it into the data folder and put it first on sys.path, then hot-reload
the module once no download is running. Nothing needs to be reinstalled.
"""
import importlib
import json
import logging
import shutil
import sys
import threading
import time
import zipfile

from . import events, net
from .paths import LIB_DIR

log = logging.getLogger("youdown.libs")

# PyPI name -> import name
PACKAGES = {"yt-dlp": "yt_dlp", "yt-dlp-ejs": "yt_dlp_ejs"}
STATE_FILE = LIB_DIR / "state.json"
CHECK_EVERY = 6 * 3600

_lock = threading.RLock()
state = {"checking": False, "last_check": 0, "latest": {}, "error": "", "pending_reload": False}


def _read_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text("utf-8"))
    except Exception:
        return {}


def _write_state(d: dict):
    STATE_FILE.write_text(json.dumps(d, indent=2), "utf-8")


def parse_version(v: str):
    parts = []
    for p in str(v).replace("-", ".").split("."):
        num = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(num) if num else 0)
    return tuple(parts)


def _bundled_wheels() -> dict:
    """Wheels shipped inside the exe (see scripts/build.py)."""
    from .paths import resource_dir
    out = {}
    folder = resource_dir() / "bundled_libs"
    if folder.is_dir():
        for whl in folder.glob("*.whl"):
            name, ver = whl.name.split("-")[:2]
            pkg = name.replace("_", "-")
            if pkg in PACKAGES:
                out[pkg] = (ver, whl)
    return out


def _ensure_baseline(st: dict) -> dict:
    """First start of the exe: unpack the bundled wheels so imports come from disk."""
    changed = False
    for pkg, (ver, whl) in _bundled_wheels().items():
        cur = st.get(pkg)
        if cur and (LIB_DIR / cur["dir"]).exists() and parse_version(cur["version"]) >= parse_version(ver):
            continue
        target_name = f"{pkg}-{ver}"
        target = LIB_DIR / target_name
        if not target.exists():
            tmp = LIB_DIR / f"{target_name}.tmp"
            shutil.rmtree(tmp, ignore_errors=True)
            with zipfile.ZipFile(whl) as z:
                z.extractall(tmp)
            tmp.rename(target)
        st[pkg] = {"version": ver, "dir": target_name}
        changed = True
    if changed:
        _write_state(st)
    return st


def activate():
    """Put the newest downloaded packages in front of the bundled ones."""
    st = _read_state()
    try:
        st = _ensure_baseline(st)
    except Exception as e:
        log.error("Could not unpack bundled libraries: %s", e)
    for pkg in PACKAGES:
        info = st.get(pkg)
        if not info:
            continue
        path = LIB_DIR / info["dir"]
        if path.exists():
            p = str(path)
            if p in sys.path:
                sys.path.remove(p)
            sys.path.insert(0, p)


def installed_version(pkg: str) -> str:
    mod = PACKAGES[pkg]
    try:
        if pkg == "yt-dlp":
            from yt_dlp.version import __version__ as v  # type: ignore
            return v
        m = importlib.import_module(mod)
        return getattr(m, "__version__", "") or getattr(m, "version", "") or ""
    except Exception:
        return ""


def versions() -> dict:
    return {pkg: installed_version(pkg) for pkg in PACKAGES}


def _install_wheel(pkg: str, version: str, url: str) -> str:
    target_name = f"{pkg}-{version}"
    target = LIB_DIR / target_name
    if target.exists():
        return target_name
    whl = LIB_DIR / f"{target_name}.whl"
    net.download(url, whl, timeout=120)
    tmp = LIB_DIR / f"{target_name}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(whl) as z:
        z.extractall(tmp)
    tmp.rename(target)
    whl.unlink(missing_ok=True)
    return target_name


def _cleanup(keep: dict):
    for p in LIB_DIR.iterdir():
        if p.is_dir() and p.name not in keep.values():
            if any(p.name.startswith(pkg + "-") for pkg in PACKAGES):
                shutil.rmtree(p, ignore_errors=True)


def check_and_update(force=False) -> dict:
    """Check PyPI and download newer versions. Returns the state dict."""
    with _lock:
        if state["checking"]:
            return state
        state["checking"] = True
        state["error"] = ""
    events.publish("libs", public_state())
    try:
        st = _read_state()
        updated = False
        for pkg in PACKAGES:
            data = net.get_json(f"https://pypi.org/pypi/{pkg}/json")
            latest = data["info"]["version"]
            state["latest"][pkg] = latest
            current = installed_version(pkg)
            if not force and current and parse_version(current) >= parse_version(latest):
                continue
            wheel = next((u for u in data["urls"] if u["packagetype"] == "bdist_wheel"
                          and u["filename"].endswith("py3-none-any.whl")), None)
            if not wheel:
                continue
            log.info("Updating %s %s -> %s", pkg, current, latest)
            st[pkg] = {"version": latest, "dir": _install_wheel(pkg, latest, wheel["url"])}
            updated = True
        if updated:
            _write_state(st)
            _cleanup({k: v["dir"] for k, v in st.items() if isinstance(v, dict) and "dir" in v})
            activate()
            state["pending_reload"] = True
            reload_if_idle()
        state["last_check"] = time.time()
    except Exception as e:  # network errors etc.
        log.warning("Library update check failed: %s", e)
        state["error"] = str(e)
    finally:
        state["checking"] = False
    events.publish("libs", public_state())
    return state


def reload_if_idle() -> bool:
    """Swap the running yt-dlp for the freshly downloaded one when no job uses it."""
    from . import jobs
    if not state["pending_reload"] or jobs.manager.busy():
        return False
    with jobs.manager.ytdlp_lock:
        if jobs.manager.busy():
            return False
        for name in list(sys.modules):
            if any(name == m or name.startswith(m + ".") for m in PACKAGES.values()):
                del sys.modules[name]
        importlib.invalidate_caches()
        try:
            import yt_dlp  # noqa: F401
        except Exception as e:
            log.error("Reloading yt-dlp failed: %s", e)
            return False
    state["pending_reload"] = False
    log.info("yt-dlp reloaded: %s", versions())
    events.publish("libs", public_state())
    return True


def public_state() -> dict:
    return {
        "checking": state["checking"],
        "last_check": state["last_check"],
        "latest": state["latest"],
        "installed": versions(),
        "error": state["error"],
        "pending_reload": state["pending_reload"],
    }


def background_loop():
    from . import settings
    time.sleep(3)
    while True:
        if settings.get("auto_update"):
            check_and_update()
        for _ in range(CHECK_EVERY // 30):
            time.sleep(30)
            if state["pending_reload"]:
                reload_if_idle()
