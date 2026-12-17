"""Upload downloaded files to Google Drive.

Uses Google's OAuth "device flow": the user opens google.com/device on any
device (phone or PC), types a short code and approves. Works even when the
app is used from a phone. Needs a free OAuth client of type
"TVs and Limited Input devices" (see README) - its ID/secret go in Settings.
Only the 'drive.file' scope is requested: the app can only see files it created.
"""
import base64
import hashlib
import json
import logging
import secrets
import threading
import time
import urllib.parse
from pathlib import Path

from . import events, library, net, settings

log = logging.getLogger("youdown.gdrive")
SCOPE = "https://www.googleapis.com/auth/drive.file"
DEVICE_URL = "https://oauth2.googleapis.com/device/code"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
CHUNK = 8 * 1024 * 1024

flow = {"status": "idle", "user_code": "", "verification_url": "", "error": ""}
uploads: dict = {}


def _post_form(url, data: dict) -> dict:
    body = urllib.parse.urlencode(data).encode()
    try:
        with net.open_url(url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"},
                          method="POST") as r:
            return json.loads(r.read())
    except Exception as e:
        if hasattr(e, "read"):
            try:
                return json.loads(e.read())
            except Exception:
                pass
        raise


def _creds():
    cid, secret = settings.get("gdrive_client_id"), settings.get("gdrive_client_secret")
    if not cid or not secret:
        raise RuntimeError("Add your Google OAuth Client ID and Secret in Settings first.")
    return cid, secret


def status() -> dict:
    tok = settings.get("gdrive_token") or {}
    return {"configured": bool(settings.get("gdrive_client_id") and settings.get("gdrive_client_secret")),
            "connected": bool(tok.get("refresh_token")), "email": tok.get("email", ""), "flow": dict(flow)}


AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_pending: dict = {}   # state -> {verifier, redirect}


def import_client_json(text: str) -> dict:
    """Accept the client_secret_*.json file downloaded from Google Cloud Console."""
    data = json.loads(text)
    block = data.get("installed") or data.get("web") or data
    cid, secret = block.get("client_id"), block.get("client_secret")
    if not cid or not secret:
        raise RuntimeError("That file has no client_id / client_secret")
    settings.update({"gdrive_client_id": cid, "gdrive_client_secret": secret})
    events.publish("gdrive", status())
    return status()


def start_browser_login(port: int) -> dict:
    """Desktop-app clients: sign in in a browser tab on this PC (loopback redirect + PKCE)."""
    cid, _ = _creds()
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    redirect = f"http://localhost:{port}/api/gdrive/callback"
    _pending.clear()
    _pending[state] = {"verifier": verifier, "redirect": redirect}
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})
    flow.update(status="browser", user_code="", verification_url="", error="")
    events.publish("gdrive", status())
    return {"auth_url": url, **status()}


def finish_browser_login(state: str, code: str, error: str = "") -> str:
    """Handle Google's redirect. Returns '' on success or an error message."""
    p = _pending.pop(state, None)
    if error:
        msg = "Google sign-in was cancelled" if error == "access_denied" else f"Google returned: {error}"
    elif not p:
        msg = "This sign-in link expired. Press Connect again."
    else:
        cid, secret = _creds()
        tok = _post_form(TOKEN_URL, {"client_id": cid, "client_secret": secret, "code": code,
                                     "code_verifier": p["verifier"], "redirect_uri": p["redirect"],
                                     "grant_type": "authorization_code"})
        if "access_token" in tok:
            _save_token(tok)
            flow.update(status="idle", error="")
            events.publish("gdrive", status())
            return ""
        msg = tok.get("error_description") or tok.get("error") or "Token exchange failed"
    flow.update(status="error", error=msg)
    events.publish("gdrive", status())
    return msg


def _save_token(tok: dict):
    tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600)) - 60
    try:
        about = _api_json("GET", f"{API}/about?fields=user", token=tok["access_token"])
        tok["email"] = about.get("user", {}).get("emailAddress", "")
    except Exception:
        pass
    settings.update({"gdrive_token": tok})


def start_connect() -> dict:
    """TV / limited-input clients: code shown here, approved on any device."""
    cid, secret = _creds()
    res = _post_form(DEVICE_URL, {"client_id": cid, "scope": SCOPE})
    if "device_code" not in res:
        if res.get("error") in ("invalid_client", "unauthorized_client"):
            raise RuntimeError("Your Google key is a 'Desktop app' key: connect once from the PC running YouDown.")
        raise RuntimeError(res.get("error_description") or res.get("error") or "Google refused the request")
    flow.update(status="pending", user_code=res["user_code"],
                verification_url=res.get("verification_url") or res.get("verification_uri"), error="")
    threading.Thread(target=_poll, args=(cid, secret, res), daemon=True).start()
    events.publish("gdrive", status())
    return status()


