"""Profile and account regressions using disposable state and no online requests."""
import gc
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yt_downloader import app_paths
from yt_downloader.account_service import AccountService
from yt_downloader.contracts import AppError
from yt_downloader.profile_store import BUILT_IN, ProfileStore
from yt_downloader.ui import App


class ProfileAudit(unittest.TestCase):
    def setUp(self):
        self.addCleanup(gc.collect)
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.legacy = self.home / "legacy.json"
        self.enterContext(patch.object(app_paths, "DEFAULT_CONFIG_PATH", self.legacy))
        self.enterContext(patch.object(app_paths, "APP_DIR", self.home))
        self.store = ProfileStore(self.home)
        self.rev = self.store.execute("create_profile", dict(
            name="studio", revision=self.store.read()[1]))["revision"]
        self.service = AccountService(self.home)

    def hidden_app(self):
        import tkinter as tk

        self.enterContext(patch.object(App, "deiconify", autospec=True))
        self.enterContext(patch("tkinter.messagebox._show", side_effect=AssertionError))
        try:
            app = App(hidden=True, config_path=self.legacy)
        except tk.TclError as exc:
            if "display" in str(exc).lower():
                self.skipTest("Tk display required")
            raise
        self.addCleanup(app.destroy)
        return app

    def test_saving_linked_profile_keeps_explicit_guest_until_switch(self):
        app = self.hidden_app()
        linked = dict(can_use=True, account_revision="c" + "1" * 32)
        with patch.object(app.service.accounts, "details", return_value=linked):
            self.assertTrue(app.load_profile("studio"))
            self.assertTrue(app.access()["require_account"])
            app.use_account.set(False)
            app.toggle_account()
            app.var_quality.set("720p max")
            self.assertTrue(app._save_config_from_ui())
            self.assertEqual(app.access(), dict(profile="studio", guest=True))
            self.assertEqual(app.identity.get(), "Guest")
            self.assertTrue(app.load_profile("default"))
            self.assertEqual(app.access(), dict(profile="default", guest=True))
            self.assertTrue(app.load_profile("studio"))
            self.assertTrue(app.access()["require_account"])

    def test_gui_preserves_and_edits_unpinned_automation_selections(self):
        import tkinter as tk
        from tkinter import ttk

        before = self.store.read()[0]["profiles"]["default"]
        settings = dict(audio_lang="ja", subtitles=["pt-BR", "en"])
        self.store.execute("save_profile", dict(name="studio", revision=self.rev, settings=settings))
        app = self.hidden_app()
        self.assertTrue(app.load_profile("studio"))
        self.assertTrue(app._save_config_from_ui())
        saved = self.store.read()[0]["profiles"]["studio"]
        self.assertEqual(saved["extra_languages"], [])
        self.assertEqual(saved["settings"]["audio_lang"], "ja")
        self.assertEqual(saved["settings"]["subtitles"], ["pt-BR", "en"])

        def children(widget):
            for child in widget.winfo_children():
                yield child
                yield from children(child)

        panel = tk.Toplevel(app)
        panel.withdraw()
        with patch("yt_downloader.media_ui.window", return_value=panel), patch.object(panel, "grab_set"):
            app.media_panel()
            next(w for w in children(panel) if isinstance(w, ttk.Button) and w["text"] == "Subtitles").invoke()
            choices = next(w for w in children(panel) if isinstance(w, tk.Listbox))
            self.assertTrue(any("pt-BR" in row for row in choices.get(0, "end")))
        panel.destroy()
        app.probe_tracks = {"audio_track_ids": ["a1"], "subtitle_track_ids": ["s1"]}
        app.sub_lang_vars["pt-BR"].set(False)
        self.assertEqual(app.probe_tracks, {"audio_track_ids": ["a1"]})
        app.audio_changed()
        app.var_audio_track.set("Hungarian")
        self.assertTrue(app._save_config_from_ui())
        profiles = self.store.read()[0]["profiles"]
        self.assertEqual(profiles["studio"]["settings"]["audio_lang"], "hu")
        self.assertEqual(profiles["studio"]["settings"]["subtitles"], ["en"])
        self.assertEqual(profiles["studio"]["remembered_subtitles"], ["en"])
        self.assertEqual(profiles["default"], before)
        self.assertEqual(set(app.sub_lang_vars), set(BUILT_IN))

    def connect(self, revision):
        args = dict(profile="studio", account_revision=revision, idempotency_key="audit")
        return self.service.execute("account_connect", args, dict(channel="cli"))

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI required")
    def test_status_skips_unchanged_writes_but_persists_expiry_and_approval(self):
        vault = self.service.vault
        initial = self.service.details("studio")
        request = self.connect(initial["account_revision"])
        request_id = request["request_id"]
        instance = self.store.resolve(dict(profile="studio"))[1]
        with patch.object(vault, "write", wraps=vault.write) as write:
            self.assertEqual(self.service.details("studio", request_id)["request_state"], "pending")
            self.assertEqual(self.connect(initial["account_revision"]), request)
            write.assert_not_called()
            fixture = self.home / "synthetic.txt"
            fixture.write_text("# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tLOGIN_INFO\tsynthetic\n.youtube.com\tTRUE\t/\tTRUE\t0\tSAPISID\tsynthetic\n.youtube.com\tTRUE\t/\tTRUE\t0\tTEST_ONLY\tfake\n", "ascii")
            linked = self.service.approve("studio", request_id, fixture, cli=True)
            self.assertEqual(write.call_count, 1)
            self.assertEqual(vault.read()[instance]["revision"], linked["account_revision"])
            self.assertTrue(self.service.details("studio")["can_use"])
            self.assertEqual(write.call_count, 1)
            self.service.execute("account_renew", dict(profile="studio", account_revision=linked["account_revision"],
                                 idempotency_key="renew"), dict(channel="cli"))
            expiry = vault.read()[instance]["requests"][-1]["expiry"]
            with patch("yt_downloader.account_service.time.time", return_value=expiry):
                self.assertTrue(self.service.details("studio")["can_use"])
            self.assertEqual(vault.read()[instance]["requests"][-1]["state"], "expired")
            self.assertEqual(write.call_count, 3)

    @unittest.skipUnless(os.name == "nt", "Windows file sharing required")
    def test_vault_open_reader_retries_and_persistent_lock_preserves_old_state(self):
        path = self.service.vault.path
        revision = self.service.details("studio")["account_revision"]
        before = path.read_bytes()
        with path.open("rb"), self.assertRaises(AppError) as error:
            self.connect(revision)
        self.assertEqual(error.exception.code, "OUTPUT_ERROR")
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(list(path.parent.iterdir()), [path])
        with path.open("rb") as reader, patch("yt_downloader.profile_store.time.sleep",
                                            side_effect=lambda delay: reader.close()) as wait:
            self.assertEqual(self.connect(revision)["request_state"], "pending")
            self.assertTrue(wait.called)
        self.assertEqual(self.service.details("studio")["request_state"], "pending")
