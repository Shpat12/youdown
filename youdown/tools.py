"""Downloads the external programs the app needs, automatically.

* ffmpeg / ffprobe - merging video+audio, converting audio, embedding subs
* deno            - JavaScript runtime yt-dlp needs to solve YouTube challenges
* cloudflared     - free tunnel that makes the server reachable from the internet

The user never has to install anything: everything lands in the app data folder.
"""
import json
import logging
import os
import platform
import shutil
import stat
import tarfile
import threading
import time
import zipfile
from pathlib import Path

from . import events, net
from .paths import IS_ANDROID, IS_MAC, IS_WINDOWS, TOOLS_DIR

log = logging.getLogger("youdown.tools")
EXE = ".exe" if IS_WINDOWS else ""
REFRESH_DAYS = 45
META_FILE = TOOLS_DIR / "tools.json"


def _arch() -> str:
    m = platform.machine().lower()
    if m in ("arm64", "aarch64", "armv8l"):
        return "arm64"
    return "x64"


def _sources(name: str):
    """Return (url, archive_type) for the current platform, or None."""
    arch = _arch()
    if name == "ffmpeg":
        base = "https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/"
        if IS_WINDOWS:
            return base + ("ffmpeg-master-latest-winarm64-gpl.zip" if arch == "arm64"
                           else "ffmpeg-master-latest-win64-gpl.zip"), "zip"
        if IS_MAC:
            return "https://evermeet.cx/ffmpeg/getrelease/zip", "zip"
        return base + ("ffmpeg-master-latest-linuxarm64-gpl.tar.xz" if arch == "arm64"
                       else "ffmpeg-master-latest-linux64-gpl.tar.xz"), "tar"
    if name == "deno":
        base = "https://github.com/denoland/deno/releases/latest/download/"
        if IS_WINDOWS:
            return base + "deno-x86_64-pc-windows-msvc.zip", "zip"
        if IS_MAC:
            return base + ("deno-aarch64-apple-darwin.zip" if arch == "arm64"
                           else "deno-x86_64-apple-darwin.zip"), "zip"
        return base + ("deno-aarch64-unknown-linux-gnu.zip" if arch == "arm64"
                       else "deno-x86_64-unknown-linux-gnu.zip"), "zip"
    if name == "cloudflared":
        base = "https://github.com/cloudflare/cloudflared/releases/latest/download/"
        if IS_WINDOWS:
            return base + "cloudflared-windows-amd64.exe", "raw"
        if IS_MAC:
            return base + ("cloudflared-darwin-arm64.tgz" if arch == "arm64"
                           else "cloudflared-darwin-amd64.tgz"), "tar"
        return base + ("cloudflared-linux-arm64" if arch == "arm64"
                       else "cloudflared-linux-amd64"), "raw"
    return None


# binaries each tool provides
BINARIES = {"ffmpeg": ["ffmpeg", "ffprobe"], "deno": ["deno"], "cloudflared": ["cloudflared"]}
LABELS = {"ffmpeg": "FFmpeg", "deno": "QuickJS (YouTube helper)" if IS_ANDROID else "Deno (YouTube helper)",
          "cloudflared": "Cloudflare Tunnel"}

_locks = {k: threading.Lock() for k in BINARIES}
status = {k: {"state": "unknown", "progress": 0, "error": "", "path": ""} for k in BINARIES}


def _meta() -> dict:
    try:
        return json.loads(META_FILE.read_text("utf-8"))
    except Exception:
        return {}


def _save_meta(m: dict):
    META_FILE.write_text(json.dumps(m, indent=2), "utf-8")


def _local(binary: str) -> Path:
    return TOOLS_DIR / (binary + EXE)


# Android: programs ship inside the APK as lib<name>.so (the only place apps may run binaries from)
ANDROID_LIBS = {"ffmpeg": "libffmpeg.so", "ffprobe": "libffprobe.so", "qjs": "libqjs.so"}


def prefetch_android():
    """Link the bundled programs under their normal names so yt-dlp finds ffmpeg + ffprobe together."""
    native = os.environ.get("YOUDOWN_NATIVE_DIR", "")
    for name, lib in ANDROID_LIBS.items():
        src = os.path.join(native, lib)
        dst = TOOLS_DIR / name
        if os.path.exists(src):
            try:
                if dst.is_symlink() or dst.exists():
                    dst.unlink()
                os.symlink(src, dst)
            except OSError as e:
                log.warning("Could not link %s: %s", name, e)
    _publish()


