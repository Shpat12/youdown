"""Download queue built on yt-dlp."""
import glob
import logging
import os
import re
import secrets
import shutil
import threading
import time
from pathlib import Path

from . import events, library, settings, tools
from .paths import DATA_DIR

log = logging.getLogger("youdown.jobs")
TMP_DIR = DATA_DIR / "tmp"
TMP_DIR.mkdir(exist_ok=True)
# "save to this device" downloads wait here until the device has fetched them
OUTBOX = DATA_DIR / "outbox"
OUTBOX.mkdir(exist_ok=True)
OUTBOX_TTL = 12 * 3600


class Cancelled(Exception):
    pass


def ytdlp():
    import yt_dlp
    return yt_dlp


class _Logger:
    def __init__(self, job=None):
        self.job = job

    def debug(self, msg):
        if self.job and not msg.startswith("[debug]"):
            self.job.last_log = msg[:300]

    def info(self, msg):
        self.debug(msg)

    def warning(self, msg):
        log.info("yt-dlp warning: %s", msg)

    def error(self, msg):
        log.warning("yt-dlp error: %s", msg)


def clean_error(e) -> str:
    msg = str(e)
    msg = re.sub(r"\x1b\[[0-9;]*m", "", msg)
    msg = msg.replace("ERROR: ", "")
    if "Sign in to confirm" in msg:
        msg += " - Tip: set 'Use cookies from browser' in Settings."
    return msg.strip()[:500]


def base_opts(job=None) -> dict:
    """Options shared by info extraction and downloads."""
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "logger": _Logger(job),
        "windowsfilenames": True,
        "socket_timeout": 30,
        "retries": 10,
        "fragment_retries": 10,
        "concurrent_fragment_downloads": 4,
        "remote_components": ["ejs:github"],
    }
    deno = tools.find("deno")
    if deno:
        opts["js_runtimes"] = {"deno": {"path": str(deno)}}
    ff = tools.ffmpeg_dir()
    if ff:
        opts["ffmpeg_location"] = ff
    browser = settings.get("cookies_browser")
    if browser:
        opts["cookiesfrombrowser"] = (browser,)
    return opts


# --------------------------------------------------------------------------- info

def _fmt_entry(f: dict) -> dict:
    # yt-dlp: "none" = stream absent, None = unknown (assume present unless it's an audio-only container)
    audio_ext = f.get("ext") in ("m4a", "mp3", "opus", "ogg", "aac", "flac", "wav", "weba")
    has_v = f.get("vcodec") != "none" and not (f.get("vcodec") is None and (audio_ext or f.get("resolution") == "audio only"))
    has_a = f.get("acodec") != "none"
    return {
        "id": f.get("format_id"),
        "ext": f.get("ext"),
        "height": f.get("height"),
        "width": f.get("width"),
        "fps": f.get("fps"),
        "vcodec": (f.get("vcodec") or "").split(".")[0] if has_v else "",
        "acodec": (f.get("acodec") or "").split(".")[0] if has_a else "",
        "abr": f.get("abr"),
        "tbr": f.get("tbr"),
        "size": f.get("filesize") or f.get("filesize_approx"),
        "note": f.get("format_note") or "",
        "dynamic_range": f.get("dynamic_range") or "",
        "video": has_v,
        "audio": has_a,
        "language": f.get("language"),
    }


