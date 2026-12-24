"""Filesystem locations used by the app."""
import os
import sys
from pathlib import Path

from . import APP_NAME

FROZEN = getattr(sys, "frozen", False)
IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"
IS_ANDROID = os.environ.get("YOUDOWN_PLATFORM") == "android" or hasattr(sys, "getandroidapilevel")


def resource_dir() -> Path:
    """Directory holding bundled read-only resources (the web UI)."""
    if FROZEN and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "youdown"
    return Path(__file__).resolve().parent


def data_dir() -> Path:
    override = os.environ.get("YOUDOWN_DATA")
    if override:
        p = Path(override)
    elif IS_ANDROID:
        p = Path.home() / "youdown"
    elif IS_WINDOWS:
        p = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / APP_NAME
    elif IS_MAC:
        p = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        p = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / APP_NAME.lower()
    p.mkdir(parents=True, exist_ok=True)
    return p


def default_download_dir() -> Path:
    dl = Path.home() / "Downloads"
    if not dl.exists():
        dl = Path.home()
    return dl / APP_NAME


WEB_DIR = resource_dir() / "web"
DATA_DIR = data_dir()
LIB_DIR = DATA_DIR / "lib"        # auto-updated python libraries (yt-dlp ...)
TOOLS_DIR = DATA_DIR / "tools"    # ffmpeg, deno, cloudflared
for _d in (LIB_DIR, TOOLS_DIR):
    _d.mkdir(parents=True, exist_ok=True)
SETTINGS_FILE = DATA_DIR / "settings.json"
LIBRARY_FILE = DATA_DIR / "library.json"
LOG_FILE = DATA_DIR / "youdown.log"
