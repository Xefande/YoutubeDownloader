"""Publisher-only Windows sign-in rehearsal. Never modifies the installed downloader."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from yt_downloader import app_paths, google_channel
from yt_downloader.contracts import AppError


def prepare(home, client):
    from yt_downloader.account_service import AccountService
    service = AccountService(home)
    store = service.store
    previous = app_paths.DEFAULT_CONFIG_PATH
    try:
        app_paths.DEFAULT_CONFIG_PATH = home / "no-legacy-config.json"
        store.execute("create_profile", dict(name="test", revision=store.execute("profiles", {})["revision"]))
    finally:
        app_paths.DEFAULT_CONFIG_PATH = previous
    service.configure_google(client)
    return service


def run(client):
    import tkinter as tk
    from yt_downloader.browser_windows import BrowserWindows
    from yt_downloader.channel_ui import ChannelPanel
    from yt_downloader.ui_theme import COLORS, configure_styles, enable_dark_title_bar

    with tempfile.TemporaryDirectory(prefix="ytd-signin-") as name:
        service = prepare(Path(name), client)
        window = tk.Tk()
        window.withdraw()
        window.browser_windows = BrowserWindows()
        try:
            window.title("YouTube Downloader  ·  Temporary sign-in test")
            window.configure(bg=COLORS["bg"])
            configure_styles(window)
            enable_dark_title_bar(window)
            window.browser_windows.start()
            panel = ChannelPanel(window, service, "test", None)
            panel.configure(padding=18)
            panel.pack(fill="both", expand=True, padx=10, pady=10)
            window.geometry("570x260")
            window.minsize(480, 250)
            window.bind("<Escape>", lambda _: window.quit())
            window.protocol("WM_DELETE_WINDOW", window.quit)
            window.deiconify()
            window.mainloop()
        finally:
            window.browser_windows.close()
            window.destroy()


def main(args=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("desktop_client", type=Path, help="Local Google Desktop app JSON outside this checkout")
    parser.add_argument("--check", action="store_true", help="Validate the client file without starting the app")
    options = parser.parse_args(args)
    try:
        path = options.desktop_client.absolute()
        if path.is_relative_to(ROOT) or ".." in path.parts or sys.platform != "win32":
            raise AppError("INVALID_REQUEST")
        client = google_channel.read_client(path)
    except (AppError, OSError, ValueError):
        print("Use a trusted Google Desktop app JSON outside the checkout on Windows.", file=sys.stderr)
        return 2
    if options.check:
        print("Desktop client format OK. No sign-in attempted.")
        return 0
    try:
        run(client)
    except Exception:
        print("Could not complete the temporary desktop test. Check the local app installation.", file=sys.stderr)
        return 1
    print("Test window closed. Temporary local profile removed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
