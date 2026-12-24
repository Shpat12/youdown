"""Builds the standalone YouDown executable with PyInstaller.

    pip install -r requirements.txt pyinstaller
    python scripts/build.py

Output: dist/YouDown.exe (Windows), dist/YouDown.app (macOS) or dist/YouDown (Linux).
No Python is needed on the target machine.

yt-dlp is NOT frozen into the exe's module archive. It is shipped as a plain
wheel (bundled_libs/) that the app unpacks into its data folder on first
start, so the auto-updater can later drop in a newer wheel that takes
priority. Because a newer yt-dlp may import stdlib modules the bundled one
didn't, the whole standard library is included.
"""
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
WHEELS = BUILD / "bundled_libs"
sys.path.insert(0, str(ROOT))
from youdown import __version__  # noqa: E402

STDLIB_SKIP = {
    "tkinter", "turtle", "turtledemo", "idlelib", "test", "lib2to3", "ensurepip", "venv", "pydoc_data",
    "antigravity", "this", "__phello__", "_pyrepl", "_testcapi", "_testinternalcapi", "_testbuffer",
    "_testimportmultiple", "_testmultiphase", "_testsinglephase", "_xxtestfuzz", "_ctypes_test", "xxlimited",
    "xxlimited_35", "xxsubtype", "_tkinter", "idle", "pydoc", "msilib", "nis", "spwd", "crypt",
}
EXTRA_PACKAGES = ["websockets", "mutagen", "Cryptodome", "brotli", "requests", "urllib3", "certifi",
                  "curl_cffi", "secretstorage", "jeepney", "uvicorn", "starlette", "anyio", "pystray", "qrcode"]


def fetch_wheels():
    shutil.rmtree(WHEELS, ignore_errors=True)
    WHEELS.mkdir(parents=True)
    subprocess.check_call([sys.executable, "-m", "pip", "download", "--no-deps", "--only-binary", ":all:",
                           "-d", str(WHEELS), "yt-dlp", "yt-dlp-ejs"])
    print("Bundled wheels:", [p.name for p in WHEELS.iterdir()])


def stdlib_args():
    args = []
    for name in sorted(sys.stdlib_module_names):
        if name in STDLIB_SKIP or name.startswith("_test"):
            continue
        try:
            spec = importlib.util.find_spec(name)
        except Exception:
            continue
        if spec is None:
            continue
        if spec.submodule_search_locations:
            args += ["--collect-submodules", name]
        else:
            args += ["--hidden-import", name]
    return args


def main():
    fetch_wheels()
    sep = os.pathsep
    icon = ROOT / "youdown" / "web" / "icons" / "youdown.ico"
    args = [
        str(ROOT / "run.py"),
        "--name", "YouDown",
        "--onedir" if sys.platform == "darwin" else "--onefile",
        "--noconfirm",
        "--clean",
        "--distpath", str(ROOT / "dist"),
        "--workpath", str(BUILD / "pyinstaller"),
        "--specpath", str(BUILD),
        "--add-data", f"{ROOT / 'youdown' / 'web'}{sep}youdown/web",
        "--add-data", f"{WHEELS}{sep}youdown/bundled_libs",
        "--exclude-module", "yt_dlp",
        "--exclude-module", "yt_dlp_ejs",
        "--exclude-module", "tkinter",
        "--collect-submodules", "youdown",
    ]
    for pkg in EXTRA_PACKAGES:
        if importlib.util.find_spec(pkg) is not None:
            args += ["--collect-submodules", pkg]
    if importlib.util.find_spec("curl_cffi") is not None:
        args += ["--collect-binaries", "curl_cffi", "--collect-data", "curl_cffi"]
    if importlib.util.find_spec("certifi") is not None:
        args += ["--collect-data", "certifi"]
    if sys.platform in ("win32", "darwin"):
        args += ["--windowed"]
    if sys.platform == "win32":
        args += ["--icon", str(icon), "--version-file", str(write_version_file())]
    elif sys.platform == "darwin":
        icns = BUILD / "youdown.icns"
        png = ROOT / "youdown" / "web" / "icons" / "icon-512.png"
        try:
            from PIL import Image
            Image.open(png).save(icns)
            args += ["--icon", str(icns), "--osx-bundle-identifier", "app.youdown"]
        except Exception:
            pass
    args += stdlib_args()
    import PyInstaller.__main__
    PyInstaller.__main__.run(args)
    print(f"\nBuilt YouDown {__version__} -> {ROOT / 'dist'}")


def write_version_file() -> Path:
    v = (__version__.split(".") + ["0", "0", "0", "0"])[:4]
    nums = ", ".join(str(int("".join(c for c in x if c.isdigit()) or 0)) for x in v)
    text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({nums}), prodvers=({nums}), mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'YouDown'),
      StringStruct('FileDescription', 'YouDown - video & music downloader'),
      StringStruct('FileVersion', '{__version__}'),
      StringStruct('InternalName', 'YouDown'),
      StringStruct('OriginalFilename', 'YouDown.exe'),
      StringStruct('ProductName', 'YouDown'),
      StringStruct('ProductVersion', '{__version__}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])])
"""
    BUILD.mkdir(exist_ok=True)
    p = BUILD / "version_info.txt"
    p.write_text(text, "utf-8")
    return p


if __name__ == "__main__":
    main()
