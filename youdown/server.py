"""HTTP API + web UI. Reachable from this PC, the local network and (optionally) the internet."""
import asyncio
import io
import json
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path
from urllib.parse import quote

from .microapi import App, FileResponse, HTTPException, JSONResponse, Request, Response, StaticFiles, StreamingResponse

from . import (APP_NAME, __version__, appupdate, auth, devices, events, gdrive, jobs, libs, library, netinfo,
               settings, tools, tunnel)
from .paths import IS_ANDROID, IS_MAC, IS_WINDOWS, WEB_DIR

log = logging.getLogger("youdown.server")
app = App()
PORT = {"value": 8765}

OPEN_PATHS = {"/api/ping", "/api/auth/login", "/api/auth/state"}


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and path not in OPEN_PATHS and not auth.is_authorized(request):
        return JSONResponse({"error": "login required"}, status_code=401)
    resp = await call_next(request)
    if path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


async def body(request: Request) -> dict:
    try:
        return await request.json()
    except Exception:
        return {}


def local_only(request: Request):
    if IS_ANDROID and request.url.path in ("/api/open-folder", "/api/tunnel/start") or "/reveal" in request.url.path:
        if IS_ANDROID:
            raise HTTPException(400, "Not available in the phone app")
    if not auth.is_local(request):
        raise HTTPException(403, "Only allowed on the PC running YouDown")


async def threaded(fn, *a, **kw):
    return await asyncio.to_thread(fn, *a, **kw)


# ---------------------------------------------------------------- auth / status

@app.get("/api/ping")
async def ping():
    return {"app": APP_NAME, "version": __version__}


@app.get("/api/auth/state")
async def auth_state(request: Request):
    return {"authorized": auth.is_authorized(request), "local": auth.is_local(request)}


@app.post("/api/auth/login")
async def login(request: Request):
    data = await body(request)
    ok, err = auth.try_login(request, data.get("pin", ""))
    if not ok:
        return JSONResponse({"error": err}, status_code=403)
    resp = JSONResponse({"ok": True, "token": auth.token()})
    resp.set_cookie(auth.COOKIE, auth.token(), max_age=3600 * 24 * 365, httponly=True, samesite="lax",
                    secure=auth.is_remote_request(request))
    return resp


@app.post("/api/auth/logout")
async def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE)
    return resp


def server_info(request: Request = None) -> dict:
    port = PORT["value"]
    lan = [f"http://{ip}:{port}" for ip in netinfo.lan_ips()]
    return {
        "app": APP_NAME,
        "version": __version__,
        "hostname": netinfo.hostname(),
        "port": port,
        "lan_urls": lan,
        "local_url": f"http://127.0.0.1:{port}",
        "tunnel": dict(tunnel.state),
        "libs": libs.public_state(),
        "tools": tools.public_status(),
        "app_update": dict(appupdate.state),
        "gdrive": gdrive.status(),
        "download_dir": str(settings.download_dir()),
        "is_local": auth.is_local(request) if request else False,
        "pin": settings.get("pin") if (request and auth.is_local(request)) else None,
        "platform": "android" if IS_ANDROID else sys.platform,
    }


@app.get("/api/status")
async def status(request: Request):
    return server_info(request)


# ---------------------------------------------------------------- settings

@app.get("/api/settings")
async def get_settings(request: Request):
    data = settings.all_public()
    if not auth.is_local(request):
        data.pop("pin", None)
    return data


@app.post("/api/settings")
async def set_settings(request: Request):
    data = await body(request)
    if not auth.is_local(request):
        # remote devices may change download preferences but not security / paths
        for k in ("pin", "require_pin_lan", "download_dir", "port", "gdrive_client_id",
                  "gdrive_client_secret", "cookies_browser"):
            data.pop(k, None)
    try:
        result = await threaded(settings.update, data)
    except Exception as e:
        raise HTTPException(400, str(e))
    events.publish("settings", result)
    jobs.manager._pump()
    if not auth.is_local(request):
        result.pop("pin", None)
    return result


# ---------------------------------------------------------------- downloads

@app.post("/api/info")
async def info(request: Request):
    data = await body(request)
    url = (data.get("url") or "").strip()
    if not url:
        raise HTTPException(400, "Paste a link first")
    if not url.startswith(("http://", "https://")) and "." in url:
        url = "https://" + url
    elif not url.startswith(("http://", "https://")):
        url = f"ytsearch1:{url}"  # treat plain text as a search
    try:
        return await threaded(jobs.analyze, url, bool(data.get("playlist", True)))
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.post("/api/search")
async def search(request: Request):
    data = await body(request)
    q = (data.get("q") or "").strip()
    if not q:
        raise HTTPException(400, "Type something to search")
    try:
        res = await threaded(jobs.analyze, f"ytsearch20:{q}", True)
    except ValueError as e:
        raise HTTPException(422, str(e))
    res["title"] = f"Results for “{q}”"
    res["search"] = True
    return res