def find(name: str):
    """Path of the main binary of a tool, or None."""
    if IS_ANDROID:
        prog = {"ffmpeg": "ffmpeg", "deno": "qjs"}.get(name)
        p = TOOLS_DIR / prog if prog else None
        return p if p and os.path.exists(p) else None
    main = BINARIES[name][0]
    p = _local(main)
    if p.exists():
        return p
    sys_path = shutil.which(main)
    return Path(sys_path) if sys_path else None


def ffmpeg_dir():
    p = find("ffmpeg")
    return str(p.parent) if p else None


def _publish():
    events.publish("tools", public_status())


def public_status() -> dict:
    out = {}
    for k in BINARIES:
        s = dict(status[k])
        p = find(k)
        if s["state"] in ("unknown", "missing", "ready"):
            s["state"] = "ready" if p else "missing"
        s["path"] = str(p) if p else ""
        s["label"] = LABELS[k]
        out[k] = s
    return out


def _extract(archive: Path, kind: str, wanted: list):
    found = {}
    if kind == "zip":
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                base = Path(info.filename).name
                for w in wanted:
                    if base in (w, w + ".exe") and not info.is_dir():
                        dest = _local(w)
                        with z.open(info) as src, open(dest, "wb") as out:
                            shutil.copyfileobj(src, out)
                        found[w] = dest
    elif kind == "tar":
        with tarfile.open(archive) as t:
            for m in t.getmembers():
                base = Path(m.name).name
                for w in wanted:
                    if base == w and m.isfile():
                        dest = _local(w)
                        with t.extractfile(m) as src, open(dest, "wb") as out:
                            shutil.copyfileobj(src, out)
                        found[w] = dest
    for p in found.values():
        p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return found


def install(name: str, force=False) -> Path:
    """Download a tool (blocking). Safe to call from several threads."""
    if IS_ANDROID:
        p = find(name)
        if p:
            return p
        raise RuntimeError(f"{LABELS[name]} is not available in the phone app")
    with _locks[name]:
        if not force and _local(BINARIES[name][0]).exists():
            return _local(BINARIES[name][0])
        src = _sources(name)
        if not src:
            raise RuntimeError(f"{name} is not available for this platform")
        url, kind = src
        st = status[name]
        st.update(state="downloading", progress=0, error="")
        _publish()
        last = [0.0]

        def prog(done, total):
            if total and time.time() - last[0] > 0.4:
                last[0] = time.time()
                st["progress"] = round(done * 100 / total, 1)
                _publish()

        try:
            tmpdir = TOOLS_DIR / f".dl-{name}"
            shutil.rmtree(tmpdir, ignore_errors=True)
            tmpdir.mkdir()
            archive = tmpdir / Path(url.split("?")[0]).name
            if not archive.suffix and kind == "zip":
                archive = archive.with_suffix(".zip")
            log.info("Downloading %s from %s", name, url)
            net.download(url, archive, progress=prog, timeout=120)
            st.update(state="installing", progress=100)
            _publish()
            if kind == "raw":
                dest = _local(BINARIES[name][0])
                tmp = dest.with_name(dest.name + ".new")
                shutil.move(str(archive), tmp)
                tmp.chmod(0o755)
                os.replace(tmp, dest)
            else:
                got = _extract(archive, kind, BINARIES[name])
                if BINARIES[name][0] not in got:
                    raise RuntimeError(f"{name} binary not found in download")
            shutil.rmtree(tmpdir, ignore_errors=True)
            m = _meta()
            m[name] = {"installed": time.time(), "url": url}
            _save_meta(m)
            st.update(state="ready", progress=100)
            log.info("%s ready", name)
            return _local(BINARIES[name][0])
        except Exception as e:
            st.update(state="error", error=str(e))
            log.error("Installing %s failed: %s", name, e)
            raise
        finally:
            _publish()


def ensure(name: str):
    """Return the tool path, downloading it first if needed."""
    p = find(name)
    if p:
        return p
    return install(name)


def refresh_old():
    """Re-download tools we installed long ago (keeps deno/ffmpeg current)."""
    from . import jobs
    m = _meta()
    for name, info in m.items():
        if name not in BINARIES or name == "cloudflared":
            continue
        if time.time() - info.get("installed", 0) > REFRESH_DAYS * 86400 and not jobs.manager.busy():
            try:
                install(name, force=True)
            except Exception:
                pass


def prefetch():
    """Background: make sure ffmpeg and deno exist so the first download is fast."""
    for name in ("deno", "ffmpeg"):
        if not find(name):
            try:
                install(name)
            except Exception:
                pass
    refresh_old()
    _publish()
