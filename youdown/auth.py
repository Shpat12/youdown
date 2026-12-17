"""PIN based login for devices other than the PC running the app."""
import hashlib
import hmac
import time

from . import settings

COOKIE = "yd_session"
_failures: dict = {}


def token() -> str:
    secret = settings.get("secret").encode()
    return hmac.new(secret, b"youdown-session", hashlib.sha256).hexdigest()


def check_token(value) -> bool:
    return bool(value) and hmac.compare_digest(str(value), token())


TUNNEL_PORT = {"value": 0}   # internal port only the internet tunnel connects to


def is_remote_request(request) -> bool:
    """True for requests coming through the internet tunnel."""
    server = request.scope.get("server") or (None, None)
    if TUNNEL_PORT["value"] and server[1] == TUNNEL_PORT["value"]:
        return True
    h = request.headers
    return any(k in h for k in ("cf-connecting-ip", "cf-ray", "x-forwarded-for"))


def is_local(request) -> bool:
    host = request.client.host if request.client else ""
    return host in ("127.0.0.1", "::1", "localhost") and not is_remote_request(request)


def is_authorized(request) -> bool:
    if is_local(request):
        return True
    if not is_remote_request(request) and not settings.get("require_pin_lan"):
        return True
    supplied = request.cookies.get(COOKIE) or request.headers.get("x-youdown-token") \
        or request.query_params.get("t")
    return check_token(supplied)


def client_id(request) -> str:
    return request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "?")


def try_login(request, pin: str):
    """Return (ok, error). Rate limited per client to stop PIN guessing."""
    cid = client_id(request)
    count, since = _failures.get(cid, (0, time.time()))
    if time.time() - since > 600:
        count, since = 0, time.time()
    if count >= 8:
        return False, "Too many attempts. Try again in a few minutes."
    if hmac.compare_digest(str(pin).strip(), str(settings.get("pin"))):
        _failures.pop(cid, None)
        return True, ""
    _failures[cid] = (count + 1, since)
    return False, "Wrong PIN"