def _summarize(info: dict) -> dict:
    formats = [f for f in info.get("formats") or [] if f.get("protocol") != "mhtml"
               and f.get("ext") != "mhtml"]
    entries = [_fmt_entry(f) for f in formats]
    audio_only = [e for e in entries if e["audio"] and not e["video"]]
    best_audio = max(audio_only, key=lambda e: (e["abr"] or e["tbr"] or 0), default=None)
    heights = {}
    for e in entries:
        if e["video"] and e["height"]:
            h = e["height"]
            cur = heights.setdefault(h, {"height": h, "fps": 0, "codecs": set(), "size": 0, "hdr": False})
            cur["fps"] = max(cur["fps"], e["fps"] or 0)
            if e["vcodec"]:
                cur["codecs"].add(e["vcodec"])
            cur["size"] = max(cur["size"], e["size"] or 0)
            if e["dynamic_range"] and e["dynamic_range"] != "SDR":
                cur["hdr"] = True
    qualities = []
    for h in sorted(heights, reverse=True):
        q = heights[h]
        size = q["size"] + ((best_audio or {}).get("size") or 0) if q["size"] else None
        qualities.append({"height": h, "fps": round(q["fps"] or 0), "codecs": sorted(q["codecs"]),
                          "size": size, "hdr": q["hdr"]})

    def langs(d):
        out = []
        for code, tracks in (d or {}).items():
            if code == "live_chat":
                continue
            name = next((t.get("name") for t in tracks if t.get("name")), code)
            out.append({"code": code, "name": name})
        return out

    auto = langs(info.get("automatic_captions"))
    # put original-language auto captions first, the rest are machine translations
    auto.sort(key=lambda x: (not x["code"].endswith("-orig"), x["name"].lower()))
    return {
        "type": "video",
        "id": info.get("id"),
        "url": info.get("webpage_url") or info.get("original_url"),
        "title": info.get("title"),
        "uploader": info.get("uploader") or info.get("channel"),
        "duration": info.get("duration"),
        "views": info.get("view_count"),
        "upload_date": info.get("upload_date"),
        "thumbnail": info.get("thumbnail"),
        "extractor": info.get("extractor_key"),
        "is_live": info.get("is_live"),
        "qualities": qualities,
        "formats": entries,
        "best_audio": best_audio,
        "subtitles": langs(info.get("subtitles")),
        "auto_subtitles": auto,
        "has_thumbnail": bool(info.get("thumbnail") or info.get("thumbnails")),
        "playlist_id": info.get("playlist_id"),
    }


def _thumb_of(entry: dict) -> str:
    if entry.get("thumbnail"):
        return entry["thumbnail"]
    th = entry.get("thumbnails") or []
    return th[-1]["url"] if th else ""


def analyze(url: str, playlist: bool = True) -> dict:
    yt = ytdlp()
    opts = base_opts()
    opts.update({"extract_flat": "in_playlist", "noplaylist": not playlist, "skip_download": True})
    with manager.ytdlp_lock:
        pass  # wait while yt-dlp is being reloaded
    try:
        with yt.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        raise ValueError(clean_error(e))
    if info.get("_type") == "playlist" or info.get("entries") is not None:
        entries = []
        for i, e in enumerate(info.get("entries") or [], 1):
            if not e:
                continue
            entries.append({
                "index": i,
                "id": e.get("id"),
                "title": e.get("title") or e.get("id"),
                "url": e.get("url") or e.get("webpage_url"),
                "duration": e.get("duration"),
                "uploader": e.get("uploader") or e.get("channel"),
                "thumbnail": _thumb_of(e),
            })
        return {
            "type": "playlist",
            "id": info.get("id"),
            "url": info.get("webpage_url") or url,
            "title": info.get("title") or "Playlist",
            "uploader": info.get("uploader") or info.get("channel"),
            "thumbnail": _thumb_of(info) or (entries[0]["thumbnail"] if entries else ""),
            "count": len(entries),
            "entries": entries,
        }
    return _summarize(info)


def split_bulk(text: str) -> list:
    """Lines / links from a pasted block. Several links on one line are split too."""
    out = []
    for line in re.split(r"[\r\n]+", text or ""):
        line = line.strip().strip(",;")
        if not line:
            continue
        urls = re.findall(r"https?://\S+", line)
        if urls:
            out += [u.rstrip(",;") for u in urls]
        else:
            out.append(line)
    seen, uniq = set(), []
    for x in out:
        if x not in seen:
            seen.add(x)
            uniq.append(x)
    return uniq[:500]


YT_VIDEO_RE = re.compile(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/)|youtu\.be/)([\w-]{11})")


def _youtube_oembed(url: str):
    """Title + thumbnail of a single YouTube video without a full extraction (fast, no bot checks)."""
    m = YT_VIDEO_RE.search(url)
    if not m or "list=" in url:
        return None
    from urllib.parse import quote
    from . import net
    vid = m.group(1)
    watch = f"https://www.youtube.com/watch?v={vid}"
    try:
        d = net.get_json(f"https://www.youtube.com/oembed?format=json&url={quote(watch, safe='')}", timeout=10)
    except Exception:
        return None
    return {"type": "video", "id": vid, "title": d.get("title") or vid, "url": watch, "duration": None,
            "uploader": d.get("author_name"), "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"}


