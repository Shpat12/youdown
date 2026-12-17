"""Tiny thread-safe pub/sub used to stream live updates over Server-Sent Events."""
import asyncio
import itertools
import threading

_subs: dict = {}
_lock = threading.Lock()
_ids = itertools.count(1)


class Subscriber:
    def __init__(self, loop, device_id=None):
        self.id = next(_ids)
        self.loop = loop
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self.device_id = device_id

    def push(self, item):
        def _put():
            try:
                self.queue.put_nowait(item)
            except asyncio.QueueFull:
                pass
        try:
            self.loop.call_soon_threadsafe(_put)
        except RuntimeError:
            pass


def subscribe(device_id=None) -> Subscriber:
    sub = Subscriber(asyncio.get_running_loop(), device_id)
    with _lock:
        _subs[sub.id] = sub
    return sub


def unsubscribe(sub: Subscriber):
    with _lock:
        _subs.pop(sub.id, None)


def publish(event: str, data, device_id=None):
    """Send an event to every subscriber, or only to one device."""
    with _lock:
        subs = list(_subs.values())
    for s in subs:
        if device_id is None or s.device_id == device_id:
            s.push((event, data))


def connected_device_ids() -> set:
    with _lock:
        return {s.device_id for s in _subs.values() if s.device_id}
