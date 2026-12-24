"""Checks GitHub Releases for a newer YouDown and installs it on request."""
import logging
import os
import subprocess
import tempfile
import threading
from pathlib import Path

from . import GITHUB_REPO, __version__, events, net
from .libs import parse_version
from .paths import FROZEN, IS_ANDROID, IS_WINDOWS

log = logging.getLogger("youdown.appupdate")
state = {"current": __version__, "latest": "", "available": False, "url": "", "notes": "",
         "asset": "", "status": "idle", "progress": 0, "error": ""}


def check():
    try:
        rel = net.get_json(f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
                           headers={"Accept": "application/vnd.github+json"})
        latest = rel.get("tag_name", "").lstrip("v")
        state.update(latest=latest, url=rel.get("html_url", ""), notes=(rel.get("body") or "")[:2000])
        state["available"] = bool(latest) and parse_version(latest) > parse_version(__version__)
        asset = ""
        for a in rel.get("assets", []):
            n = a["name"].lower()
            if (IS_WINDOWS and n.endswith("setup.exe")) or (IS_ANDROID and n.endswith(".apk")):
                asset = a["browser_download_url"]
        state["asset"] = asset
    except Exception as e:
        state["error"] = ""  # no release yet / offline: stay quiet
        log.info("App update check skipped: %s", e)
    events.publish("app_update", dict(state))
    return dict(state)


def install():
    """Windows: download the new installer and run it silently, then quit."""
    if not (IS_WINDOWS and FROZEN and state.get("asset")):
        return dict(state, error="Automatic install only works in the Windows app. Use the download link.")
    if state["status"] == "downloading":
        return dict(state)
    state.update(status="downloading", progress=0, error="")
    threading.Thread(target=_install, daemon=True).start()
    return dict(state)


def _install():
    try:
        dest = Path(tempfile.gettempdir()) / "YouDown-Setup.exe"

        def prog(done, total):
            if total:
                state["progress"] = round(done * 100 / total, 1)
                events.publish("app_update", dict(state))

        net.download(state["asset"], dest, progress=prog, timeout=120)
        state["status"] = "installing"
        events.publish("app_update", dict(state))
        subprocess.Popen([str(dest), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/RESTARTAPPLICATIONS"],
                         creationflags=0x00000008)  # DETACHED_PROCESS
        os._exit(0)
    except Exception as e:
        state.update(status="error", error=str(e))
        events.publish("app_update", dict(state))