def analyze_bulk(lines: list) -> dict:
    """Load many links / playlists / song names at once and merge them into one list."""
    from concurrent.futures import ThreadPoolExecutor

    def one(line):
        is_url = bool(re.match(r"^https?://", line)) or bool(re.match(r"^([\w-]+\.)+[a-z]{2,}(/|$)", line, re.I))
        url = (line if line.startswith("http") else "https://" + line) if is_url else f"ytsearch1:{line}"
        quick = _youtube_oembed(url) if is_url else None
        if quick:
            return line, is_url, quick, ""
        try:
            return line, is_url, analyze(url), ""
        except Exception as e:
            return line, is_url, None, str(e)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(one, lines))
    # retry failures once, one at a time (sites dislike bursts of requests)
    for n, (line, is_url, res, err) in enumerate(results):
        if err and "404" not in err:
            time.sleep(1)
            results[n] = one(line)
    entries, errors, groups = [], [], 0
    for line, is_url, res, err in results:
        if err or not res:
            errors.append({"line": line, "error": err or "Nothing found"})
            continue
        if res["type"] == "playlist" and is_url:
            groups += 1
            for e in res["entries"]:
                entries.append(dict(e, group=res["title"], pl_index=e["index"]))
        elif res["type"] == "playlist":  # a search: take the best match
            if res["entries"]:
                e = res["entries"][0]
                entries.append(dict(e, group="", query=line))
            else:
                errors.append({"line": line, "error": "No results"})
        else:
            entries.append({"id": res.get("id"), "title": res.get("title"), "url": res.get("url") or line,
                            "duration": res.get("duration"), "uploader": res.get("uploader"),
                            "thumbnail": res.get("thumbnail"), "group": ""})
    for i, e in enumerate(entries, 1):
        e["index"] = i
    return {"type": "playlist", "bulk": True, "id": "bulk", "url": "", "title": f"{len(entries)} items from {len(lines)} lines",
            "uploader": f"{groups} playlist{'s' if groups != 1 else ''}" if groups else "",
            "thumbnail": entries[0]["thumbnail"] if entries else "", "count": len(entries),
            "entries": entries, "errors": errors}


# --------------------------------------------------------------------------- jobs

class Job:
    def __init__(self, url: str, options: dict):
        self.id = secrets.token_urlsafe(8)
        self.url = url
        self.options = options
        self.title = options.get("title") or url
        self.thumbnail = options.get("thumbnail") or ""
        self.mode = options.get("mode", "video")
        self.destination = "library" if options.get("destination") == "library" else "device"
        self.device_id = options.get("device_id") or ""
        self.outputs = []      # files waiting in the outbox for the device
        self.info_meta = {}
        self.status = "queued"   # queued, running, processing, done, error, cancelled
        self.progress = 0.0
        self.speed = None
        self.eta = None
        self.downloaded = 0
        self.total = None
        self.part = 1
        self.parts = 1
        self.stage = ""
        self.error = ""
        self.last_log = ""
        self.library_id = None
        self.created = time.time()
        self.cancel_flag = False
        self._last_pub = 0.0
        self._finished_parts = 0

    def public(self) -> dict:
        return {k: getattr(self, k) for k in (
            "id", "url", "title", "thumbnail", "mode", "status", "progress", "speed", "eta",
            "downloaded", "total", "part", "parts", "stage", "error", "library_id", "created",
            "destination", "device_id")} | {
            "playlist": self.options.get("playlist_title") or "",
            "outputs": [{k: v for k, v in o.items() if k != "path"} for o in self.outputs]}

    def publish(self, force=False):
        now = time.time()
        if force or now - self._last_pub > 0.35:
            self._last_pub = now
            events.publish("job", self.public())

    # yt-dlp hooks -------------------------------------------------------
    def progress_hook(self, d):
        if self.cancel_flag:
            raise Cancelled()
        st = d.get("status")
        if st == "downloading":
            self.status = "running"
            done = d.get("downloaded_bytes") or 0
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            frac = (done / total) if total else 0
            self.downloaded, self.total = done, total
            self.speed, self.eta = d.get("speed"), d.get("eta")
            self.part = min(self._finished_parts + 1, self.parts)
            fmt = d.get("info_dict") or {}
            if fmt.get("vcodec") not in (None, "none") and fmt.get("acodec") in (None, "none"):
                self.stage = "Downloading video"
            elif fmt.get("acodec") not in (None, "none") and fmt.get("vcodec") in (None, "none"):
                self.stage = "Downloading audio"
            else:
                self.stage = "Downloading"
            self.progress = round(min(99.0, (self._finished_parts + frac) * 100 / self.parts), 1)
            self.publish()
        elif st == "finished":
            self._finished_parts += 1
            self.progress = round(min(99.0, self._finished_parts * 100 / self.parts), 1)
            self.publish(force=True)

    def pp_hook(self, d):
        if self.cancel_flag:
            raise Cancelled()
        if d.get("status") == "started":
            names = {
                "Merger": "Merging video + audio", "FFmpegMerger": "Merging video + audio",
                "FFmpegExtractAudio": "Converting audio", "EmbedThumbnail": "Embedding thumbnail",
                "FFmpegEmbedSubtitle": "Embedding subtitles", "FFmpegMetadata": "Writing metadata",
                "FFmpegSubtitlesConvertor": "Converting subtitles",
                "FFmpegThumbnailsConvertor": "Converting thumbnail",
                "FFmpegVideoConvertor": "Converting video", "FFmpegVideoRemuxer": "Remuxing",
            }
            pp = d.get("postprocessor", "")
            if pp in ("MoveFiles", "MoveFilesAfterDownload"):
                return
            self.status = "processing"
            self.stage = names.get(pp, "Processing")
            self.publish(force=True)


