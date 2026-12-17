"""Persistent JSON settings."""
import json
import secrets
import threading
from pathlib import Path

from .paths import SETTINGS_FILE, default_download_dir

DEFAULTS = {
    "download_dir": str(default_download_dir()),
    "port": 8765,
    "pin": "",                 # empty -> generated on first start
    "require_pin_lan": True,   # devices on the local network must enter the PIN
    "secret": "",              # used to sign login cookies
    "concurrent": 2,
    "auto_update": True,       # auto-update yt-dlp when a new version is published
    "auto_update_app": True,   # notify about new YouDown releases
    "default_mode": "video",
    "save_to": "device",       # "device": straight to the device that asked; "library": keep on the PC
    "default_quality": "1080",
    "video_container": "mp4",
    "video_codec": "auto",
    "audio_format": "mp3",
    "audio_quality": "320",
    "subtitle_format": "srt",
    "subtitle_langs": ["en"],
    "embed_subs": False,
    "embed_thumbnail": True,
    "embed_metadata": True,
    "playlist_subfolder": True,
    "open_browser": True,
    "auto_tunnel": False,      # start internet access automatically
    "tunnel_provider": "auto", # auto | cloudflare | localhostrun
    "gdrive_client_id": "",
    "gdrive_client_secret": "",
    "gdrive_folder": "YouDown",
    "gdrive_share_link": True,
    "gdrive_token": {},
    "cookies_browser": "",     # optional: chrome / firefox / edge ... for members-only videos
}

PUBLIC_HIDDEN = {"secret", "gdrive_token", "gdrive_client_secret"}

_lock = threading.RLock()
_data: dict = {}


def load() -> dict:
    global _data
    with _lock:
        data = dict(DEFAULTS)
        if SETTINGS_FILE.exists():
            try:
                data.update(json.loads(SETTINGS_FILE.read_text("utf-8")))
            except Exception:
                pass
        changed = False
        if not data.get("secret"):
            data["secret"] = secrets.token_hex(32)
            changed = True
        if not data.get("pin"):
            data["pin"] = f"{secrets.randbelow(1_000_000):06d}"
            changed = True
        _data = data
        if changed or not SETTINGS_FILE.exists():
            save()
        return _data


def save() -> None:
    with _lock:
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_data, indent=2), "utf-8")
        tmp.replace(SETTINGS_FILE)


def get(key, default=None):
    if not _data:
        load()
    return _data.get(key, DEFAULTS.get(key, default))


def all_public() -> dict:
    if not _data:
        load()
    out = {k: v for k, v in _data.items() if k not in PUBLIC_HIDDEN}
    out["gdrive_client_secret_set"] = bool(_data.get("gdrive_client_secret"))
    out["gdrive_connected"] = bool(_data.get("gdrive_token", {}).get("refresh_token"))
    return out


def update(values: dict) -> dict:
    if not _data:
        load()
    with _lock:
        for k, v in values.items():
            if k in DEFAULTS and k not in ("secret",):
                if k == "pin":
                    v = "".join(ch for ch in str(v) if ch.isdigit())[:12]
                    if len(v) < 4:
                        continue
                    if v != _data.get("pin"):
                        _data["secret"] = secrets.token_hex(32)  # log everybody out
                if k == "download_dir":
                    Path(v).expanduser().mkdir(parents=True, exist_ok=True)
                    v = str(Path(v).expanduser())
                if k == "gdrive_client_secret" and not v:
                    continue  # empty means "unchanged"
                _data[k] = v
        save()
    return all_public()


def download_dir() -> Path:
    p = Path(get("download_dir")).expanduser()
    p.mkdir(parents=True, exist_ok=True)
    return p