@app.post("/api/download")
async def download(request: Request):
    """Body: {items: [{url, title, thumbnail, playlist_index}], options: {...}, playlist_title}"""
    data = await body(request)
    items = data.get("items") or ([{"url": data["url"]}] if data.get("url") else [])
    if not items:
        raise HTTPException(400, "Nothing to download")
    base = dict(data.get("options") or {})
    dests = jobs._destinations(base)
    if "drive" in dests and not gdrive.is_connected():
        raise HTTPException(400, "Connect Google Drive first (Settings → Google Drive), or untick Google Drive.")
    base["destinations"] = dests
    base["device_id"] = data.get("device_id") or ""
    titles = {it.get("playlist_title") or data.get("playlist_title") or "" for it in items}
    common = titles.pop() if len(titles) == 1 else ""
    dev = next((d["name"] for d in devices.list_devices() if d["id"] == base["device_id"]), "")
    batch = jobs.manager.new_batch(jobs.batch_name(common, dev, len(items)), base["device_id"], dests)
    base["batch_id"] = batch["id"]
    created = []
    for it in items:
        opts = dict(base)
        opts.update({k: it[k] for k in ("title", "thumbnail", "playlist_index", "playlist_title") if it.get(k)})
        if data.get("playlist_title") and not it.get("playlist_title"):
            opts["playlist_title"] = data["playlist_title"]
        created.append(jobs.manager.add(it["url"], opts).public())
    jobs.manager.batch_update(batch["id"])
    return {"jobs": created, "batch": jobs.manager.batch_public(batch)}


@app.get("/api/batches")
async def list_batches():
    return jobs.manager.list_batches()


class _ZipStream:
    """File-like object that hands zipfile's output to a streaming response."""
    def __init__(self):
        self.buf = bytearray()
        self.pos = 0

    def write(self, b):
        self.buf += b
        self.pos += len(b)
        return len(b)

    def tell(self):
        return self.pos

    def flush(self):
        pass

    def take(self):
        out = bytes(self.buf)
        self.buf.clear()
        return out


@app.get("/api/batches/{batch_id}/zip")
async def batch_zip(batch_id: str):
    """Everything of a batch as one ZIP (stored, not compressed — media is already compressed)."""
    import zipfile
    b = jobs.manager.batches.get(batch_id)
    files = jobs.manager.batch_files(batch_id)
    if not b or not files:
        raise HTTPException(404, "Nothing to download in this batch")
    root = b["name"]

    def gen():
        z = _ZipStream()
        with zipfile.ZipFile(z, "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
            for job, o in files:
                src = Path(o["path"])
                if not src.exists():
                    continue
                sub = job.options.get("playlist_title") or ""
                arc = f"{root}/{jobs.safe_name(sub)}/{o['name']}" if sub and jobs.safe_name(sub) != root else f"{root}/{o['name']}"
                with open(src, "rb") as fh, zf.open(zipfile.ZipInfo.from_file(src, arc), "w", force_zip64=True) as dst:
                    while True:
                        chunk = fh.read(1024 * 1024)
                        if not chunk:
                            break
                        dst.write(chunk)
                        if len(z.buf) >= 1024 * 1024:
                            yield z.take()
                yield z.take()
        yield z.take()

    return StreamingResponse(gen(), media_type="application/zip", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(root)}.zip"})


@app.post("/api/bulk")
async def bulk(request: Request):
    data = await body(request)
    lines = jobs.split_bulk(data.get("text") or "\n".join(data.get("lines") or []))
    if not lines:
        raise HTTPException(400, "Paste some links or song names first")
    return await threaded(jobs.analyze_bulk, lines)


@app.get("/api/jobs/{job_id}/file/{index}")
async def job_file(job_id: str, index: int, request: Request, download: int = 1, name: str = ""):
    """Files of a 'save to this device' download (name= renames the saved file)."""
    job = jobs.manager.jobs.get(job_id)
    if not job or index >= len(job.outputs):
        raise HTTPException(404, "This file is no longer available")
    return _file_response(Path(job.outputs[index]["path"]), bool(download), request, name)


@app.post("/api/jobs/{job_id}/keep")
async def keep_job(job_id: str):
    job = jobs.manager.jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Download not found")
    try:
        item = await threaded(jobs.keep_in_library, job)
    except Exception as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "library_id": item["id"]}