def build_opts(job: Job, folder: Path) -> dict:
    o = job.options
    mode = job.mode
    opts = base_opts(job)
    prefix = ""
    if o.get("playlist_index") and o.get("playlist_title"):
        prefix = f"{int(o['playlist_index']):03d} - "
    name = prefix + "%(title).180B"
    if mode == "video" and not o.get("include_audio", True):
        name += " (video only)"
    opts.update({
        "paths": {"home": str(folder), "temp": str(TMP_DIR / job.id)},
        "outtmpl": {"default": name + ".%(ext)s", "thumbnail": name + ".%(ext)s", "subtitle": name + ".%(ext)s"},
        "noplaylist": True,
        "progress_hooks": [job.progress_hook],
        "postprocessor_hooks": [job.pp_hook],
        "overwrites": True,
        "updatetime": False,
    })
    pps = []

    subs = o.get("subtitles") or {}
    thumb = o.get("thumbnail_opts") or {}
    want_subs = bool(subs.get("langs")) and (subs.get("embed") or subs.get("save"))
    want_meta = o.get("metadata", True)

    if mode == "video":
        q = str(o.get("quality") or "best")
        audio = o.get("include_audio", True)
        container = o.get("container") or "mp4"
        if o.get("format_id"):
            fid = o["format_id"]
            fmt = f"{fid}+ba/{fid}" if audio and not o.get("format_has_audio") else fid
        elif q.isdigit():
            fmt = (f"bv*[height<={q}]+ba/b[height<={q}]/bv*+ba/b" if audio
                   else f"bv[height<={q}]/bv*[height<={q}]/bv/bv*/b")
        else:
            fmt = "bv*+ba/b" if audio else "bv/bv*/b"
        opts["format"] = fmt
        codec = o.get("codec") or "auto"
        sort = ["res", "fps"]
        if codec == "h264":
            sort += ["vcodec:h264", "acodec:m4a"]
        elif codec == "vp9":
            sort += ["vcodec:vp9"]
        elif codec == "av1":
            sort += ["vcodec:av01"]
        elif container == "mp4":
            sort += ["vcodec:h264", "acodec:m4a"]
        elif container == "webm":
            sort += ["vcodec:vp9", "acodec:opus"]
        opts["format_sort"] = sort
        opts["merge_output_format"] = f"{container}/mkv" if container != "mkv" else "mkv"
        # make sure the final file uses the chosen container even when nothing was merged
        remux = {"mp4": "mp4", "mkv": "mkv", "webm": "webm>webm/mkv"}[container]
        pps.append({"key": "FFmpegVideoRemuxer", "preferedformat": remux})
    elif mode == "audio":
        afmt = o.get("audio_format") or "mp3"
        aq = str(o.get("audio_quality") or "320")
        opts["format"] = "ba/b"
        if afmt == "opus" and aq.isdigit() and int(aq) > 256:
            aq = "256"  # libopus refuses higher bitrates on mono sources
        pps.append({"key": "FFmpegExtractAudio", "preferredcodec": afmt if afmt != "best" else "best",
                    "preferredquality": "0" if aq == "best" else aq})
    elif mode == "subtitles":
        opts["skip_download"] = True
        want_subs = True
        subs = dict(subs, save=True, embed=False)
    elif mode == "thumbnail":
        opts["skip_download"] = True
        thumb = dict(thumb, save=True, embed=False)

    if want_subs:
        opts["writesubtitles"] = True
        opts["writeautomaticsub"] = subs.get("auto", True)
        opts["subtitleslangs"] = subs.get("langs") or ["en"]
        sfmt = subs.get("format") or "srt"
        opts["subtitlesformat"] = "srt/vtt/best" if sfmt == "srt" else f"{sfmt}/best"
        if sfmt in ("srt", "vtt", "ass", "lrc") and tools.find("ffmpeg"):
            pps.append({"key": "FFmpegSubtitlesConvertor", "format": sfmt, "when": "before_dl"})
        if subs.get("embed") and mode == "video":
            pps.append({"key": "FFmpegEmbedSubtitle", "already_have_subtitle": bool(subs.get("save"))})

    want_thumb_embed = thumb.get("embed") and (
        (mode == "video" and (o.get("container") or "mp4") in ("mp4", "mkv")) or
        (mode == "audio" and (o.get("audio_format") or "mp3") not in ("wav",)))
    if thumb.get("save") or want_thumb_embed:
        opts["writethumbnail"] = True
        tfmt = thumb.get("format") or "jpg"
        if tools.find("ffmpeg"):
            pps.append({"key": "FFmpegThumbnailsConvertor", "format": tfmt, "when": "before_dl"})

    if want_meta and mode in ("video", "audio"):
        pps.append({"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": True})
    if want_thumb_embed:
        pps.append({"key": "EmbedThumbnail", "already_have_thumbnail": bool(thumb.get("save"))})
    opts["postprocessors"] = pps
    return opts


