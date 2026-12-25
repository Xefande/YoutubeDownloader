from __future__ import annotations

import importlib
import sys
import gc
import tkinter as tk
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from tkinter import ttk


def _hex_luminance(color: str) -> float:
    value = color.lstrip("#")
    red, green, blue = (int(value[index : index + 2], 16) / 255 for index in (0, 2, 4))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(foreground: str, background: str) -> float:
    def luminance(color):
        channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
        linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
        return sum(value * weight for value, weight in zip(linear, (0.2126, 0.7152, 0.0722)))
    light, dark = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def _tk_available() -> bool:
    try:
        root = tk.Tk()
        root.withdraw()
        root.destroy()
        return True
    except Exception:
        return False


@unittest.skipUnless(_tk_available(), "Tkinter display is not available")
class UiSmokeTests(unittest.TestCase):
    def setUp(self) -> None:
        # Keep native wrappers mapped for geometry/icon tests while invisible.
        def transparent(dialog, master=None, **kw):
            initialize(dialog, master, **kw)
            dialog.attributes("-alpha", 0.0)
        initialize = tk.Toplevel.__init__
        hidden = patch.object(tk.Toplevel, "__init__", transparent)
        hidden.start()
        self.addCleanup(hidden.stop)
        dialogs = patch("tkinter.messagebox._show", side_effect=AssertionError("Unexpected modal dialog"))
        dialogs.start()
        self.addCleanup(dialogs.stop)
        ui = importlib.import_module("yt_downloader.ui")
        self.temp = tempfile.TemporaryDirectory()
        from yt_downloader import app_paths
        legacy = patch.object(app_paths, "DEFAULT_CONFIG_PATH", Path(self.temp.name) / "legacy.json")
        legacy.start()
        self.addCleanup(legacy.stop)
        self.ui = ui
        self.app = ui.App(hidden=True, config_path=Path(self.temp.name) / "settings.json")
        self.app.update_idletasks()

    def tearDown(self) -> None:
        self.app.destroy()
        self.app = None
        gc.collect()
        self.temp.cleanup()

    def test_default_theme_is_dark(self) -> None:
        self.assertEqual(str(self.app.cget("bg")), self.ui.COLORS["bg"])
        self.assertLess(_hex_luminance(self.ui.COLORS["bg"]), 0.08)
        self.assertLess(_hex_luminance(self.ui.COLORS["surface"]), 0.14)
        self.assertGreater(_hex_luminance(self.ui.COLORS["text"]), 0.9)
        self.assertNotEqual(self.ui.COLORS["surface"], "#FFFFFF")

    def test_brand_is_visible_and_native_dialogs_inherit_the_icon(self) -> None:
        from yt_downloader.branding import APP_NAME, WINDOW_TITLE

        self.app.update()
        self.assertEqual(self.app.title(), WINDOW_TITLE)
        self.assertEqual(WINDOW_TITLE, "Xefande's Vod Downloader")
        self.assertEqual(self.app.lbl_title.cget("text"), APP_NAME)
        self.assertEqual((self.app.header_logo.width(), self.app.header_logo.height()), (48, 48))
        self.assertTrue(self.app.lbl_logo.winfo_ismapped())
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
            user32.GetAncestor.restype = wintypes.HWND
            user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.SendMessageW.restype = ctypes.c_ssize_t
            get_class_icon = user32.GetClassLongPtrW if ctypes.sizeof(ctypes.c_void_p) == 8 else user32.GetClassLongW
            get_class_icon.argtypes = [wintypes.HWND, ctypes.c_int]
            get_class_icon.restype = ctypes.c_size_t
            dialog = tk.Toplevel(self.app)
            try:
                self.app.update_idletasks()
                for window in (self.app, dialog):
                    handle = user32.GetAncestor(window.winfo_id(), 2)
                    for size, class_slot in ((0, -34), (1, -14)):
                        # Tk may assign per-window icons or shared class defaults.
                        icon = user32.SendMessageW(handle, 0x007F, size, 0) or get_class_icon(handle, class_slot)
                        self.assertTrue(icon)
                        if window is self.app:
                            # Main-window icons must be assigned directly for
                            # taskbar/Alt-Tab, not only inherited as class defaults.
                            self.assertTrue(user32.SendMessageW(handle, 0x007F, size, 0))
            finally:
                dialog.destroy()

    def test_start_button_requires_at_least_one_url(self) -> None:
        self.assertEqual(str(self.app.btn_start.cget("state")), "disabled")

        self.app.txt_urls.insert("1.0", "https://youtu.be/example")
        self.app._refresh_ready_state()

        self.assertEqual(str(self.app.btn_start.cget("state")), "normal")
        self.assertEqual(self.app.var_link_count.get(), "1 link detected")

    def test_video_audio_mode_maps_to_config(self) -> None:
        self.app.txt_urls.insert("1.0", "https://youtu.be/example")
        self.app._refresh_ready_state()

        self.app.var_mode.set(self.ui.MODE_AUDIO)
        self.app._refresh_mode_ui()
        self.assertTrue(self.app._collect_cfg_from_ui().audio_only)

        self.app.var_mode.set(self.ui.MODE_VIDEO)
        self.app._refresh_mode_ui()
        self.assertFalse(self.app._collect_cfg_from_ui().audio_only)

    def test_busy_state_locks_primary_controls(self) -> None:
        self.app.txt_urls.insert("1.0", "https://youtu.be/example")
        self.app._refresh_ready_state()

        self.app._set_busy(True, refresh_status=False)

        self.assertEqual(str(self.app.btn_start.cget("state")), "disabled")
        self.assertEqual(str(self.app.btn_save.cget("state")), "disabled")
        self.assertEqual(str(self.app.btn_update.cget("state")), "disabled")

        self.app._set_busy(False, refresh_status=False)
        self.assertEqual(str(self.app.btn_start.cget("state")), "normal")

    def test_check_download_shows_actual_plan_without_starting_a_second_job(self):
        app = self.app
        app.txt_urls.insert("1.0", "https://youtu.be/YE7VzlLtp-4")
        app.update()
        self.assertEqual(app.btn_preview.cget("text"), "Check download")
        self.assertEqual(app.btn_preview.cget("style"), "Secondary.TButton")
        self.assertFalse(app.btn_cancel.winfo_ismapped())
        self.assertFalse(app.account_button.winfo_ismapped())
        with patch.object(app, "call") as call, patch("yt_downloader.automation_ui.open_folder") as show:
            app.var_open_folder.set(True)
            app.btn_preview.invoke()
            app.update()
            self.assertTrue(app.btn_cancel.winfo_ismapped())
            self.assertFalse(app.btn_preview.winfo_ismapped())
            self.assertEqual(call.call_args.args[0], "download")
            self.assertTrue(call.call_args.args[1]["dry_run"])
            self.assertFalse(app.var_dry.get())
            self.assertEqual(app.lbl_status_badge.cget("text"), "Checking")
            app.observe(dict(status="completed", job_id="job_demo", dry_run=True, items=[
                dict(index=0, status="planned", video_id="YE7VzlLtp-4", requested_quality="2160p",
                     selected_quality="1080p", warnings=["Multiple audio candidates. Selected a_123456."],
                     plan=dict(estimated_bytes=5242880, outputs=[
                         dict(extension="webm", kind="video", track_ids=["v_1", "a_2"]),
                         dict(extension="srt", kind="subtitle", track_ids=["s_3"])]))]))
            app.update()
            self.assertFalse(app.downloading)
            self.assertTrue(app.btn_preview.winfo_ismapped())
            self.assertFalse(app.btn_cancel.winfo_ismapped())
            self.assertNotIn("dry_run", app.request()[1])
            self.assertIn("No files saved", app.activity_heading.cget("text"))
            log = app.txt_log.get("1.0", "end")
            for value in ("2160p requested", "1080p available", "5.0 MiB", "WEBM", "video + audio", "SRT"):
                self.assertIn(value, log)
            self.assertNotIn("a_123456", log)
            call.assert_called_once()
            show.assert_not_called()
            app.forget_private()
            self.assertEqual(app.activity_heading.cget("text"), "Activity")
            self.assertFalse(app.txt_log.get("1.0", "end").strip())

    def test_changed_draft_cannot_look_like_a_current_download_plan(self):
        app = self.app
        app.txt_urls.insert("1.0", "https://youtu.be/YE7VzlLtp-4")
        app.update()
        with patch.object(app, "call"):
            for change in (lambda: app.var_bitrate.set("4096"), lambda: app.sub_lang_vars["hu"].set(True),
                           lambda: app.txt_urls.insert("end", "\nhttps://youtu.be/eRsGyueVLvQ")):
                app.btn_preview.invoke()
                app.observe(dict(status="completed", dry_run=True, items=[
                    dict(index=0, status="planned", selected_quality="1080p", plan=dict(outputs=[]))]))
                app.update()
                self.assertEqual(app.lbl_status_badge.cget("text"), "Checked")
                change()
                app.update()
                self.assertNotEqual(app.lbl_status_badge.cget("text"), "Checked")
                self.assertIn("Previous", app.activity_heading.cget("text"))
                self.assertEqual(float(app.progress.cget("value")), 0)

    def test_only_overridden_track_family_resets_and_exact_subtitles_survive_check(self):
        app = self.app
        app.txt_urls.insert("1.0", "https://youtu.be/YE7VzlLtp-4")
        app.update()
        app.var_subs.set(False)
        app.sub_lang_vars["en"].set(False)
        urls = tuple(app._get_urls())
        choice = [dict(type="video", track_id="v_test"), dict(type="subtitle", track_id="s_test")]
        app.use_scanned_tracks(urls, choice)
        self.assertTrue(app.var_subs.get())
        self.assertEqual(app.request()[1]["subtitle_track_ids"], ["s_test"])
        app.var_quality.set(next(label for label in self.ui.QUALITY_PRESETS if "1080" in label))
        self.assertNotIn("video_track_id", app.request()[1])
        self.assertIn("subtitle_track_ids", app.request()[1])
        app.probe_tracks["audio_track_ids"] = ["a_test"]
        app.scanned_audio_label = "Exact"
        app.var_subs.set(False)
        self.assertNotIn("subtitle_track_ids", app.request()[1])
        self.assertEqual(app.request()[1]["audio_track_ids"], ["a_test"])
        app.var_mode.set("subtitles")
        app._refresh_mode_ui()
        app.use_scanned_tracks(urls, choice[1:])
        with patch.object(app, "call"):
            app.btn_preview.invoke()
            app.observe(dict(status="completed", dry_run=True, items=[
                dict(index=0, status="planned", plan=dict(outputs=[]))]))
        self.assertEqual(app.request()[1]["subtitle_track_ids"], ["s_test"])

    def test_check_collects_pages_and_reports_missing_tracks_and_errors(self):
        app = self.app
        with patch.object(app, "call") as call:
            app.submit("download_batch", {"dry_run": True})
            app.observe(dict(status="partial", job_id="job_demo", items=[
                dict(index=0, status="planned", plan=dict(outputs=[], missing=["Missing subtitle: en."]))],
                page=dict(next_cursor="more")))
            self.assertEqual(call.call_args.args[1]["cursor"], "more")
            self.assertTrue(app.downloading)
            app.observe(dict(status="partial", items=[
                dict(index=1, status="failed", error=dict(message="Unavailable video."))]))
            log = app.txt_log.get("1.0", "end")
            self.assertIn("Missing subtitle: en.", log)
            self.assertIn("Unavailable video.", log)
            self.assertEqual(app.lbl_status_badge.cget("text"), "Review")
            self.assertFalse(app.downloading)
            app.submit("download", {"dry_run": True})
            app.observe(dict(status="failed", error={"message": "Network unavailable."}))
            self.assertEqual(app.lbl_status_badge.cget("text"), "Check failed")
            self.assertIn("Network unavailable", app.var_status_detail.get())

    def test_output_button_only_opens_a_checked_directory(self):
        app = self.app
        folder = Path(self.temp.name) / "media"
        folder.mkdir()
        with patch("yt_downloader.platforms.open_folder") as show:
            app.var_out.set(str(folder))
            self.assertEqual(app.output_hint(), str(folder))
            app.btn_output.invoke()
            show.assert_called_once_with(folder)
            app.var_out.set(str(folder / "absent"))
            app.btn_output.invoke()
            app.var_out.set("")
            app.btn_output.invoke()
            show.assert_called_once()
            self.assertFalse((folder / "absent").exists())

    def test_context_help_cancels_on_leave_and_window_close(self):
        app = self.app
        app.update()
        for widget in (app.btn_preview, app.btn_start, app.profile_box, app.btn_output):
            widget.event_generate("<Enter>")
            self.assertIs(app.tips.target, widget)
            self.assertIsNotNone(app.tips.timer)
            widget.event_generate("<Leave>")
            self.assertIsNone(app.tips.timer)
        app.btn_preview.event_generate("<Enter>")
        self.assertIsNotNone(app.tips.timer)
        app.destroy()
        self.assertIsNone(app.tips.timer)

    def test_subtitle_choices_survive_disabled_save(self) -> None:
        self.app.var_subs.set(False)
        self.app.sub_lang_vars["hu"].set(True)
        self.app.sub_lang_vars["de"].set(True)
        self.app._save_config_from_ui()
        data = self.app.store.execute("profile", {"name": "default"})
        self.assertEqual([], data["settings"]["subtitles"])
        self.assertIn("hu", data["remembered_subtitles"])
        self.assertIn("de", data["remembered_subtitles"])

    def test_czech_subtitle_checkbox_shows_cz_but_uses_cs_for_downloads(self) -> None:


        self.assertEqual(
            [button.cget("text") for button in self.app.sub_lang_buttons],
            ["EN", "DE", "HU", "IT", "FR", "ES", "SK", "CZ", "PL"],
        )
        self.app.var_subs.set(True)
        self.app._refresh_subs_ui()
        for var in self.app.sub_lang_vars.values():
            var.set(False)
        czech = next(button for button in self.app.sub_lang_buttons
                     if str(button.cget("variable")) == str(self.app.sub_lang_vars["cs"]))
        self.assertEqual(czech.cget("text"), "CZ")
        czech.invoke()

        self.app.txt_urls.insert("1.0", "https://youtu.be/example")
        with patch.object(self.ui.threading, "Thread") as thread, \
                patch.object(self.app.progress, "start"):
            self.app._start_download()
        service, operation, args, *_ = thread.call_args.kwargs["args"]
        self.assertIs(service, self.app.service)
        self.assertEqual(operation, "download")
        self.assertEqual(args["subtitles"], ["cs"])
        self.assertFalse((Path(self.temp.name) / "profiles.json").exists())
        self.assertIn("Subtitles: CZ", self.app.txt_log.get("1.0", "end"))

    def test_subtitles_require_explicit_language(self) -> None:
        self.app.var_subs.set(True)
        for var in self.app.sub_lang_vars.values():
            var.set(False)
        with self.assertRaisesRegex(ValueError, "subtitle language"):
            self.app._collect_cfg_from_ui()

    def test_read_only_storage_does_not_prevent_unsaved_start(self) -> None:
        self.app.txt_urls.insert("1.0", "https://youtu.be/example")
        with patch.object(self.app.store, "save_gui", side_effect=PermissionError("Read-only folder")) as save, \
                patch.object(self.ui.threading, "Thread") as thread:
            self.app._start_download()
        save.assert_not_called()
        thread.assert_called_once()
        self.assertTrue(self.app.downloading)

    def test_cancel_waits_for_worker_completion(self) -> None:
        self.app.downloading = True
        self.app._set_busy(True, refresh_status=False)
        self.assertEqual(str(self.app.btn_cancel.cget("state")), "normal")
        self.app._cancel_download()
        self.assertTrue(self.app.cancel_event.is_set())
        self.assertTrue(self.app.downloading)
        self.assertEqual(str(self.app.btn_start.cget("state")), "disabled")
        self.app.worker_events.finish("download", "cancelled", "Cancelled", "Stopped safely")
        self.app._poll_log_queue()
        self.assertFalse(self.app.downloading)
        self.assertEqual(self.app.lbl_status_badge.cget("text"), "Cancelled")

    def test_worker_never_calls_tk_and_keeps_warning_result(self) -> None:
        from yt_downloader.automation_ui import run_operation

        result = {"status": "partial", "exit_code": 3, "items": [], "summary": {"partial": 1}}
        with patch.object(self.app.service, "execute", return_value=result), \
                patch.object(self.app, "after", side_effect=AssertionError("Worker called Tk")):
            run_operation(self.app.service, "download", {}, self.app.mailbox, self.app.observe)
        self.app.poll_application()
        self.assertEqual(self.app.lbl_status_badge.cget("text"), "Partial")
        self.assertIn("partial: 1", self.app.var_status_detail.get())

    def test_update_partial_failure_stays_warning(self) -> None:
        self.app.updating = True
        self.app.update_result({"status": "partial", "exit_code": 3, "data": {"component": "ffmpeg"}})
        self.assertEqual(self.app.lbl_status_badge.cget("text"), "Partial")
        self.assertIn("ffmpeg", self.app.txt_log.get("1.0", "end"))
        self.assertFalse(self.app.updating)

    def test_log_is_read_only_and_has_a_retention_limit(self) -> None:
        self.app._log("line\n" * 2100)
        self.assertEqual(self.app.txt_log.cget("state"), "disabled")
        self.assertLessEqual(int(self.app.txt_log.index("end-1c").split(".")[0]), 2000)
        self.app._clear_log()
        self.assertEqual(self.app.txt_log.get("1.0", "end-1c"), "")

    def test_minimum_window_keeps_main_actions_visible(self) -> None:
        self.app.geometry("920x660")
        self.app.update()
        for tab in ("setup", "options"):
            self.app._select_middle_tab(tab)
            self.app._set_status("error", "Failed", "A long error explaining a failed network operation. " * 3)
            self.app.update()
            widgets = [self.app.btn_start, self.app.btn_preview, self.app.btn_save, self.app.btn_update,
                       self.app.txt_log, self.app.lbl_title, self.app.lbl_logo, self.app.lbl_tool_status]
            if tab == "options":
                widgets.append(self.app.ent_after)
            for widget in widgets:
                self.assertTrue(widget.winfo_ismapped())
                self.assertLessEqual(widget.winfo_rootx() + widget.winfo_width(), self.app.winfo_rootx() + 920)
                self.assertLessEqual(widget.winfo_rooty() + widget.winfo_height(), self.app.winfo_rooty() + 660)
            self.assertGreaterEqual(self.app.lbl_title.winfo_width(), self.app.lbl_title.winfo_reqwidth())
            self.assertLessEqual(self.app.lbl_title.winfo_rootx() + self.app.lbl_title.winfo_width(),
                                 self.app.lbl_tool_status.winfo_rootx())

    def test_theme_text_and_status_colors_have_readable_contrast(self) -> None:
        for fg, bg in (("text", "surface"), ("muted", "surface"), ("primary_text", "primary"),
                       ("success_text", "success_bg"), ("warning_text", "warning_bg"), ("danger_text", "danger_bg")):
            self.assertGreaterEqual(_contrast(self.ui.COLORS[fg], self.ui.COLORS[bg]), 4.5, (fg, bg))

    def test_radio_and_checkbox_effective_state_colors_remain_readable(self) -> None:
        # Resolve the actual Tk state maps: static token checks cannot catch
        # inherited light hover colors from the underlying Clam theme.
        style = ttk.Style(self.app)
        for control in ("TCheckbutton", "TRadiobutton"):
            for state in ((), ("active",), ("pressed", "active"), ("focus",),
                          ("selected",), ("selected", "active"), ("selected", "pressed", "active"),
                          ("selected", "focus"), ("alternate", "active"),
                          ("disabled", "active"), ("disabled", "selected", "active")):
                with self.subTest(control=control, state=state):
                    fg = style.lookup(control, "foreground", state)
                    bg = style.lookup(control, "background", state)
                    self.assertGreaterEqual(_contrast(fg, bg), 4.5)
                    indicator = style.lookup(control, "indicatorbackground", state)
                    mark = style.lookup(control, "indicatorforeground", state)
                    self.assertGreaterEqual(_contrast(mark, indicator), 3.0)


if __name__ == "__main__":
    unittest.main()
