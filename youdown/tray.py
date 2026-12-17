"""System tray icon (Windows / macOS / Linux desktops)."""
import webbrowser

import pystray
from PIL import Image

from . import netinfo, settings
from .paths import resource_dir


def _icon_image():
    p = resource_dir() / "web" / "icons" / "icon-256.png"
    try:
        return Image.open(p)
    except Exception:
        return Image.new("RGBA", (64, 64), (124, 58, 237, 255))


def run_tray(url, port, on_quit):
    def open_ui(icon=None, item=None):
        webbrowser.open(url)

    def open_folder(icon, item):
        from .server import _reveal
        _reveal(settings.download_dir())

    def lan_label(item):
        ips = netinfo.lan_ips()
        return f"Phone: http://{ips[0]}:{port}" if ips else "No network"

    def lan_open(icon, item):
        webbrowser.open(url + "/#/devices")

    def quit_app(icon, item):
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("Open YouDown", open_ui, default=True),
        pystray.MenuItem(lan_label, lan_open),
        pystray.MenuItem("Open downloads folder", open_folder),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", quit_app),
    )
    icon = pystray.Icon("YouDown", _icon_image(), "YouDown", menu)
    icon.run()
