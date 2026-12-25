"""Exercise the audio chooser and request without opening a native window."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from yt_downloader import media_select, media_ui
from yt_downloader.automation_ui import Automation
from yt_downloader.contracts import validate_request


class Draft(media_ui.Media, Automation):
    def __init__(self, path):
        self.profile_blocked = False
        self.profile = "default"
        self.audio_choices = {"English": "en", "Hungarian": "hu"}
        self.media_options = {"all_audio": True, "audio_layout": "mux"}
        self.probe_tracks = {}
        self.probe_urls = ()
        self.private_windows = set()
        self._get_urls = lambda: ["https://youtu.be/YE7VzlLtp-4"]
        self.audio_summary = Mock()
        self._log = Mock()
        self.var_mode = Mock(get=lambda: media_ui.MODE_AUDIO)
        self.var_audio_track = Mock(get=lambda: "English")
        self.var_out = Mock(get=lambda: path)
        self.var_audio_label = Mock(get=lambda: "m4a")
        self.var_after = Mock(get=lambda: "")
        self.var_subs = self.var_dry = self.use_account = Mock(get=lambda: False)
        self.display_name = self.identity = Mock(get=lambda: "Guest")


class SingleAudio(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = Draft(folder.name)
        formats = [dict(format_id=role, language="hu", audio_role=role, vcodec="none",
                        acodec="mp4a.40.2", ext="m4a", audio_channels=2)
                   for role in ("original", "commentary")]
        self.pool = media_select.catalog(dict(id="YE7VzlLtp-4", formats=formats), "offline")
        self.rows = [t.public() for t in self.pool if t.kind == "audio"]

    def test_select_row_directly_replaces_all_and_preserves_exact_id(self):
        app = self.app
        app.media_options = dict(audio_languages=["hu", "en"], strict_language=True, audio_kind="original")
        box = Mock()
        buttons = {}
        def create_button(parent, text, command, **kwargs):
            buttons[text] = command
            return Mock()

        def respond(operation, args, callback):
            self.assertEqual(operation, "probe")
            callback({"data": {"tracks": [{"type": "video"}, *self.rows, {"type": "subtitle"}]}})

        app.call = respond
        with patch.object(media_ui, "window"), patch.object(media_ui, "page_body"), \
                patch.object(media_ui, "scroll_list", return_value=box), patch.object(media_ui, "ttk") as widgets, \
                patch.object(media_ui.tk, "StringVar"):
            widgets.Button.side_effect = create_button
            app.probe_panel()
            self.assertEqual(box.insert.call_count, 2)
            box.curselection.return_value = ()
            buttons["Use track"]()
            self.assertFalse(app.probe_tracks)
            index = next(i for i, t in enumerate(self.rows) if t["role"] == "commentary")
            box.curselection.return_value = (index,)
            buttons["Use track"]()
        operation, args = app.request()
        validate_request(operation, args)
        self.assertEqual(args["audio_track_ids"], [self.rows[index]["track_id"]])
        self.assertIn("commentary", app.audio_summary.set.call_args.args[0])
        plan = media_select.make_plan(self.pool, args)
        self.assertEqual([[t.role for t in output.tracks] for output in plan.outputs], [["commentary"]])

    def test_stereo_and_volume_compressed_tracks_have_distinct_names(self):
        source = dict(id="YE7VzlLtp-4", extractor_key="Youtube", formats=[
            dict(format_id=str(i), language="en", language_preference=-1, vcodec="none",
                 acodec="mp4a.40.2", ext="m4a", audio_channels=2, format_note=note)
            for i, note in enumerate(["medium", "medium, DRC"])])
        rows = [t.public() for t in media_select.catalog(source, "offline")]
        self.assertEqual(len(rows), 2)
        self.assertEqual({media_ui.audio_label(t) for t in rows}, {"English · Stereo", "English · Stereo · DRC"})
        self.assertTrue(all("unknown" not in media_ui.audio_description(t) for t in rows))
        chosen = next(t for t in rows if t.get("dynamic_range_compression"))
        self.app.cmb_audio_track = Mock()
        self.app.use_scanned_tracks(tuple(self.app._get_urls()), [chosen])
        self.app.cmb_audio_track.set.assert_called_with("English · Stereo · DRC")
        self.assertEqual(self.app.request()[1]["audio_track_ids"], [chosen["track_id"]])

    def test_language_overrides_advanced_selectors_and_scanned_track(self):
        app = self.app
        app.use_scanned_tracks(tuple(app._get_urls()), self.rows)
        self.assertEqual(app.request()[1]["audio_track_ids"], [row["track_id"] for row in self.rows])
        app.media_options.update(audio_kind="commentary", audio_languages=["hu", "en"])
        app.audio_changed()
        operation, args = app.request()
        validate_request(operation, args)
        self.assertEqual(args["audio_lang"], "en")
        self.assertFalse({"audio_track_ids", "audio_kind", "audio_languages", "all_audio", "audio_layout"} & args.keys())
        self.assertIn("English", app.audio_summary.set.call_args.args[0])

    def test_apply_format_preserves_exact_choice(self):
        app = self.app
        app.use_scanned_tracks(tuple(app._get_urls()), self.rows[:1])
        app.sub_lang_vars = {}
        app._refresh_subs_ui = app.refresh_hint = Mock()
        buttons = {}

        def create_button(parent, text, command, **kwargs):
            buttons[text] = command
            return Mock()

        with patch.object(media_ui, "window"), patch.object(media_ui, "page_body"), \
                patch.object(media_ui, "scroll_list"), patch.object(media_ui, "ttk") as widgets, \
                patch.object(media_ui, "tk") as tk:
            widgets.Button.side_effect = create_button
            tk.StringVar.side_effect = lambda *args: Mock(get=lambda: "")
            tk.BooleanVar.side_effect = lambda _, value: Mock(get=lambda: value)
            app.watch_value = Mock()
            app.extra_languages = []
            app.media_panel()
            buttons["Format"]()
            buttons["Apply"]()
        self.assertEqual(app.request()[1]["audio_track_ids"], [self.rows[0]["track_id"]])

    def test_reset_restores_profile_preference(self):
        app = self.app
        app.use_scanned_tracks(tuple(app._get_urls()), self.rows[:1])
        app.reset_tracks()
        self.assertTrue(app.request()[1]["all_audio"])
        app.audio_summary.set.assert_called_with("All audio tracks")
