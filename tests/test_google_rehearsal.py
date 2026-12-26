"""Publisher rehearsal is local, isolated and never triggers consent itself."""
import contextlib
import gc
import io
import json
import os
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from scripts import try_google_signin as rehearsal
from yt_downloader import app_paths


@unittest.skipUnless(os.name == "nt", "Windows DPAPI required")
class GoogleRehearsal(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app_paths, "DEFAULT_CONFIG_PATH", self.home / "missing"))
        self.guard = self.enterContext(patch("yt_downloader.google_channel.connect"))
        self.addCleanup(self.guard.assert_not_called)
        self.path = self.home / "example-private.json"
        client = dict(client_id="synthetic.apps.googleusercontent.com", client_secret="private-fixture",
                      auth_uri="https://accounts.google.com/o/oauth2/auth",
                      token_uri="https://oauth2.googleapis.com/token")
        self.path.write_text(json.dumps({"installed": client}), encoding="utf-8")

    def command(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            result = rehearsal.main([str(self.path), *args])
        for private in (self.path.name, "private-fixture", "synthetic.apps.googleusercontent.com"):
            self.assertNotIn(private, out.getvalue() + err.getvalue())
        return result

    def test_validation_never_launches_or_reveals_input(self):
        with patch.object(rehearsal, "run") as run:
            self.assertEqual(self.command("--check"), 0)
            with patch.object(rehearsal, "ROOT", self.home):
                self.assertEqual(self.command(), 2)
            self.path.write_text("{}", encoding="utf-8")
            self.assertEqual(self.command(), 2)
            run.assert_not_called()

    def test_rehearsal_cleans_up_without_configuring_installed_user(self):
        self.addCleanup(gc.collect)
        app_paths.DEFAULT_CONFIG_PATH.write_text("invalid legacy config", encoding="utf-8")
        homes = []
        visible = []
        def check(window):
            window.update()
            panel, = window.winfo_children()
            homes.append(panel.service.store.home)
            visible.append(panel.configured and window.winfo_ismapped() and panel.profile == "test"
                           and panel.token is None and homes[0].is_dir())
        with patch.object(tk.Tk, "deiconify", lambda w: (w.attributes("-alpha", 0), w.wm_deiconify())), \
                patch.object(tk.Tk, "mainloop", check), patch.dict(os.environ, YTDOWNLOADER_HOME=str(self.home)):
            self.assertEqual(self.command(), 0)
        self.assertEqual(visible, [True])
        self.assertFalse(homes[0].exists())
        self.assertEqual(set(self.home.iterdir()), {self.path, self.home / "missing"})