def _target_folder(job: Job) -> Path:
    if job.destination == "device":
        folder = OUTBOX / job.id
        folder.mkdir(parents=True, exist_ok=True)
        return folder
    root = settings.download_dir()
    sub = {"video": "Videos", "audio": "Music", "subtitles": "Subtitles", "thumbnail": "Thumbnails"}[job.mode]
    folder = root / sub
    pl = job.options.get("playlist_title")
    if pl and settings.get("playlist_subfolder"):
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", pl).strip(" .")[:120] or "Playlist"
        folder = folder / safe
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _snapshot(base: str) -> dict:
    out = {}
    for p in glob.glob(glob.escape(base) + ".*"):
        try:
            out[p] = os.stat(p).st_mtime_ns
        except OSError:
            pass
    return out


def _collect(base: str, before: dict):
    """Files belonging to this download: same base name, new or rewritten during the job."""
    files = []
    for p in glob.glob(glob.escape(base) + ".*"):
        path = Path(p)
        if path.suffix in (".part", ".ytdl", ".temp") or ".part-" in path.name:
            continue
        try:
            if path.is_file() and before.get(p) != path.stat().st_mtime_ns:
                files.append(path)
        except OSError:
            pass
    return files


def _cleanup_partials(base: str):
    for p in glob.glob(glob.escape(base) + ".*"):
        if p.endswith((".part", ".ytdl")) or ".part-" in p or ".temp." in p:
            try:
                Path(p).unlink()
            except OSError:
                pass


