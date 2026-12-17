"""Devices that opened the web app, so files can be pushed ("sent") to them."""
import secrets
import threading
import time

from . import events

_lock = threading.Lock()
_devices: dict = {}


def _guess_name(ua: str) -> str:
    ua = ua or ""
    for key, name in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows PC"),
                      ("Macintosh", "Mac"), ("CrOS", "Chromebook"), ("Linux", "Linux PC")):
        if key in ua:
            return name
    return "Device"


def register(device_id, name, ua, ip) -> dict:
    with _lock:
        if not device_id or device_id not in _devices:
            device_id = device_id or secrets.token_urlsafe(8)
        dev = _devices.get(device_id, {"id": device_id, "first_seen": time.time()})
        dev.update(name=(name or "").strip()[:40] or _guess_name(ua), ua=ua[:200], ip=ip,
                   kind=_guess_name(ua), last_seen=time.time())
        _devices[device_id] = dev
    events.publish("devices", list_devices())
    return dev


def list_devices() -> list:
    online = events.connected_device_ids()
    with _lock:
        for k in [k for k, d in _devices.items() if k not in online and time.time() - d["last_seen"] > 7 * 86400]:
            _devices.pop(k)
        out = []
        for d in _devices.values():
            out.append(dict(d, online=d["id"] in online))
    out.sort(key=lambda d: (not d["online"], -d["last_seen"]))
    return out


def send(device_id: str, item: dict, sender: str) -> bool:
    if device_id not in events.connected_device_ids():
        return False
    events.publish("incoming", {"item": item, "from": sender}, device_id=device_id)
    return True


def touch(device_id):
    with _lock:
        if device_id in _devices:
            _devices[device_id]["last_seen"] = time.time()
