"""Exercise the desktop gate with simulated Hello outcomes and real local DPAPI."""
import gc
import os
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

from yt_downloader import app_paths
from yt_downloader.contracts import AppError
from yt_downloader.ui import App


def buttons(parent):
    for child in parent.winfo_children():
        if isinstance(child, ttk.Button):
            yield child
        yield from buttons(child)


@unittest.skipUnless(os.name == "nt", "Windows DPAPI required")
class DesktopLockTests(unittest.TestCase):
    def setUp(self):
        self.supported = self.enterContext(patch("yt_downloader.windows_hello.supported_os", return_value=True))
        self.verify = self.enterContext(patch("yt_downloader.windows_hello.verify", return_value=None))
        self.addCleanup(gc.collect)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "missing.json"
        self.enterContext(patch.object(app_paths, "DEFAULT_CONFIG_PATH", self.path))
        for target in ("tkinter.messagebox._show", "tkinter.simpledialog.askstring",
                       "tkinter.filedialog.askopenfilename", "webbrowser.open"):
            self.enterContext(patch(target, side_effect=AssertionError(target)))
        initialize = tk.Toplevel.__init__

        def hidden(dialog, master=None, **kwargs):
            initialize(dialog, master, **kwargs)
            dialog.attributes("-alpha", 0)

        self.enterContext(patch.object(tk.Toplevel, "__init__", hidden))
        self.addCleanup(self.close)
        self.launch()
        self.app.store.execute("create_profile", dict(name="studio", revision=self.app.revision))
        self.assertTrue(self.app.load_profile("studio"))
        self.instance = self.app._profile_instance

    def close(self):
        self.app.destroy()
        self.app = None
        gc.collect()

    def launch(self):
        self.app = App(hidden=True, config_path=self.path)
        self.app.withdraw()
        self.assertEqual(self.app.profile, "default")
        self.assertEqual(self.app.service.accounts.details("default")["state"], "guest_only")

    def click(self, label):
        button, = [w for w in buttons(self.window) if w.cget("text") == label]
        button.invoke()

    def enable(self):
        self.window = self.app.settings_window("Profiles")
        self.click("Enable Windows Hello")
        self.verify.assert_called_once()
        token = self.app.service.accounts.desktop_lock("studio", self.instance)
        self.assertTrue(token)
        self.assertNotIn(token.encode(), self.app.service.accounts.vault.path.read_bytes())
        return token

    def test_older_windows_disables_lock_without_prompt(self):
        self.supported.return_value = False
        self.window = self.app.settings_window("Profiles")
        button, = [w for w in buttons(self.window) if w.cget("text") == "Enable Windows Hello"]
        self.assertTrue(button.instate(["disabled"]))
        button.invoke()
        self.verify.assert_not_called()
        self.assertIsNone(self.app.service.accounts.desktop_lock("studio", self.instance))

    def test_lock_now_cancel_and_retry(self):
        self.enable()
        self.app.txt_urls.insert("1.0", "protected-profile-test-link")
        self.click("Lock now")
        self.assertEqual(self.app.profile, "default")
        self.assertEqual(self.app.txt_urls.get("1.0", "end-1c"), "")
        with self.assertRaises(tk.TclError):
            self.app.txt_urls.edit_undo()
        self.verify.side_effect = AppError("POLICY_DENIED", "Cancelled")
        self.assertFalse(self.app.load_profile("studio"))
        self.assertEqual(self.app.profile, "default")
        self.assertFalse(self.app.use_account.get())
        self.verify.side_effect = None
        self.assertTrue(self.app.load_profile("studio"))
        self.assertEqual(self.app.profile, "studio")
        self.assertEqual(self.verify.call_count, 3)

    def test_enable_and_disable_survive_relaunch(self):
        token = self.enable()
        self.close()
        self.launch()
        self.assertEqual(self.app.service.accounts.desktop_lock("studio", self.instance), token)
        self.assertTrue(self.app.load_profile("studio"))
        self.assertEqual(self.verify.call_count, 2)
        self.window = self.app.settings_window("Profiles")
        self.click("Turn off Windows Hello")
        self.assertEqual(self.verify.call_count, 3)
        self.close()
        self.launch()
        self.assertIsNone(self.app.service.accounts.desktop_lock("studio", self.instance))
        self.assertTrue(self.app.load_profile("studio"))
        self.assertEqual(self.verify.call_count, 3)

    def test_cancelled_disable_preserves_lock(self):
        token = self.enable()
        self.verify.side_effect = AppError("POLICY_DENIED", "Cancelled")
        self.click("Turn off Windows Hello")
        self.assertEqual(self.app.service.accounts.desktop_lock("studio", self.instance), token)
        self.click("Lock now")
        self.assertFalse(self.app.load_profile("studio"))
        self.assertEqual(self.app.profile, "default")
        self.assertEqual(self.verify.call_count, 3)

    def test_default_and_copy_are_unlocked(self):
        token = self.enable()
        self.window.destroy()
        self.app.store.execute("create_profile", dict(name="copy", copy_from="studio", revision=self.app.revision))
        self.assertTrue(self.app.load_profile("copy"))
        accounts = self.app.service.accounts
        self.assertIsNone(accounts.desktop_lock("copy", self.app._profile_instance))
        self.assertEqual(accounts.desktop_lock("studio", self.instance), token)
        self.assertTrue(self.app.load_profile("default"))
        self.window = self.app.settings_window("Profiles")
        self.assertNotIn("Enable Windows Hello", [w.cget("text") for w in buttons(self.window)])
        self.assertEqual(accounts.details("default")["state"], "guest_only")
        with self.assertRaises(AppError):
            accounts.set_desktop_lock("default", self.app._profile_instance, None)
        self.verify.assert_called_once()