def _strip_audio(path: Path):
    """Remove audio streams (when the site only offered video+audio in one file)."""
    import subprocess
    ff = tools.find("ffmpeg")
    if not ff:
        return
    tmp = path.with_name(path.stem + ".noaudio" + path.suffix)
    flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
    r = subprocess.run([str(ff), "-y", "-loglevel", "error", "-i", str(path), "-map", "0", "-map", "-0:a",
                        "-c", "copy", str(tmp)], capture_output=True, creationflags=flags)
    if r.returncode == 0 and tmp.exists():
        os.replace(tmp, path)
    else:
        tmp.unlink(missing_ok=True)


def run_job(job: Job):
    yt = ytdlp()
    base = None
    before = {}
    try:
        needs_ffmpeg = job.mode in ("video", "audio") or job.options.get("subtitles", {}).get("langs")
        if needs_ffmpeg and not tools.find("ffmpeg"):
            job.stage = "Installing FFmpeg (first run only)"
            job.status = "running"
            job.publish(force=True)
            tools.ensure("ffmpeg")
        if not tools.find("deno"):
            try:
                job.stage = "Installing YouTube helper (first run only)"
                job.publish(force=True)
                tools.ensure("deno")
            except Exception:
                pass
        folder = _target_folder(job)
        opts = build_opts(job, folder)
        job.status = "running"
        job.stage = "Fetching info"
        job.publish(force=True)
        for attempt in range(2):
            try:
                with yt.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(job.url, download=False)
                    if info.get("_type") == "playlist" and info.get("entries"):
                        info = next(e for e in info["entries"] if e)
                    job.title = info.get("title") or job.title
                    job.thumbnail = job.thumbnail or info.get("thumbnail") or ""
                    if job.mode in ("video", "audio"):
                        job.parts = max(1, len(info.get("requested_formats") or [None]))
                    job.publish(force=True)
                    base = str(Path(ydl.prepare_filename(info)).with_suffix(""))
                    before = _snapshot(base)
                    result = ydl.process_ie_result(ydl.sanitize_info(info), download=True)
                    if result:
                        base = str(Path(ydl.prepare_filename(result)).with_suffix(""))
                break
            except Cancelled:
                raise
            except Exception as e:
                # YouTube links sometimes expire / get a 403: fetch fresh links once and retry
                if attempt == 0 and not job.cancel_flag and "403" in str(e):
                    log.info("Got 403, retrying %s with fresh links", job.url)
                    job._finished_parts = 0
                    job.stage = "Retrying"
                    job.publish(force=True)
                    time.sleep(2)
                    continue
                raise
        files = _collect(base, before)
        if job.mode == "video":
            wanted = ("video",)
        elif job.mode == "audio":
            wanted = ("audio",)
        elif job.mode == "subtitles":
            wanted = ("subtitle",)
        else:
            wanted = ("image",)
        prefer = {"video": job.options.get("container") or "mp4", "audio": job.options.get("audio_format") or "",
                  "subtitles": (job.options.get("subtitles") or {}).get("format") or "",
                  "thumbnail": (job.options.get("thumbnail_opts") or {}).get("format") or ""}[job.mode]
        files.sort(key=lambda f: f.suffix.lower().lstrip(".") != prefer)
        main = next((f for f in files if library.kind_of(f) in wanted), None)
        if job.mode == "video" and not main:
            main = next((f for f in files if library.kind_of(f) == "audio"), None)
        if not main:
            raise RuntimeError("Nothing was downloaded (no matching subtitles/thumbnail?)")
        if job.mode == "video" and not job.options.get("include_audio", True):
            _strip_audio(main)
        extras = [f for f in files if f != main]
        job.info_meta = {"title": job.title, "url": job.url, "uploader": info.get("uploader") or info.get("channel"),
                         "duration": info.get("duration"), "thumbnail": info.get("thumbnail"),
                         "playlist": job.options.get("playlist_title") or ""}
        if job.destination == "device":
            job.outputs = [{"index": i, "name": f.name, "size": f.stat().st_size, "kind": library.kind_of(f),
                            "path": str(f)} for i, f in enumerate([main] + extras)]
            job.stage = "Ready to save"
        else:
            item = library.add(main, extras, job.info_meta)
            job.library_id = item["id"]
            job.stage = "Completed"
        job.status, job.progress = "done", 100.0
    except Cancelled:
        job.status, job.stage = "cancelled", "Cancelled"
        if base:
            _cleanup_partials(base)
    except Exception as e:
        if job.cancel_flag:
            job.status, job.stage = "cancelled", "Cancelled"
            if base:
                _cleanup_partials(base)
        else:
            log.exception("Job failed")
            job.status, job.error, job.stage = "error", clean_error(e), "Failed"
    shutil.rmtree(TMP_DIR / job.id, ignore_errors=True)
    if job.destination == "device" and job.status != "done":
        shutil.rmtree(OUTBOX / job.id, ignore_errors=True)
    job.publish(force=True)


