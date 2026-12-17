"""Index of everything that was downloaded (shown in the Library tab)."""
import json
import mimetypes
import secrets
import threading
import time
from pathlib import Path

from . import events, net
from .paths import DATA_DIR, LIBRARY_FILE

THUMBS = DATA_DIR / "thumbs"
THUMBS.mkdir(exist_ok=True)

VIDEO_EXT = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".flv", ".m4v", ".3gp", ".ts"}
AUDIO_EXT = {".mp3", ".m4a", ".opus", ".ogg", ".flac", ".wav", ".aac", ".alac", ".weba", ".mka"}
SUB_EXT = {".srt", ".vtt", ".ass", ".ssa", ".lrc", ".ttml", ".srv1", ".srv2", ".srv3", ".json3"}
IMG_EXT = {".jpg", ".jpeg", ".png", ".webp"}

_lock = threading.RLock()
_items: dict = {}


def kind_of(path) -> str:
    ext = Path(path).suffix.lower()
    if ext in VIDEO_EXT:
        return "video"
    if ext in AUDIO_EXT:
        return "audio"
    if ext in SUB_EXT:
        return "subtitle"
    if ext in IMG_EXT:
        return "image"
    return "file"


def mime_of(path) -> str:
    ext = Path(path).suffix.lower()
    special = {".mkv": "video/x-matroska", ".opus": "audio/ogg", ".m4a": "audio/mp4",
               ".srt": "application/x-subrip", ".vtt": "text/vtt", ".flac": "audio/flac",
               ".webm": "video/webm" if kind_of(path) == "video" else "audio/webm",
               ".weba": "audio/webm", ".mka": "audio/x-matroska"}
    return special.get(ext) or mimetypes.guess_type(str(path))[0] or "application/octet-stream"


def load():
    global _items
    with _lock:
        try:
            _items = {i["id"]: i for i in json.loads(LIBRARY_FILE.read_text("utf-8"))}
        except Exception:
            _items = {}


def _save():
    tmp = LIBRARY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(list(_items.values()), indent=1, ensure_ascii=False), "utf-8")
    tmp.replace(LIBRARY_FILE)


def _file_entry(path: Path) -> dict:
    return {"name": path.name, "path": str(path), "kind": kind_of(path),
            "size": path.stat().st_size if path.exists() else 0, "mime": mime_of(path)}


def add(main: Path, extras: list, meta: dict) -> dict:
    with _lock:
        item = {
            "id": secrets.token_urlsafe(9),
            "title": meta.get("title") or main.stem,
            "kind": kind_of(main),
            "file": _file_entry(main),
            "extras": [_file_entry(p) for p in extras if p != main],
            "url": meta.get("url", ""),
            "uploader": meta.get("uploader", ""),
            "duration": meta.get("duration"),
            "playlist": meta.get("playlist", ""),
            "remote_thumb": meta.get("thumbnail", ""),
            "has_thumb": False,
            "created": time.time(),
            "gdrive": None,
        }
        # replace an older entry pointing to the same file
        for k, v in list(_items.items()):
            if v["file"]["path"] == item["file"]["path"]:
                _items.pop(k)
        _items[item["id"]] = item
        _save()
    threading.Thread(target=_cache_thumb, args=(item, extras), daemon=True).start()
    events.publish("library", {"action": "add", "item": public(item)})
    return item


def _cache_thumb(item, extras):
    dest = THUMBS / f"{item['id']}.jpg"
    try:
        img = next((Path(p) for p in extras if kind_of(p) == "image"), None)
        if img and img.exists():
            dest.write_bytes(img.read_bytes())
        elif item.get("remote_thumb"):
            with net.open_url(item["remote_thumb"], timeout=20) as r:
                dest.write_bytes(r.read())
        else:
            return
        with _lock:
            if item["id"] in _items:
                _items[item["id"]]["has_thumb"] = True
                _save()
        events.publish("library", {"action": "update", "item": public(_items[item["id"]])})
    except Exception:
        pass


def thumb_path(item_id: str):
    p = THUMBS / f"{item_id}.jpg"
    return p if p.exists() else None


def public(item: dict) -> dict:
    d = dict(item)
    d["file"] = {k: v for k, v in item["file"].items() if k != "path"}
    d["extras"] = [{k: v for k, v in e.items() if k != "path"} | {"index": i}
                   for i, e in enumerate(item["extras"])]
    d["thumb"] = f"/api/library/{item['id']}/thumb" if item.get("has_thumb") else (item.get("remote_thumb") or "")
    return d


def list_items() -> list:
    with _lock:
        changed = False
        for k, v in list(_items.items()):
            if not Path(v["file"]["path"]).exists():
                _items.pop(k)
                changed = True
        if changed:
            _save()
        return sorted((public(i) for i in _items.values()), key=lambda x: -x["created"])


def get(item_id: str):
    with _lock:
        return _items.get(item_id)


def file_path(item_id: str, extra: int = -1):
    item = get(item_id)
    if not item:
        return None
    if extra >= 0:
        if extra >= len(item["extras"]):
            return None
        return Path(item["extras"][extra]["path"])
    return Path(item["file"]["path"])


def set_field(item_id: str, key: str, value):
    with _lock:
        if item_id in _items:
            _items[item_id][key] = value
            _save()
            events.publish("library", {"action": "update", "item": public(_items[item_id])})


def delete(item_id: str, delete_files=True) -> bool:
    with _lock:
        item = _items.pop(item_id, None)
        if not item:
            return False
        _save()
    if delete_files:
        for e in [item["file"]] + item["extras"]:
            try:
                Path(e["path"]).unlink(missing_ok=True)
            except Exception:
                pass
        (THUMBS / f"{item_id}.jpg").unlink(missing_ok=True)
    events.publish("library", {"action": "delete", "id": item_id})
    return True
