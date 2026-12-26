import gc
import os
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

from yt_downloader import app_paths
from yt_downloader.account_ui import AccountPanel
from yt_downloader.ui import App


def descendants(parent):
    for child in parent.winfo_children():
        yield child
        yield from descendants(child)


@unittest.skipUnless(os.name == "nt", "Windows DPAPI required")
class AccountSettingsSaveTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(gc.collect)
        self.addCleanup(lambda: setattr(self, "app", None))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home = self.home = Path(folder.name)
        path = home / "legacy.json"
        self.enterContext(patch.object(app_paths, "DEFAULT_CONFIG_PATH", path))
        for target in ("webbrowser.open", "tkinter.filedialog.askopenfilename", "tkinter.messagebox._show"):
            self.enterContext(patch(target, side_effect=AssertionError(target)))
        initialize = tk.Toplevel.__init__

        def hidden(dialog, master=None, **kwargs):
            initialize(dialog, master, **kwargs)
            dialog.attributes("-alpha", 0)

        self.enterContext(patch.object(tk.Toplevel, "__init__", hidden))
        self.app = App(hidden=True, config_path=path)
        self.addCleanup(self.app.destroy)
        self.app.withdraw()
        self.app.store.execute("create_profile", {"name": "studio", "revision": self.app.revision})
        self.assertTrue(self.app.load_profile("studio"))
        self.accounts = self.app.service.accounts
        self.accounts.execute("account_connect", {
            "profile": "studio", "account_revision": self.accounts.details("studio")["account_revision"],
            "idempotency_key": "test_settings",
        }, {"channel": "gui"})
        self.request = self.accounts.details("studio")["request_id"]
        self.assertTrue(self.request)

    def panel(self):
        panel, = [w for w in descendants(self.window) if isinstance(w, AccountPanel)]
        return panel

    def open_settings(self):
        self.window = self.app.settings_window("YouTube")
        return self.panel()

    def click(self, label):
        button, = [w for w in descendants(self.window)
                   if isinstance(w, ttk.Button) and w.cget("text") == label]
        button.invoke()

    def save(self):
        self.click("Save")
        self.assertFalse(self.window.winfo_exists())

    def test_pending_save_preserves_choices_without_approval(self):
        panel = self.open_settings()
        panel.flags["mcp"].set(True)
        panel.flags["cli_disconnect"].set(True)
        expected = dict(cli=False, mcp=True, cli_disconnect=True, mcp_disconnect=False)
        self.save()
        details = self.accounts.details("studio", self.request)
        self.assertEqual(details["request_state"], "pending")
        self.assertFalse(details["can_use"])
        self.assertFalse(any(details[key] for key in expected))
        self.assertEqual(details["pending_permissions"], expected)
        self.assertEqual(self.open_settings().permissions_dict(), expected)

    def test_tab_switch_preserves_pending_edits_until_discard(self):
        panel = self.open_settings()
        original = panel.permissions_dict()
        panel.flags["cli"].set(True)
        self.click("Profiles")
        self.click("YouTube")
        self.assertTrue(self.panel().flags["cli"].get())
        self.click("Discard")
        self.window = self.app.grab_current()
        self.click("YouTube")
        self.assertEqual(self.panel().permissions_dict(), original)
        self.assertEqual(self.accounts.details("studio", self.request)["request_state"], "pending")

    def test_linked_save_changes_existing_permissions(self):
        session = self.home / "test.txt"
        session.write_text("# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tLOGIN_INFO\tsynthetic\n.youtube.com\tTRUE\t/\tTRUE\t0\tSAPISID\tsynthetic\n.youtube.com\tTRUE\t/\tTRUE\t0\tTEST\tsynthetic\n", "ascii")
        self.accounts.approve("studio", self.request, session, cli=True)
        panel = self.open_settings()
        self.assertTrue(panel.flags["cli"].get())
        panel.flags["cli"].set(False)
        panel.flags["mcp"].set(True)
        panel.flags["mcp_disconnect"].set(True)
        self.save()
        expected = dict(cli=False, mcp=True, cli_disconnect=False, mcp_disconnect=True)
        details = self.accounts.details("studio")
        self.assertTrue(details["can_use"])
        self.assertEqual({key: details[key] for key in expected}, expected)
        self.assertEqual(self.open_settings().permissions_dict(), expected)
