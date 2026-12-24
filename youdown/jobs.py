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
    js = tools.find("deno")   # on Android this is QuickJS
    if js:
        kind = "quickjs" if js.name.startswith("qjs") else "deno"
        opts["js_runtimes"] = {kind: {"path": str(js)}}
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

DESTINATIONS = ("device", "library", "drive")


def _destinations(options: dict) -> list:
    d = options.get("destinations")
    if isinstance(d, str):
        d = [d]
    if not d:
        d = [options.get("destination") or settings.get("save_to") or "device"]
    d = [x for x in d if x in DESTINATIONS]
    return d or ["device"]


def safe_name(name: str, limit=120) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "").strip(" .")[:limit] or "YouDown"


class Job:
    def __init__(self, url: str, options: dict):
        self.id = secrets.token_urlsafe(8)
        self.url = url
        self.options = options
        self.title = options.get("title") or url
        self.thumbnail = options.get("thumbnail") or ""
        self.mode = options.get("mode", "video")
        self.destinations = _destinations(options)
        self.device_id = options.get("device_id") or ""
        self.batch_id = options.get("batch_id") or ""
        self.outputs = []      # files waiting in the outbox for the device
        self.drive = None      # {"status", "progress", "links": [...], "error"}
        self.warnings = []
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

    @property
    def destination(self):  # kept for older clients
        return "device" if "device" in self.destinations else self.destinations[0]

    def public(self) -> dict:
        return {k: getattr(self, k) for k in (
            "id", "url", "title", "thumbnail", "mode", "status", "progress", "speed", "eta",
            "downloaded", "total", "part", "parts", "stage", "error", "library_id", "created",
            "destination", "destinations", "device_id", "batch_id", "warnings", "drive")} | {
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


# ---------------------------------------------------------------- subtitles

def _want_subs(job: Job) -> dict:
    """Subtitle request of a job ({} = none)."""
    o = job.options
    subs = dict(o.get("subtitles") or {})
    if job.mode == "subtitles":
        subs.update(save=True, embed=False)
    if not subs.get("langs") or not (subs.get("save") or subs.get("embed")):
        return {}
    if job.mode != "video":
        subs["embed"] = False
        subs["save"] = True
    return subs


def pick_sub_langs(info: dict, wanted: list, allow_auto=True):
    """Best available subtitle track for each wanted language.

    'en' matches en, en-US, en-GB … ; for auto captions the original track
    (en-orig) is preferred because translated ones are slow and get rate limited.
    Returns (picked_keys, missing_langs).
    """
    manual = {k: v for k, v in (info.get("subtitles") or {}).items() if k != "live_chat"}
    auto = info.get("automatic_captions") or {} if allow_auto else {}
    picked, missing = [], []

    def base(k):
        return k.split("-")[0].lower()

    for w in wanted:
        wb = base(w)
        choice = None
        if w in manual:
            choice = w
        else:
            near = sorted(k for k in manual if base(k) == wb)
            if near:
                choice = near[0]
        if not choice and auto:
            for cand in (w + "-orig", w, wb + "-orig", wb):
                if cand in auto:
                    choice = cand
                    break
        if choice and choice not in picked:
            picked.append(choice)
        elif not choice:
            missing.append(w)
    return picked, missing


def available_sub_names(info: dict) -> str:
    keys = [k for k in (info.get("subtitles") or {}) if k != "live_chat"]
    orig = [k[:-5] for k in (info.get("automatic_captions") or {}) if k.endswith("-orig")]
    txt = ", ".join(keys[:12]) or "none"
    if orig:
        txt += f" (auto-generated: {', '.join(orig)})"
    return txt


def _is_sub_error(e) -> bool:
    m = str(e).lower()
    return "subtitle" in m or "timedtext" in m


def build_opts(job: Job, folder: Path, with_subs=True) -> dict:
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

    subs = _want_subs(job) if with_subs else {}
    thumb = dict(o.get("thumbnail_opts") or {})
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
    elif mode == "thumbnail":
        opts["skip_download"] = True
        thumb = dict(thumb, save=True, embed=False)

    if subs:
        opts["writesubtitles"] = True
        opts["writeautomaticsub"] = subs.get("auto", True)
        opts["subtitleslangs"] = list(subs["langs"])  # narrowed per video in run_job
        opts["sleep_interval_subtitles"] = 1           # be gentle: YouTube rate-limits subtitles
        sfmt = subs.get("format") or "srt"
        opts["subtitlesformat"] = "srt/vtt/best" if sfmt == "srt" else f"{sfmt}/vtt/best"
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


def _library_folder(job: Job) -> Path:
    root = settings.download_dir()
    sub = {"video": "Videos", "audio": "Music", "subtitles": "Subtitles", "thumbnail": "Thumbnails"}[job.mode]
    folder = root / sub
    pl = job.options.get("playlist_title")
    if pl and settings.get("playlist_subfolder"):
        folder = folder / safe_name(pl)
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


def _ffmpeg(args) -> bool:
    import subprocess
    ff = tools.find("ffmpeg")
    if not ff:
        return False
    flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
    r = subprocess.run([str(ff), "-y", "-loglevel", "error"] + args, capture_output=True, creationflags=flags)
    return r.returncode == 0


def _strip_audio(path: Path):
    """Remove audio streams (when the site only offered video+audio in one file)."""
    tmp = path.with_name(path.stem + ".noaudio" + path.suffix)
    if _ffmpeg(["-i", str(path), "-map", "0", "-map", "-0:a", "-c", "copy", str(tmp)]) and tmp.exists():
        os.replace(tmp, path)
    else:
        tmp.unlink(missing_ok=True)


def _embed_subs(media: Path, subs: list) -> bool:
    """Mux subtitle files into a video after the fact (used when subtitles came in a 2nd pass)."""
    if not subs:
        return False
    codec = {".mp4": "mov_text", ".m4v": "mov_text", ".mov": "mov_text", ".webm": "webvtt"}.get(media.suffix.lower(), "srt")
    tmp = media.with_name(media.stem + ".subs" + media.suffix)
    args = ["-i", str(media)]
    for s in subs:
        args += ["-i", str(s)]
    args += ["-map", "0"]
    for n in range(len(subs)):
        args += ["-map", str(n + 1)]
    args += ["-c", "copy", "-c:s", codec]
    for n, s in enumerate(subs):
        lang = s.suffixes[-2].lstrip(".") if len(s.suffixes) >= 2 else ""
        if lang:
            args += [f"-metadata:s:s:{n}", f"language={lang.split('-')[0]}"]
    args.append(str(tmp))
    if _ffmpeg(args) and tmp.exists():
        os.replace(tmp, media)
        return True
    tmp.unlink(missing_ok=True)
    return False


def _subs_pass(job: Job, folder: Path, langs: list, subs: dict) -> list:
    """Download only the subtitles, retrying with pauses when YouTube rate-limits (HTTP 429)."""
    yt = ytdlp()
    opts = base_opts(job)
    name = Path(job._base).name if getattr(job, "_base", None) else "%(title).180B"
    opts.update({
        "paths": {"home": str(folder), "temp": str(TMP_DIR / job.id)},
        "outtmpl": {"default": name + ".%(ext)s", "subtitle": name + ".%(ext)s"},
        "skip_download": True, "noplaylist": True, "overwrites": True, "updatetime": False,
        "writesubtitles": True, "writeautomaticsub": subs.get("auto", True), "subtitleslangs": langs,
        "subtitlesformat": "srt/vtt/best" if (subs.get("format") or "srt") == "srt" else f"{subs.get('format')}/vtt/best",
        "sleep_interval_subtitles": 2,
    })
    sfmt = subs.get("format") or "srt"
    if sfmt in ("srt", "vtt", "ass", "lrc") and tools.find("ffmpeg"):
        opts["postprocessors"] = [{"key": "FFmpegSubtitlesConvertor", "format": sfmt, "when": "before_dl"}]
    last = None
    for wait in (0, 8, 25, 60):
        if job.cancel_flag:
            raise Cancelled()
        if wait:
            job.stage = f"Subtitles busy - retrying in {wait}s"
            job.publish(force=True)
            time.sleep(wait)
        before = _snapshot(str(folder / name))
        try:
            with yt.YoutubeDL(opts) as ydl:
                ydl.download([job.url])
            files = [f for f in _collect(str(folder / name), before) if library.kind_of(f) == "subtitle"]
            return files
        except Exception as e:
            last = e
            if "429" not in str(e) and "Too Many" not in str(e):
                break
    raise RuntimeError(clean_error(last) if last else "subtitles failed")


# ---------------------------------------------------------------- running a job

def run_job(job: Job):
    yt = ytdlp()
    base = None
    before = {}
    staging = OUTBOX / job.id
    try:
        subs = _want_subs(job)
        needs_ffmpeg = job.mode in ("video", "audio") or bool(subs)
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
        staging.mkdir(parents=True, exist_ok=True)
        job.status = "running"
        job.stage = "Fetching info"
        job.publish(force=True)

        with_subs = bool(subs)
        sub_langs, info, result = [], {}, None
        for attempt in range(3):
            opts = build_opts(job, staging, with_subs=with_subs)
            try:
                with yt.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(job.url, download=False)
                    if info.get("_type") == "playlist" and info.get("entries"):
                        info = next(e for e in info["entries"] if e)
                    job.title = info.get("title") or job.title
                    job.thumbnail = job.thumbnail or info.get("thumbnail") or ""
                    if job.mode in ("video", "audio"):
                        job.parts = max(1, len(info.get("requested_formats") or [None]))
                    if with_subs:
                        sub_langs, missing = pick_sub_langs(info, subs["langs"], subs.get("auto", True))
                        if missing and not any(w.startswith("No subtitles in") for w in job.warnings):
                            job.warnings.append(f"No subtitles in {', '.join(missing)} for this video. "
                                                f"Available: {available_sub_names(info)}")
                        if not sub_langs:
                            if job.mode == "subtitles":
                                raise RuntimeError(f"This video has no subtitles in {', '.join(subs['langs'])}. "
                                                   f"Available: {available_sub_names(info)}")
                            with_subs = False
                            continue  # download again without any subtitle steps
                        ydl.params["subtitleslangs"] = sub_langs
                    job.publish(force=True)
                    base = str(Path(ydl.prepare_filename(info)).with_suffix(""))
                    job._base = base
                    before = _snapshot(base)
                    result = ydl.process_ie_result(ydl.sanitize_info(info), download=True)
                    if result:
                        base = str(Path(ydl.prepare_filename(result)).with_suffix(""))
                break
            except Cancelled:
                raise
            except Exception as e:
                if job.cancel_flag:
                    raise Cancelled()
                if with_subs and _is_sub_error(e) and job.mode != "subtitles":
                    # subtitles failed (often "429 Too Many Requests"): get the media first,
                    # subtitles in a separate, patient pass afterwards
                    log.info("Subtitle step failed (%s) - continuing without, retrying subs later", e)
                    with_subs = False
                    job._sub_retry = True
                    job._finished_parts = 0
                    continue
                if "403" in str(e) and attempt == 0:
                    log.info("Got 403, retrying %s with fresh links", job.url)
                    job._finished_parts = 0
                    job.stage = "Retrying"
                    job.publish(force=True)
                    time.sleep(2)
                    continue
                if job.mode == "subtitles" and ("429" in str(e) or "Too Many" in str(e)):
                    _subs_pass(job, staging, sub_langs or subs["langs"], subs)
                    break
                raise
        files = _collect(base, before) if base else []

        # subtitles that failed the first time: separate pass with retries
        if getattr(job, "_sub_retry", False) and sub_langs:
            try:
                got = _subs_pass(job, staging, sub_langs, subs)
                if subs.get("embed") and job.mode == "video":
                    media = next((f for f in files if library.kind_of(f) == "video"), None)
                    if media and _embed_subs(media, got) and not subs.get("save"):
                        for g in got:
                            g.unlink(missing_ok=True)
                        got = []
                files += [g for g in got if g not in files]
            except Cancelled:
                raise
            except Exception as e:
                job.warnings.append("Subtitles skipped: YouTube is limiting subtitle downloads right now "
                                    f"({str(e)[:120]}). Try again in a few minutes.")
            files = _collect(base, before)

        wanted = {"video": ("video",), "audio": ("audio",), "subtitles": ("subtitle",), "thumbnail": ("image",)}[job.mode]
        prefer = {"video": job.options.get("container") or "mp4", "audio": job.options.get("audio_format") or "",
                  "subtitles": (job.options.get("subtitles") or {}).get("format") or "",
                  "thumbnail": (job.options.get("thumbnail_opts") or {}).get("format") or ""}[job.mode]
        files.sort(key=lambda f: f.suffix.lower().lstrip(".") != prefer)
        main = next((f for f in files if library.kind_of(f) in wanted), None)
        if job.mode == "video" and not main:
            main = next((f for f in files if library.kind_of(f) == "audio"), None)
        if not main:
            raise RuntimeError("Nothing was downloaded" + (" (no subtitles in that language?)" if job.mode == "subtitles" else ""))
        if job.mode == "video" and not job.options.get("include_audio", True):
            _strip_audio(main)
        extras = [f for f in files if f != main]
        job.info_meta = {"title": job.title, "url": job.url, "uploader": info.get("uploader") or info.get("channel"),
                         "duration": info.get("duration"), "thumbnail": info.get("thumbnail"),
                         "playlist": job.options.get("playlist_title") or ""}
        _deliver(job, main, extras)
        job.status, job.progress = "done", 100.0
        job.stage = "Completed"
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
    if job.status != "done" or not job.outputs:
        shutil.rmtree(staging, ignore_errors=True)
    job.publish(force=True)
    manager.batch_update(job.batch_id)


def _deliver(job: Job, main: Path, extras: list):
    """Send the finished files to every destination the user picked."""
    files = [main] + extras
    dests = list(job.destinations)
    if "drive" in dests:
        try:
            _to_drive(job, files)
        except Cancelled:
            raise
        except Exception as e:
            log.error("Drive upload failed: %s", e)
            job.drive = {"status": "error", "progress": 0, "links": [], "error": str(e)[:300]}
            if dests == ["drive"]:
                dests.append("library")  # don't lose the file
                job.warnings.append("Google Drive upload failed, so the file was kept in the library on the PC: "
                                    + str(e)[:150])
            else:
                job.warnings.append("Google Drive upload failed: " + str(e)[:150])
    if "library" in dests:
        folder = _library_folder(job)
        placed = []
        for f in files:
            dest = folder / f.name
            if "device" in dests:
                shutil.copy2(f, dest)
            else:
                shutil.move(str(f), str(dest))
            placed.append(dest)
        item = library.add(placed[0], placed[1:], job.info_meta)
        job.library_id = item["id"]
    if "device" in dests:
        job.outputs = [{"index": i, "name": f.name, "size": f.stat().st_size, "kind": library.kind_of(f),
                        "path": str(f)} for i, f in enumerate(files) if f.exists()]


def _to_drive(job: Job, files: list):
    from . import gdrive
    if not gdrive.is_connected():
        raise RuntimeError("Google Drive is not connected (Settings → Google Drive)")
    folder = manager.batch_drive_folder(job.batch_id, job)
    total = sum(f.stat().st_size for f in files) or 1
    done_before = 0
    job.drive = {"status": "uploading", "progress": 0, "links": [], "error": "", "folder": folder["link"]}
    job.status, job.stage = "processing", "Uploading to Google Drive"
    job.publish(force=True)
    for f in files:
        def prog(sent, size, base=done_before):
            if job.cancel_flag:
                raise Cancelled()
            job.drive["progress"] = round((base + sent) * 100 / total, 1)
            job.stage = f"Uploading to Google Drive {job.drive['progress']:.0f}%"
            job.publish()
        res = gdrive.upload_path(f, folder["id"], prog)
        job.drive["links"].append({"name": f.name, "link": res["link"]})
        done_before += f.stat().st_size
    job.drive.update(status="done", progress=100)


def keep_in_library(job: Job) -> dict:
    """Copy a 'this device' download into the library on the PC."""
    if not job.outputs:
        raise RuntimeError("Nothing to keep")
    folder = _library_folder(job)
    placed = []
    for o in job.outputs:
        src = Path(o["path"])
        if src.exists():
            dest = folder / src.name
            shutil.copy2(src, dest)
            placed.append(dest)
    if not placed:
        raise RuntimeError("The file is gone (it was already cleaned up)")
    item = library.add(placed[0], placed[1:], job.info_meta or {"title": job.title, "url": job.url})
    if "library" not in job.destinations:
        job.destinations.append("library")
    job.library_id = item["id"]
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


# ---------------------------------------------------------------- batches

def batch_name(playlist_title: str, device_name: str, count: int) -> str:
    """Folder name for a batch: the playlist's name, or today's date (+ the device)."""
    if playlist_title:
        return safe_name(playlist_title)
    day = time.strftime("%Y-%m-%d")
    dev = f" - {safe_name(device_name, 40)}" if device_name else ""
    return f"YouDown {day}{dev}"


class Manager:
    def __init__(self):
        self.jobs: dict = {}
        self.batches: dict = {}
        self.lock = threading.RLock()
        self.ytdlp_lock = threading.RLock()
        self.running = 0

    def busy(self) -> bool:
        return self.running > 0

    # batches ------------------------------------------------------------
    def new_batch(self, name: str, device_id: str, destinations: list) -> dict:
        b = {"id": secrets.token_urlsafe(6), "name": name, "created": time.time(), "device_id": device_id,
             "destinations": destinations, "job_ids": [],
             "drive": {"status": "", "link": "", "error": ""}}
        with self.lock:
            self.batches[b["id"]] = b
        return b

    def batch_public(self, b: dict) -> dict:
        js = [self.jobs[j] for j in b["job_ids"] if j in self.jobs]
        finished = [j for j in js if j.status in ("done", "error", "cancelled")]
        return {k: b[k] for k in ("id", "name", "created", "device_id", "destinations", "drive")} | {
            "total": len(js), "done": sum(j.status == "done" for j in js),
            "failed": sum(j.status in ("error", "cancelled") for j in js),
            "finished": bool(js) and len(finished) == len(js),
            "files": sum(len(j.outputs) for j in js), "job_ids": [j.id for j in js]}

    def batch_update(self, batch_id: str):
        b = self.batches.get(batch_id)
        if b:
            events.publish("batch", self.batch_public(b))

    def batch_drive_folder(self, batch_id: str, job: Job) -> dict:
        """The public Drive folder of a batch (created on first use)."""
        from . import gdrive
        b = self.batches.get(batch_id) or {"name": batch_name(job.options.get("playlist_title"), "", 1),
                                            "drive": {}}
        with self.lock:
            if b["drive"].get("id"):
                return {"id": b["drive"]["id"], "link": b["drive"]["link"]}
            try:
                root = gdrive.ensure_folder(settings.get("gdrive_folder") or "YouDown")
                f = gdrive.ensure_folder(b["name"], root["id"], public=True)
                b["drive"] = {"status": "ready", "id": f["id"], "link": f["link"], "error": ""}
            except Exception as e:
                b["drive"] = {"status": "error", "link": "", "error": str(e)[:200]}
                raise
        if batch_id:
            self.batch_update(batch_id)
        return f

    def batch_files(self, batch_id: str) -> list:
        b = self.batches.get(batch_id)
        out = []
        for jid in (b or {}).get("job_ids", []):
            j = self.jobs.get(jid)
            if j:
                for o in j.outputs:
                    out.append((j, o))
        return out

    def list_batches(self):
        with self.lock:
            bs = sorted(self.batches.values(), key=lambda b: -b["created"])[:30]
            return [self.batch_public(b) for b in bs]

    # jobs ---------------------------------------------------------------
    def add(self, url: str, options: dict) -> Job:
        job = Job(url, options)
        with self.lock:
            self.jobs[job.id] = job
            b = self.batches.get(job.batch_id)
            if b:
                b["job_ids"].append(job.id)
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
            self.batch_update(job.batch_id)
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
        if job:
            self.batch_update(job.batch_id)

    def clear_finished(self):
        with self.lock:
            for jid, j in list(self.jobs.items()):
                if j.status in ("done", "error", "cancelled"):
                    self.jobs.pop(jid)
                    shutil.rmtree(OUTBOX / jid, ignore_errors=True)
                    events.publish("job_removed", {"id": jid})
            for bid, b in list(self.batches.items()):
                if not any(j in self.jobs for j in b["job_ids"]):
                    self.batches.pop(bid)
                    events.publish("batch_removed", {"id": bid})

    def list(self):
        with self.lock:
            return [j.public() for j in sorted(self.jobs.values(), key=lambda j: -j.created)]


manager = Manager()
