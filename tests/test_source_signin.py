"""Synthetic source GUI sign-in configuration, isolated from the installed profile."""
import json
import gc
import os
from pathlib import Path
import sys
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from yt_downloader import app_paths, google_channel
from yt_downloader.account_ui import AccountPanel
from yt_downloader.account_service import AccountService
from yt_downloader.channel_ui import ChannelPanel
from yt_downloader.contracts import AppError
from yt_downloader.ui_theme import configure_styles
from yt_downloader.ui import App


@unittest.skipUnless(os.name == "nt", "Windows source GUI")
class SourceSignin(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        home = root / "profile"
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(root), YTDOWNLOADER_HOME=str(home)))
        self.enterContext(patch.object(app_paths, "DEFAULT_CONFIG_PATH", root / "missing"))
        self.enterContext(patch.object(sys, "frozen", False, create=True))
        self.enterContext(patch.object(google_channel, "publisher_client", return_value=None))
        connect = self.enterContext(patch.object(google_channel, "connect"))
        self.addCleanup(connect.assert_not_called)
        self.path = root / "Xefande" / "YTDownloader-Publisher" / "desktop.json"
        self.path.parent.mkdir(parents=True)
        self.write_client("source")
        self.service = AccountService(home)
        store = self.service.store
        store.execute("create_profile", dict(name="test", revision=store.execute("profiles", {})["revision"]))

    def write_client(self, name):
        client = dict(client_id=name + ".apps.googleusercontent.com", client_secret="private-fixture",
                      auth_uri="https://accounts.google.com/o/oauth2/auth",
                      token_uri="https://oauth2.googleapis.com/token")
        self.path.write_text(json.dumps({"installed": client}), encoding="utf-8")

    def test_isolated_profile_requires_opt_in(self):
        with patch.object(google_channel, "read_client") as read:
            self.assertIsNone(self.service.google_client())
            read.assert_not_called()

    def test_interactive_source_window_with_new_profile_finds_client_without_setup(self):
        # Exercise the actual App constructor and Settings pane. Keep Tk invisible
        # without taking the intentionally client-free background test path.
        from yt_downloader.package_smoke import children
        self.addCleanup(gc.collect)
        with (patch.object(App, "deiconify", lambda app: app.attributes("-alpha", 0)),
              patch("yt_downloader.browser_windows.BrowserWindows.start"),
              patch("yt_downloader.channel_ui.open_google", side_effect=AssertionError("browser"))):
            app = App(config_path=self.service.store.home / "missing.json")
            try:
                app.store.execute("create_profile", {"name": "another", "revision": app.revision})
                self.assertTrue(app.load_profile("another"))
                self.assertIn("Isolated", app.lbl_version.cget("text"))
                dialog = app.settings_window("YouTube")
                panel, = [w.channel_panel for w in children(dialog) if isinstance(w, AccountPanel)]
                self.assertTrue(panel.configured)
                self.assertIn("Continue with Google", [w.cget("text") for w in panel.row.winfo_children()])
                self.assertNotIn("_google_desktop", app.service.accounts.vault.read())
                self.assertFalse(app.use_account.get())
            finally:
                app.destroy()

    def test_source_panel_offers_signin_without_persisting_client(self):
        self.service.allow_source_client = True
        window = tk.Tk()
        window.withdraw()
        self.addCleanup(window.destroy)
        configure_styles(window)
        panel = ChannelPanel(window, self.service, "test", None)
        self.assertTrue(panel.configured)
        self.assertIn("Continue with Google", [w.cget("text") for w in panel.row.winfo_children()])
        self.assertIsNone(panel.token)
        self.assertEqual(self.service.google_client().client_id, "source.apps.googleusercontent.com")
        self.assertNotIn("_google_desktop", self.service.vault.read())

    def test_saved_client_takes_priority(self):
        self.write_client("saved")
        saved = google_channel.read_client(self.path)
        self.service.configure_google(saved)
        self.write_client("source")
        self.service.allow_source_client = True
        with patch.object(google_channel, "read_client") as read:
            self.assertEqual(self.service.google_client(), saved)
            read.assert_not_called()

    def test_frozen_without_embedded_client_never_reads_source(self):
        self.service.allow_source_client = True
        with patch.object(sys, "frozen", True), patch.object(google_channel, "read_client") as read:
            self.assertIsNone(self.service.google_client())
            read.assert_not_called()

    def test_missing_and_invalid_source_fail_safely(self):
        self.service.allow_source_client = True
        self.path.unlink()
        self.assertIsNone(self.service.google_client())
        self.path.write_text("{}", encoding="utf-8")
        with self.assertRaises(AppError) as error:
            self.service.google_client()
        self.assertEqual(error.exception.code, "CONFIG_ERROR")
        self.assertNotIn("_google_desktop", self.service.vault.read())
