# YouDown

A modern downloader for **videos, music, subtitles and whole playlists** — in any quality — that you install like a normal app. No Python, no ffmpeg, nothing else to set up. Use it on your PC, from your phone on the same Wi-Fi, or from anywhere over the internet.

Built on [yt-dlp](https://github.com/yt-dlp/yt-dlp), which YouDown **keeps up to date by itself**.

## Features

| | |
|---|---|
| 🎬 **Any video quality** | 144p → 4K/8K, HDR, 60 fps. MP4, MKV or WEBM. H.264 / VP9 / AV1. Or pick an exact format from the full list. |
| 🧩 **You choose what's inside** | Video, audio track (on/off), subtitles (embedded and/or separate `.srt`/`.vtt` files, any language incl. auto-generated & translated), thumbnail (embedded as cover and/or saved as an image), metadata & chapters. |
| 🎵 **Music** | MP3, M4A, OPUS, FLAC, WAV or the original stream, 128–320 kbps, cover art and tags. |
| 💬 **Subtitles only / thumbnail only** | Grab just the subtitles (SRT, VTT, ASS) or just the thumbnail (JPG, PNG, WEBP). |
| 📃 **Playlists & search** | Load a playlist, select all or some videos, download them with one setting. Type words instead of a link to search. |
| 📚 **Bulk** | Paste many links, playlists and song names at once (mixed, one per line) — everything is merged into one list to download. |
| 📲 **Save anywhere — or several places at once** | *This device* (default: straight to the phone/PC that asked), *Library on the PC*, and/or *Google Drive*. |
| 📁 **Folders** | Playlists and bulk downloads arrive as a real folder named after the playlist (or the date) on desktop Chrome/Edge; where a browser can't create folders you choose one ZIP or the files one by one. |
| ☁️ **Google Drive folders** | Each batch goes into its own public Drive folder (playlist name or date + device) and you get a share link to pass on. |
| 🔄 **Auto-updating engine** | yt-dlp and its YouTube helper are checked every few hours and hot-swapped while the app runs — no reinstall. The app itself notifies you about new releases and updates in one click on Windows. |
| 🧰 **Zero setup** | FFmpeg, Deno (needed for YouTube) and Cloudflare Tunnel are downloaded automatically when needed. |
| 📱 **Phone & other PCs** | Built-in server. Scan the QR code on the *Devices* page with your phone. PIN protected. Installable as an app (PWA). |
| 🌍 **From anywhere** | One switch gives you a secure `https://….trycloudflare.com` address that works from mobile data or any network — no router setup. Always PIN protected. |
| 📤 **Share** | Play downloads in the browser, save them to the phone, *Send to device* (pops up on your other device instantly), native share sheet, or upload to **Google Drive**. |
| ✨ **Modern UI** | Responsive design for desktop and phone, dark & light themes, live progress. |

## Install

Download from the [Releases](https://github.com/shpat12/youdown/releases) page:

- **Windows:** `YouDown-Setup.exe` (installer, no admin needed) or `YouDown.exe` (portable)
- **Linux:** `YouDown-Linux`

Start it — the browser opens automatically and a tray icon appears (right-click it to open the UI, show the phone address, or quit). Windows may ask whether YouDown may use the network: allow it on private networks so your phone can connect.

## Android app

`YouDown-Android.apk` is YouDown running entirely on the phone, with no PC needed. It's the same engine and the same screens:

- Downloads are saved to **Download/YouDown** (playlists get their own folder).
- **Share** a link from the YouTube app (or any app) to YouDown, or pick *Open with YouDown*.
- Downloads continue in the background, with a notification you can *Quit* from.
- yt-dlp updates itself on the phone too; FFmpeg (with MP3/Opus) and QuickJS (the YouTube helper) are built in.
- Other devices on the same Wi-Fi can use the phone's YouDown just like the PC's.

Install: download the APK on the phone, open it, and allow *Install unknown apps* for your browser when Android asks.
Needs Android 7.0+ on a 64-bit (arm64) phone, which covers practically every phone from the last 7 years. iPhone isn't supported (Apple doesn't allow installing apps outside the App Store).

**Release signing (one-time, for maintainers):** Android only installs an update if it's signed with the same key as the installed app. Add two repository secrets under *Settings → Secrets and variables → Actions*: `ANDROID_KEYSTORE_B64` (the keystore, base64) and `ANDROID_KEYSTORE_PASSWORD`. Without them CI signs with a temporary test key.

## Using it from your phone

1. On the PC open **Devices** — you'll see a QR code, the address and a PIN.
2. Scan the QR code with the phone (same Wi-Fi) and enter the PIN.
3. Optional: *Add to Home Screen* to get an app icon.

Not on the same network? Turn on **From anywhere** on the Devices page and use that address (also shown as a QR code). The address changes each time it is turned on. YouDown tries a Cloudflare tunnel first and falls back to localhost.run (using the ssh client built into Windows 10/11); the address is only shown once public DNS knows it, so phones don't cache a "site can't be reached".

## Google Drive (optional, one-time setup)

Uploading uses your own free Google API key, so files go straight into *your* Drive:

1. In [Google Cloud Console](https://console.cloud.google.com/apis/library/drive.googleapis.com) create a project and enable the **Google Drive API**.
2. *APIs & Services → OAuth consent screen*: choose **External**, enter an app name, add your Gmail as a **test user**.
3. *Credentials → Create credentials → OAuth client ID*, type **Desktop app**, and download the JSON file.
4. In YouDown **Settings → Google Drive** press **Import JSON file**, then **Connect** on the PC. A Google tab opens; approve and you're done.

(If you'd rather connect from a phone, create a **TVs and Limited Input devices** client instead: YouDown then shows a code to enter at google.com/device.)

YouDown only asks for access to files it creates (`drive.file` scope). On a phone you can also just use **Share** and pick the Drive app.

## Where things are stored

| What | Windows | macOS | Linux |
|---|---|---|---|
| Downloads (changeable) | `Downloads\YouDown\{Videos,Music,Subtitles,Thumbnails}` | same | same |
| Settings, updated yt-dlp, ffmpeg, logs | `%LOCALAPPDATA%\YouDown` | `~/Library/Application Support/YouDown` | `~/.local/share/youdown` |

## Running from source

```bash
pip install -r requirements.txt
python run.py            # options: --port 8765 --no-browser --no-tray --host 0.0.0.0
```

## Building the executable

```bash
pip install -r requirements.txt pyinstaller
python scripts/build.py
```

The output is in `dist/`. The Windows installer is built with [Inno Setup](https://jrsoftware.org/isinfo.php): `iscc installer\youdown.iss`.
Every push builds Windows and Linux versions with GitHub Actions; publishing a GitHub release (e.g. tag `v1.0.1`) builds the files and attaches them to it — installed apps then offer it as an update. Bump `__version__` in `youdown/__init__.py` first.

### How auto-updating works

yt-dlp is not frozen inside the exe. It ships as a wheel that is unpacked to the data folder on first start. The app then polls PyPI; when a newer `yt-dlp` / `yt-dlp-ejs` is published it downloads the wheel, puts it first on `sys.path` and reloads the module as soon as no download is running. The whole Python standard library is bundled so newer yt-dlp versions keep working.

## Project layout

```
run.py                 entry point
youdown/
  main.py              startup, tray icon, single instance
  server.py            HTTP API + web UI (FastAPI)
  jobs.py              download queue on top of yt-dlp
  libs.py              yt-dlp auto-updater / hot reload
  tools.py             auto-download of ffmpeg, deno, cloudflared
  tunnel.py            internet access via Cloudflare quick tunnel
  gdrive.py            Google Drive upload (OAuth device flow)
  devices.py, auth.py  device list / send-to-device, PIN login
  library.py           index of downloaded files
  web/                 the responsive web app (vanilla JS, no build step)
scripts/build.py       PyInstaller build
installer/youdown.iss  Windows installer
```

## Legal

Only download content you have the right to download. Respect copyright and the terms of service of the sites you use.