def keep_in_library(job: Job) -> dict:
    """Move a 'this device' download into the library on the PC."""
    if job.destination != "device" or not job.outputs:
        raise RuntimeError("Nothing to keep")
    tmp = Job(job.url, dict(job.options, destination="library"))
    tmp.mode = job.mode
    folder = _target_folder(tmp)
    moved = []
    for o in job.outputs:
        src = Path(o["path"])
        if src.exists():
            dest = folder / src.name
            shutil.move(str(src), str(dest))
            moved.append(dest)
    if not moved:
        raise RuntimeError("The file is gone (it was already cleaned up)")
    item = library.add(moved[0], moved[1:], job.info_meta or {"title": job.title, "url": job.url})
    shutil.rmtree(OUTBOX / job.id, ignore_errors=True)
    job.outputs, job.destination, job.library_id, job.stage = [], "library", item["id"], "Saved to library"
    job.publish(force=True)
    return item


def cleanup_outbox():
    """Delete device downloads nobody collected (runs in the background)."""
    now = time.time()
    for d in OUTBOX.iterdir():
        try:
            if d.is_dir() and now - d.stat().st_mtime > OUTBOX_TTL:
                shutil.rmtree(d, ignore_errors=True)
                job = manager.jobs.get(d.name)
                if job:
                    job.outputs = []
                    job.stage = "Expired"
                    job.publish(force=True)
        except OSError:
            pass


class Manager:
    def __init__(self):
        self.jobs: dict = {}
        self.lock = threading.RLock()
        self.ytdlp_lock = threading.RLock()
        self.running = 0

    def busy(self) -> bool:
        return self.running > 0

    def add(self, url: str, options: dict) -> Job:
        job = Job(url, options)
        with self.lock:
            self.jobs[job.id] = job
        job.publish(force=True)
        self._pump()
        return job

    def _pump(self):
        with self.ytdlp_lock, self.lock:
            limit = max(1, int(settings.get("concurrent") or 2))
            for job in sorted(self.jobs.values(), key=lambda j: j.created):
                if self.running >= limit:
                    break
                if job.status == "queued":
                    job.status = "running"
                    job.stage = "Starting"
                    self.running += 1
                    threading.Thread(target=self._run, args=(job,), daemon=True).start()

    def _run(self, job: Job):
        try:
            run_job(job)
        finally:
            with self.lock:
                self.running -= 1
            self._pump()
            if not self.busy():
                from . import libs
                threading.Thread(target=libs.reload_if_idle, daemon=True).start()

    def cancel(self, job_id: str):
        job = self.jobs.get(job_id)
        if not job:
            return
        job.cancel_flag = True
        if job.status == "queued":
            job.status, job.stage = "cancelled", "Cancelled"
        job.publish(force=True)

    def retry(self, job_id: str):
        job = self.jobs.get(job_id)
        if job and job.status in ("error", "cancelled"):
            self.remove(job_id)
            return self.add(job.url, job.options)

    def remove(self, job_id: str):
        with self.lock:
            job = self.jobs.get(job_id)
            if job and job.status in ("running", "processing"):
                return
            self.jobs.pop(job_id, None)
        shutil.rmtree(OUTBOX / job_id, ignore_errors=True)
        events.publish("job_removed", {"id": job_id})

    def clear_finished(self):
        with self.lock:
            for jid, j in list(self.jobs.items()):
                if j.status in ("done", "error", "cancelled"):
                    self.jobs.pop(jid)
                    shutil.rmtree(OUTBOX / jid, ignore_errors=True)
                    events.publish("job_removed", {"id": jid})

    def list(self):
        with self.lock:
            return [j.public() for j in sorted(self.jobs.values(), key=lambda j: -j.created)]


manager = Manager()
