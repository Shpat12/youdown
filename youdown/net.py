"""Small HTTP helpers built on urllib (no extra dependencies)."""
import json
import ssl
import urllib.request

from . import APP_NAME, __version__

UA = f"{APP_NAME}/{__version__}"


def _context():
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(certifi.where())
    except Exception:
        pass
    return ctx


_CTX = None


def ctx():
    global _CTX
    if _CTX is None:
        _CTX = _context()
    return _CTX


def open_url(url, data=None, headers=None, method=None, timeout=30):
    h = {"User-Agent": UA}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    return urllib.request.urlopen(req, timeout=timeout, context=ctx())


def get_json(url, timeout=20, headers=None):
    with open_url(url, timeout=timeout, headers=headers) as r:
        return json.loads(r.read().decode("utf-8"))


def download(url, dest, progress=None, timeout=60):
    """Download url to dest, calling progress(done, total)."""
    tmp = dest.with_name(dest.name + ".part")
    with open_url(url, timeout=timeout) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(1024 * 256)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    tmp.replace(dest)
    return dest