def _poll(cid, secret, res):
    interval = int(res.get("interval", 5))
    deadline = time.time() + int(res.get("expires_in", 1800))
    while time.time() < deadline and flow["status"] == "pending":
        time.sleep(interval)
        tok = _post_form(TOKEN_URL, {"client_id": cid, "client_secret": secret, "device_code": res["device_code"],
                                     "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
        err = tok.get("error")
        if err == "authorization_pending":
            continue
        if err == "slow_down":
            interval += 5
            continue
        if err:
            flow.update(status="error", error=tok.get("error_description") or err)
            break
        _save_token(tok)
        flow.update(status="idle", user_code="", verification_url="")
        break
    else:
        if flow["status"] == "pending":
            flow.update(status="error", error="The code expired. Try again.")
    events.publish("gdrive", status())


def disconnect():
    settings.update({"gdrive_token": {}})
    flow.update(status="idle", user_code="", error="")
    events.publish("gdrive", status())
    return status()


def _access_token() -> str:
    tok = dict(settings.get("gdrive_token") or {})
    if not tok.get("refresh_token"):
        raise RuntimeError("Google Drive is not connected")
    if tok.get("expires_at", 0) > time.time() and tok.get("access_token"):
        return tok["access_token"]
    cid, secret = _creds()
    new = _post_form(TOKEN_URL, {"client_id": cid, "client_secret": secret,
                                 "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"})
    if "access_token" not in new:
        raise RuntimeError(new.get("error_description") or "Google Drive login expired - reconnect in Settings")
    tok["access_token"] = new["access_token"]
    tok["expires_at"] = time.time() + int(new.get("expires_in", 3600)) - 60
    settings.update({"gdrive_token": tok})
    return tok["access_token"]


def _api_json(method, url, body=None, token=None, headers=None):
    h = {"Authorization": f"Bearer {token or _access_token()}"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json; charset=UTF-8"
    h.update(headers or {})
    with net.open_url(url, data=data, headers=h, method=method, timeout=60) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


_folders: dict = {}
_folder_lock = threading.Lock()


def _q(v: str) -> str:
    return v.replace("\\", "\\\\").replace("'", "\\'")


def ensure_folder(name: str, parent: str = None, public: bool = False) -> dict:
    """Find or create a folder by name (inside parent). Returns {'id', 'link'}."""
    key = (name, parent, public)
    with _folder_lock:
        if key in _folders:
            return _folders[key]
        q = f"name = '{_q(name)}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
        if parent:
            q += f" and '{parent}' in parents"
        res = _api_json("GET", f"{API}/files?q={urllib.parse.quote(q)}&fields=files(id)")
        if res.get("files"):
            fid = res["files"][0]["id"]
        else:
            body = {"name": name, "mimeType": "application/vnd.google-apps.folder"}
            if parent:
                body["parents"] = [parent]
            fid = _api_json("POST", f"{API}/files?fields=id", body)["id"]
        if public:
            try:
                _api_json("POST", f"{API}/files/{fid}/permissions", {"role": "reader", "type": "anyone"})
            except Exception as e:
                log.warning("Could not make folder public: %s", e)
        out = {"id": fid, "link": f"https://drive.google.com/drive/folders/{fid}"}
        _folders[key] = out
        return out


def _folder_id() -> str:
    return ensure_folder(settings.get("gdrive_folder") or "YouDown")["id"]


def is_connected() -> bool:
    return bool((settings.get("gdrive_token") or {}).get("refresh_token"))


def upload_path(path: Path, parent: str, progress=None, share: bool = False) -> dict:
    """Upload one file (resumable, chunked). Returns {'id', 'link'}."""
    size = path.stat().st_size
    meta = {"name": path.name, "parents": [parent]}
    token = _access_token()
    req_h = {"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8",
             "X-Upload-Content-Type": library.mime_of(path), "X-Upload-Content-Length": str(size)}
    with net.open_url(f"{UPLOAD}?uploadType=resumable&fields=id", data=json.dumps(meta).encode(),
                      headers=req_h, method="POST") as r:
        session = r.headers["Location"]
    sent, result = 0, None
    with open(path, "rb") as f:
        while True:
            chunk = f.read(CHUNK)
            end = sent + len(chunk) - 1
            h = {"Content-Length": str(len(chunk)),
                 "Content-Range": f"bytes {sent}-{end}/{size}" if size else "bytes */0"}
            try:
                with net.open_url(session, data=chunk, headers=h, method="PUT", timeout=300) as r:
                    result = json.loads(r.read() or b"{}")
                    sent = size
            except Exception as e:
                if getattr(e, "code", None) != 308:  # 308 = chunk stored, send the next one
                    raise
                sent = end + 1
            if progress:
                progress(sent, size)
            if result is not None or size == 0:
                break
    fid = result["id"]
    if share:
        try:
            _api_json("POST", f"{API}/files/{fid}/permissions", {"role": "reader", "type": "anyone"})
        except Exception as e:
            log.warning("Could not create share link: %s", e)
    return {"id": fid, "link": f"https://drive.google.com/file/d/{fid}/view"}


def upload(item_id: str, extra: int = -1) -> str:
    item = library.get(item_id)
    path = library.file_path(item_id, extra)
    if not item or not path or not path.exists():
        raise RuntimeError("File not found")
    _access_token()  # fail fast if not connected
    key = f"{item_id}:{extra}"
    uploads[key] = {"item_id": item_id, "name": path.name, "progress": 0, "status": "uploading", "error": ""}
    events.publish("gdrive_upload", uploads[key])
    threading.Thread(target=_upload, args=(key, item_id, path, extra), daemon=True).start()
    return key


def _upload(key, item_id, path: Path, extra):
    u = uploads[key]
    last = [0.0]

    def prog(done, total):
        if time.time() - last[0] > 0.5:
            last[0] = time.time()
            u["progress"] = round(done * 100 / total, 1) if total else 100
            events.publish("gdrive_upload", u)

    try:
        res = upload_path(path, _folder_id(), prog, share=bool(settings.get("gdrive_share_link")))
        u.update(status="done", progress=100, link=res["link"])
        if extra < 0:
            library.set_field(item_id, "gdrive", res["link"])
    except Exception as e:
        log.error("Drive upload failed: %s", e)
        u.update(status="error", error=str(e))
    events.publish("gdrive_upload", u)
