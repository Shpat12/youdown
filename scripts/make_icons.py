"""Generates the app icons (PNG for the web/PWA, ICO for Windows)."""
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "youdown" / "web" / "icons"
OUT.mkdir(parents=True, exist_ok=True)


def gradient(size):
    a, b = (139, 92, 246), (236, 72, 153)
    img = Image.new("RGBA", (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * size - 2)
            px[x, y] = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3)) + (255,)
    return img


def make(size, maskable=False):
    s = size * 4  # supersample
    bg = gradient(s)
    mask = Image.new("L", (s, s), 0)
    d = ImageDraw.Draw(mask)
    if maskable:
        d.rectangle([0, 0, s, s], fill=255)
    else:
        d.rounded_rectangle([0, 0, s - 1, s - 1], radius=int(s * 0.23), fill=255)
    icon = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    icon.paste(bg, (0, 0), mask)
    d = ImageDraw.Draw(icon)
    pad = 0.18 if maskable else 0.0
    def P(x, y):
        k = 1 - 2 * pad
        return (s * (pad + x * k), s * (pad + y * k))
    w = int(s * 0.085 * (1 - 2 * pad))
    # arrow shaft
    d.line([P(0.5, 0.22), P(0.5, 0.60)], fill="white", width=w)
    # arrow head
    d.line([P(0.32, 0.44), P(0.5, 0.62), P(0.68, 0.44)], fill="white", width=w, joint="curve")
    for pt in (P(0.32, 0.44), P(0.68, 0.44), P(0.5, 0.22)):
        r = w / 2
        d.ellipse([pt[0] - r, pt[1] - r, pt[0] + r, pt[1] + r], fill="white")
    # tray
    d.line([P(0.24, 0.76), P(0.76, 0.76)], fill="white", width=w)
    for pt in (P(0.24, 0.76), P(0.76, 0.76)):
        r = w / 2
        d.ellipse([pt[0] - r, pt[1] - r, pt[0] + r, pt[1] + r], fill="white")
    return icon.resize((size, size), Image.LANCZOS)


for sz in (32, 180, 192, 256, 512):
    make(sz).save(OUT / f"icon-{sz}.png")
make(512, maskable=True).save(OUT / "maskable-512.png")
make(256).save(OUT / "youdown.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("icons written to", OUT)