@app.get("/api/jobs")
async def list_jobs():
    return jobs.manager.list()


@app.post("/api/jobs/{job_id}/cancel")
async def cancel_job(job_id: str):
    jobs.manager.cancel(job_id)
    return {"ok": True}


@app.post("/api/jobs/{job_id}/retry")
async def retry_job(job_id: str):
    job = jobs.manager.retry(job_id)
    return {"ok": bool(job)}


@app.delete("/api/jobs/{job_id}")
async def remove_job(job_id: str):
    jobs.manager.remove(job_id)
    return {"ok": True}


@app.post("/api/jobs/clear")
async def clear_jobs():
    jobs.manager.clear_finished()
    return {"ok": True}


@app.post("/api/jobs/cancel-all")
async def cancel_all():
    for j in jobs.manager.list():
        if j["status"] in ("queued", "running", "processing"):
            jobs.manager.cancel(j["id"])
    return {"ok": True}


# ---------------------------------------------------------------- library / files

@app.get("/api/library")
async def get_library():
    return await threaded(library.list_items)


def _file_response(path: Path, download: bool, request: Request, name: str = ""):
    if not path or not path.exists():
        raise HTTPException(404, "File not found")
    fname = jobs.safe_name(name, 240) if name else path.name
    headers = {}
    if download:
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(fname)}"
    else:
        headers["Content-Disposition"] = f"inline; filename*=UTF-8''{quote(fname)}"
    return FileResponse(path, media_type=library.mime_of(path), headers=headers)


@app.get("/api/library/{item_id}/file")
async def get_file(item_id: str, request: Request, download: int = 0, extra: int = -1):
    return _file_response(library.file_path(item_id, extra), bool(download), request)


@app.get("/api/library/{item_id}/subtitle.vtt")
async def get_subtitle_vtt(item_id: str, extra: int):
    """Subtitles converted to WebVTT so the browser player can show them."""
    path = library.file_path(item_id, extra)
    if not path or not path.exists():
        raise HTTPException(404)
    text = path.read_text("utf-8", errors="replace")
    if path.suffix.lower() == ".srt":
        import re
        text = "WEBVTT\n\n" + re.sub(r"(\d\d:\d\d:\d\d),(\d\d\d)", r"\1.\2", text.replace("\r", ""))
    return Response(text, media_type="text/vtt")


@app.get("/api/library/{item_id}/thumb")
async def get_thumb(item_id: str):
    p = library.thumb_path(item_id)
    if not p:
        raise HTTPException(404)
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


@app.delete("/api/library/{item_id}")
async def delete_item(item_id: str, keep_files: int = 0):
    ok = await threaded(library.delete, item_id, not keep_files)
    return {"ok": ok}


@app.post("/api/library/{item_id}/reveal")
async def reveal(item_id: str, request: Request):
    local_only(request)
    path = library.file_path(item_id)
    if not path:
        raise HTTPException(404)
    _reveal(path)
    return {"ok": True}


def _reveal(path: Path):
    try:
        if IS_WINDOWS:
            if path.is_dir():
                os.startfile(path)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["explorer", "/select,", str(path)])
        elif IS_MAC:
            subprocess.Popen(["open", "-R" if path.is_file() else "", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path if path.is_dir() else path.parent)])
    except Exception as e:
        log.warning("Could not open folder: %s", e)


@app.post("/api/open-folder")
async def open_folder(request: Request):
    local_only(request)
    _reveal(settings.download_dir())
    return {"ok": True}


@app.get("/api/qr")
async def qr(data: str):
    import qrcode
    import qrcode.image.svg
    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathFillImage, box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return Response(buf.getvalue(), media_type="image/svg+xml")


# ---------------------------------------------------------------- devices

@app.post("/api/devices/register")
async def register_device(request: Request):
    data = await body(request)
    dev = devices.register(data.get("id"), data.get("name"), request.headers.get("user-agent", ""),
                           auth.client_id(request))
    return dev


@app.get("/api/devices")
async def list_devices():
    return devices.list_devices()


@app.post("/api/devices/{device_id}/send")
async def send_to_device(device_id: str, request: Request):
    data = await body(request)
    item = library.get(data.get("item_id", ""))
    if not item:
        raise HTTPException(404, "File not found")
    ok = devices.send(device_id, library.public(item), data.get("from") or "YouDown")
    if not ok:
        raise HTTPException(409, "That device is offline. Open YouDown on it first.")
    return {"ok": True}


