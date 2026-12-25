"""First-run media choices, with only disposable profile and legacy files."""
from __future__ import annotations

import gc
import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from yt_downloader import app_paths
from yt_downloader.application import Application
from yt_downloader.config import AppConfig
from yt_downloader.contracts import AppError


TEMPLATE = Path(__file__).resolve().parents[1] / "buildcore/app/vod_downloader.config.json"


class FirstRun151(unittest.TestCase):
    def setUp(self):
        self.addCleanup(gc.collect)
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.home / TEMPLATE.name
        self.enterContext(patch.object(app_paths, "DEFAULT_CONFIG_PATH", self.config))
        self.gui = Application(dict(channel="gui", home=self.home)).profiles
        self.cli = Application(dict(channel="cli", home=self.home))
        self.mcp = Application(dict(channel="mcp", home=self.home))

    def assert_first_choices(self, options):
        self.assertEqual(options["mode"], "video")
        self.assertEqual(options["quality"], "2160p")
        self.assertEqual(options["audio_lang"], "default")
        self.assertNotIn("bitrate_kbps", options)
        self.assertEqual(options["subtitles"], ["en"])

    def test_source_and_packaged_drafts_leave_automation_and_files_untouched(self):
        self.assertEqual(json.loads(TEMPLATE.read_bytes()), asdict(AppConfig()))
        for packaged in (False, True):
            with self.subTest(packaged=packaged):
                if packaged:
                    self.config.write_bytes(TEMPLATE.read_bytes())
                for client in (self.cli, self.mcp):
                    listing = client.profiles.execute("profiles", {})
                    self.assertEqual(listing["revision"], self.gui.execute("profiles", {})["revision"])
                    self.assert_first_choices(self.gui.resolve_gui("default")[0])
                    defaults = client.execution({})["options"]
                    self.assertEqual(defaults["quality"], "best" if packaged else "1080p")
                    self.assertEqual(defaults["subtitles"], [])
                self.assertFalse(self.gui.path.exists())
                self.assertEqual(self.config.exists(), packaged)
                if packaged:
                    self.assertEqual(self.config.read_bytes(), TEMPLATE.read_bytes())

    def test_unmarked_upgrade_and_edited_template_keep_saved_choices(self):
        old = json.loads(TEMPLATE.read_bytes())
        old.pop("gui_first_run")
        edited = dict(old, quality_label="1080p max", audio_track_lang="de",
                      max_video_bitrate_kbps=5000, subs_langs=["hu"], gui_first_run=True)
        for raw, quality in ((old, "best"), (edited, "1080p")):
            with self.subTest(quality=raw["quality_label"]):
                content = json.dumps(raw).encode("utf-8-sig")
                self.config.write_bytes(content)
                options, _ = self.gui.resolve_gui("default")
                self.assertEqual(options["quality"], quality)
                self.assertEqual(options["audio_lang"], raw["audio_track_lang"])
                self.assertEqual(options.get("bitrate_kbps"), raw["max_video_bitrate_kbps"])
                self.assertEqual(options["subtitles"], [])
                self.assertEqual(self.gui.execute("profile", dict(name="default"))["remembered_subtitles"],
                                 raw["subs_langs"])
                self.assertEqual(self.config.read_bytes(), content)
                self.assertFalse(self.gui.path.exists())

    def test_creation_before_first_gui_save_and_explicit_automation_requests(self):
        self.config.write_bytes(TEMPLATE.read_bytes())
        revision = self.gui.execute("profiles", {})["revision"]
        self.gui.execute("create_profile", dict(name="work", revision=revision))
        for name in ("default", "work"):
            self.assert_first_choices(self.gui.resolve_gui(name)[0])
            for client in (self.cli, self.mcp):
                options = client.execution(dict(profile=name, quality="720p", subtitles=[]))["options"]
                self.assertEqual((options["quality"], options["subtitles"]), ("720p", []))

    def test_copy_before_first_save_matches_the_default_gui_draft(self):
        self.config.write_bytes(TEMPLATE.read_bytes())
        initial = self.gui.execute("profile", dict(name="default"))
        copied = self.gui.execute("create_profile", dict(name="copy", copy_from="default",
                                                         revision=initial["revision"]))
        self.assertEqual(copied["settings"], initial["settings"])
        self.assertEqual(copied["remembered_subtitles"], ["en"])
        self.assert_first_choices(self.gui.resolve_gui("copy")[0])

    def test_new_gui_profile_inherits_explicit_shared_media_preferences(self):
        revision = self.cli.profiles.execute("profiles", {})["revision"]
        saved = self.cli.profiles.execute("save_settings", dict(revision=revision,
                                          changes=dict(quality="720p", subtitles=["de"])))
        self.gui.execute("create_profile", dict(name="work", revision=saved["revision"]))
        options, _ = self.gui.resolve_gui("work")
        self.assertEqual((options["quality"], options["subtitles"]), ("720p", ["de"]))

    def test_automation_save_before_gui_and_malformed_files_never_trigger_defaults(self):
        self.config.write_bytes(TEMPLATE.read_bytes())
        revision = self.cli.profiles.execute("profiles", {})["revision"]
        self.cli.profiles.execute("save_profile", dict(name="default", revision=revision,
                                                      settings=dict(quality="1080p", subtitles=[])))
        options, _ = self.gui.resolve_gui("default")
        self.assertEqual((options["quality"], options["subtitles"]), ("1080p", []))
        self.gui.path.write_bytes(b"{broken")
        with self.assertRaises(AppError) as error:
            self.gui.resolve_gui("default")
        self.assertEqual(error.exception.code, "CONFIG_ERROR")
        self.assertEqual(self.gui.path.read_bytes(), b"{broken")

    def test_hidden_window_request_save_reload_and_concurrent_window(self):
        import tkinter as tk
        from yt_downloader.ui import App

        self.config.write_bytes(TEMPLATE.read_bytes())
        self.enterContext(patch.object(App, "deiconify", autospec=True))
        self.enterContext(patch("tkinter.messagebox._show", side_effect=AssertionError("Unexpected dialog")))

        def window():
            app = App(hidden=True, config_path=self.config)
            self.addCleanup(app.destroy)
            return app

        try:
            app = window()
        except tk.TclError as exc:
            if "display" in str(exc).lower():
                self.skipTest("Tk display required")
            raise
        self.assertTrue(app.var_subs.get())
        self.assertEqual([c for c, v in app.sub_lang_vars.items() if v.get()], ["en"])
        self.assertEqual(app.var_quality.get(), "2160p max (4K)")
        self.assertEqual(app.var_bitrate.get(), "No limit")
        app.txt_urls.insert("1.0", "https://youtu.be/example1234")
        self.assert_first_choices(app.request()[1])
        peer = window()
        self.assertFalse(self.gui.path.exists())
        app.var_subs.set(False)
        app.sub_lang_vars["en"].set(False)
        app.sub_lang_vars["hu"].set(True)
        app.var_quality.set("720p max")
        app.var_bitrate.set("5000")
        app.var_audio_track.set("German")
        self.assertTrue(app._save_config_from_ui(), app.var_status_detail.get())
        saved = self.gui.path.read_bytes()
        self.assertFalse(peer._save_config_from_ui())
        self.assertTrue(peer.load_profile("default"))
        for current in (app, peer, window()):
            self.assertFalse(current.var_subs.get())
            self.assertEqual([c for c, v in current.sub_lang_vars.items() if v.get()], ["hu"])
            values = current.media_values()
            self.assertEqual((values["quality"], values["audio_lang"], values["bitrate_kbps"]),
                             ("720p", "de", 5000))
            self.assertEqual(values["subtitles"], [])
        self.assertEqual(self.gui.path.read_bytes(), saved)
        self.assertEqual(self.config.read_bytes(), TEMPLATE.read_bytes())