# ---------------------------------------------------------------- live events (SSE)

@app.get("/api/events")
async def sse(request: Request, device: str = ""):
    sub = events.subscribe(device or None)
    if device:
        devices.touch(device)
        events.publish("devices", devices.list_devices())

    async def stream():
        try:
            hello = {"jobs": jobs.manager.list(), "status": server_info(request), "devices": devices.list_devices(),
                     "batches": jobs.manager.list_batches()}
            yield f"event: hello\ndata: {json.dumps(hello)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev, data = await asyncio.wait_for(sub.queue.get(), timeout=15)
                    yield f"event: {ev}\ndata: {json.dumps(data, default=str)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            events.unsubscribe(sub)
            if device:
                devices.touch(device)
                events.publish("devices", devices.list_devices())

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------- updates / tools / tunnel

@app.post("/api/update/check")
async def update_check():
    threading.Thread(target=libs.check_and_update, daemon=True).start()
    threading.Thread(target=appupdate.check, daemon=True).start()
    return libs.public_state()


@app.post("/api/update/app")
async def update_app(request: Request):
    local_only(request)
    return appupdate.install()


@app.post("/api/tools/{name}/install")
async def install_tool(name: str):
    if name not in tools.BINARIES:
        raise HTTPException(404)
    threading.Thread(target=lambda: tools.install(name, force=True), daemon=True).start()
    return {"ok": True}


@app.post("/api/tunnel/start")
async def tunnel_start(request: Request):
    local_only(request)
    return tunnel.start(auth.TUNNEL_PORT["value"] or PORT["value"])


@app.post("/api/tunnel/stop")
async def tunnel_stop(request: Request):
    local_only(request)
    return tunnel.stop()


# ---------------------------------------------------------------- google drive

@app.get("/api/gdrive/status")
async def gdrive_status():
    return gdrive.status()


@app.post("/api/gdrive/connect")
async def gdrive_connect(request: Request):
    """On the PC: browser sign-in (works with 'Desktop app' keys). Elsewhere: device code."""
    try:
        if auth.is_local(request):
            return await threaded(gdrive.start_browser_login, PORT["value"])
        return await threaded(gdrive.start_connect)
    except Exception as e:
        raise HTTPException(400, str(e))


@app.get("/api/gdrive/callback")
async def gdrive_callback(state: str = "", code: str = "", error: str = ""):
    err = await threaded(gdrive.finish_browser_login, state, code, error)
    ok = not err
    color = "#22c55e" if ok else "#ef4444"
    title = "Google Drive connected" if ok else "Could not connect Google Drive"
    text = "You can close this tab and go back to YouDown." if ok else err
    import html
    page = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>YouDown</title><style>body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#0b0a14;color:#f4f3fb;
font-family:Segoe UI,system-ui,sans-serif}}.c{{text-align:center;padding:40px;border-radius:22px;background:#16142a;max-width:420px}}
.d{{width:64px;height:64px;border-radius:50%;margin:0 auto 18px;background:{color};display:grid;place-items:center;font-size:32px}}
a{{color:#c4b5fd}}</style></head><body><div class="c"><div class="d">{'&#10003;' if ok else '!'}</div><h2>{title}</h2>
<p>{html.escape(text)}</p><p><a href="/#/settings">Back to YouDown</a></p></div>
<script>setTimeout(function(){{if(window.opener){{window.close()}}}},{1500 if ok else 60000})</script></body></html>"""
    return Response(page, media_type="text/html")


@app.post("/api/gdrive/import")
async def gdrive_import(request: Request):
    local_only(request)
    data = await body(request)
    try:
        return await threaded(gdrive.import_client_json, data.get("json", ""))
    except Exception as e:
        raise HTTPException(400, f"Not a valid Google client file: {e}")


@app.post("/api/gdrive/disconnect")
async def gdrive_disconnect():
    return gdrive.disconnect()


@app.post("/api/gdrive/upload")
async def gdrive_upload(request: Request):
    data = await body(request)
    try:
        key = await threaded(gdrive.upload, data.get("item_id", ""), int(data.get("extra", -1)))
    except Exception as e:
        raise HTTPException(400, str(e))
    return {"key": key}


# ---------------------------------------------------------------- web UI

@app.get("/")
async def index():
    return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/sw.js")
async def service_worker():
    return FileResponse(WEB_DIR / "sw.js", media_type="application/javascript",
                        headers={"Cache-Control": "no-cache"})


app.mount("/", StaticFiles(directory=str(WEB_DIR)), name="web")
