"""Isolated Windows desktop checks. No browser, network or real sessions."""
from __future__ import annotations

import tempfile
import gc
import sys
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from yt_downloader import app_paths
from yt_downloader.automation_ui import powershell
from yt_downloader.contracts import validate_request
from yt_downloader.ui import App


def available():
    try:
        root = tk.Tk()
        root.withdraw()
        root.destroy()
        return True
    except tk.TclError:
        return False


@unittest.skipUnless(available(), "Tk display required")
class DesktopWorkflow(unittest.TestCase):
    def setUp(self):
        # The next suite can allocate on a worker thread. Release the closed
        # interpreter and its Tcl variables on the thread that created them.
        self.addCleanup(gc.collect)
        self.addCleanup(lambda: setattr(self, "gui", None))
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
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "legacy.json"
        isolated = patch.object(app_paths, "DEFAULT_CONFIG_PATH", self.path)
        isolated.start()
        self.addCleanup(isolated.stop)
        self.gui = self.new_app()

    def new_app(self):
        app = App(hidden=True, config_path=self.path)
        self.addCleanup(app.destroy)
        app.withdraw()
        app.update_idletasks()
        app.txt_urls.insert("1.0", "https://youtu.be/YE7VzlLtp-4")
        return app

    def test_paste_keeps_existing_links_and_updates_download_summary(self):
        ui = self.gui
        first = ui._get_urls()
        with patch.object(ui, "clipboard_get", return_value="  https://youtu.be/second12345  \r\n\n"):
            ui.btn_paste.invoke()
        self.assertEqual(ui._get_urls(), first + ["https://youtu.be/second12345"])
        self.assertIn("(2)", ui.btn_start.cget("text"))
        ui.var_mode.set("audio")
        self.assertIn("Download audio", ui.btn_start.cget("text"))
        ui.chk_dry.invoke()
        self.assertIn("Check only", ui.btn_start.cget("text"))
        self.assertIn("No files", ui.var_status_detail.get())
        self.assertIn("disabled", ui.btn_preview.state())
        ui.chk_dry.invoke()
        self.assertNotIn("disabled", ui.btn_preview.state())
        with patch.object(ui, "clipboard_get", side_effect=tk.TclError):
            ui.btn_paste.invoke()
        self.assertEqual(ui.lbl_status_badge.cget("text"), "Clipboard empty")
        self.assertEqual(len(ui._get_urls()), 2)

    def test_age_button_requires_a_click_and_uses_google_only(self):
        from yt_downloader.contracts import AGE_CHECK_URL
        from yt_downloader.media_probe import sanitized
        ui = self.gui
        error = sanitized(Exception("Sign in to confirm your age https://example.invalid/")).as_dict()
        self.assertFalse(ui.btn_verify_age.winfo_manager())
        with patch("yt_downloader.login_runtime._launch_browser", return_value=True) as browser, \
                patch("yt_downloader.browser_ui.background", side_effect=lambda owner, task, done: done(task())):
            ui.observe(dict(status="failed", error=error, items=[]))
            browser.assert_not_called()
            self.assertTrue(ui.btn_verify_age.winfo_manager())
            self.assertTrue(ui.btn_access.winfo_manager())
            ui.btn_verify_age.invoke()
            browser.assert_called_once_with(AGE_CHECK_URL, "Automatic", ui.browser_windows)
            self.assertIn("personal profile", ui.var_status_detail.get())
            self.assertFalse(ui.use_account.get())
            ui._clear_log()
            self.assertFalse(ui.btn_verify_age.winfo_manager())
            self.assertFalse(ui.btn_access.winfo_manager())

    def test_offline_action_never_claims_an_mp4_and_clears_after_an_edit(self):
        from yt_downloader.media_probe import sanitized
        ui = self.gui
        error = sanitized(Exception("Please verify your age.")).as_dict()
        with patch("yt_downloader.youtube_offline.download", return_value={"offline": True}) as request:
            ui.observe(dict(status="failed", error=error, items=[]))
            self.assertTrue(ui.btn_offline.winfo_manager())
            request.assert_not_called()
            ui.btn_offline.invoke()
            import time
            deadline = time.monotonic() + 5
            while ui.upload_check and time.monotonic() < deadline:
                ui.update()
                time.sleep(.01)
            request.assert_called_once()
            self.assertEqual(ui.lbl_status_badge.cget("text"), "Offline in YouTube")
            self.assertIn("No separate MP4", ui.var_status_detail.get())
            self.assertFalse(ui.results)
            ui.observe(dict(status="failed", error=error, items=[]))
            ui.txt_urls.insert("end", "\nhttps://youtu.be/abc_123-XYY")
            ui.update()
            self.assertFalse(ui.btn_offline.winfo_manager())

    def test_public_age_denial_in_list_does_not_ask_to_reconnect_private_originals(self):
        from yt_downloader.media_probe import sanitized
        ui = self.gui
        ui.private_originals = True
        denied = sanitized(Exception("Please verify your age.")).as_dict()
        ui.observe(dict(status="partial", error=dict(code="PARTIAL"), items=[
            dict(index=0, status="failed", error=denied),
            dict(index=1, status="partial", file_path="video.mp4", has_video=True,
                 warnings=["Multiple audio candidates. Selected a_123456789."], error=dict(code="PARTIAL"),
                 missing_outputs=[dict(kind="subtitle", language="en", reason="FORMAT_UNAVAILABLE")])]))
        self.assertFalse(ui.btn_access.winfo_manager())
        self.assertFalse(ui.btn_verify_age.winfo_manager())
        self.assertEqual(ui.lbl_status_badge.cget("text"), "1 of 2 saved")
        self.assertIn("Item 1", ui.var_status_detail.get())
        log = ui.txt_log.get("1.0", "end")
        self.assertIn("Age-restricted video", log)
        self.assertIn("English subtitles unavailable", log)
        self.assertNotIn("a_123456789", log)

    def test_private_denial_offers_settings_without_age_verification(self):
        from yt_downloader.media_probe import sanitized
        ui = self.gui
        error = sanitized(Exception("Private video.")).as_dict()
        with patch.object(ui, "settings_window") as settings, patch("yt_downloader.browser_ui.launch") as launch:
            ui.observe(dict(status="failed", error=error, items=[]))
            self.assertTrue(ui.btn_access.winfo_manager())
            self.assertFalse(ui.btn_verify_age.winfo_manager())
            self.assertTrue(ui.btn_studio.winfo_manager())
            settings.assert_not_called()
            ui.btn_access.invoke()
            settings.assert_called_once_with("YouTube")
            launch.assert_not_called()
            ui.btn_studio.invoke()
            self.assertEqual(launch.call_args.args[1:3], ("studio:YE7VzlLtp-4", "Automatic"))
            launch.call_args.args[3](True)
            self.assertFalse(ui.use_account.get())
            ui._clear_log()
            self.assertFalse(ui.btn_studio.winfo_manager())

    @unittest.skipUnless(sys.platform == "win32", "Chrome Studio is a Windows action")
    def test_studio_offer_after_denial_requires_explicit_owner_choice(self):
        from yt_downloader.media_probe import sanitized
        ui = self.gui
        ui.store.execute("create_profile", {"name": "owner", "revision": ui.revision})
        self.assertTrue(ui.load_profile("owner"))
        ui.update()
        with patch.object(ui, "call") as call, patch.object(ui, "browser_download") as studio:
            for reason in ("Please confirm your age", "Private video"):
                with self.subTest(reason=reason):
                    ui.btn_start.invoke()
                    self.assertEqual(call.call_args.args[0], "download")
                    call.call_args.args[-1](dict(status="failed", items=[
                        dict(index=0, status="failed", error=sanitized(Exception(reason)).as_dict())]))
                    ui.update()
                    if reason == "Please confirm your age":
                        self.assertFalse(ui.btn_save_own.winfo_manager())
                        self.assertFalse(ui.btn_upload.winfo_manager())
                        self.assertTrue(ui.btn_access.winfo_manager())
                        self.assertNotIn("Studio", ui.var_status_detail.get())
                        ui.save_own_video()
                        studio.assert_not_called()
                        continue
                    self.assertEqual(ui.btn_start.cget("text"), "Retry")
                    self.assertTrue(ui.btn_save_own.winfo_manager())
                    self.assertFalse(ui.btn_upload.winfo_manager())
                    self.assertIn("Studio MP4", ui.var_status_detail.get())
                    self.assertFalse(ui.btn_preview.winfo_manager())
                    studio.assert_not_called()
                    ui.btn_save_own.invoke()
                    studio.assert_called_once_with("https://www.youtube.com/watch?v=YE7VzlLtp-4")
                    studio.reset_mock()
            ui.txt_urls.insert("end", "\nhttps://youtu.be/second12345")
            ui.update()
            self.assertFalse(ui.btn_save_own.winfo_manager())
            self.assertTrue(ui.btn_preview.winfo_manager())
            ui.save_own_video()
            studio.assert_not_called()

    def test_no_studio_retry_for_previews_other_modes_or_the_guest_profile(self):
        from yt_downloader.media_probe import sanitized
        ui = self.gui
        denial = dict(status="failed", items=[], error=sanitized(Exception("Confirm your age")).as_dict())
        ui.update()
        with patch.object(ui, "call") as call, patch.object(ui, "browser_download") as studio:
            ui.btn_start.invoke()
            call.call_args.args[-1](denial)
            self.assertFalse(ui.btn_save_own.winfo_manager())
            ui.store.execute("create_profile", {"name": "editor", "revision": ui.revision})
            self.assertTrue(ui.load_profile("editor"))
            ui.update()
            call.reset_mock()
            ui.btn_preview.invoke()
            call.call_args.args[-1](denial)
            self.assertFalse(ui.btn_save_own.winfo_manager())
            ui.var_mode.set("audio")
            call.reset_mock()
            ui.btn_start.invoke()
            call.call_args.args[-1](denial)
            self.assertFalse(ui.btn_save_own.winfo_manager())
            studio.assert_not_called()

    def test_filters_keep_nine_pinned_languages_in_each_window(self):
        peer = self.new_app()
        for app in (peer, self.gui):
            app._select_middle_tab("options")
            self.assertEqual(len(app.sub_lang_buttons), 9)
            self.assertTrue(all(b.winfo_manager() == "grid" for b in app.sub_lang_buttons))
        peer.var_after.set("2026-01-01")
        self.assertEqual(peer.btn_tab_options.cget("text"), "Options active")
        self.assertEqual(self.gui.btn_tab_options.cget("text"), "More options")
        names = [name for _, name in self.gui.var_after.trace_info()]
        peer.destroy()
        self.assertTrue(names)
        self.assertTrue(self.gui.var_after.trace_info())
        self.assertFalse(peer.var_after.trace_info())

    def test_destroy_cancels_pending_job_and_idle_callbacks(self):
        from yt_downloader.contracts import snapshot

        peer = self.new_app()
        ui = self.gui
        baseline = set(ui.tk.call("after", "info"))
        ui.queue_idle_action(ui._refresh_ready_state)
        ui.observe(snapshot("download", "job_example1", "running", total=1))
        first = ui.job_timer
        self.assertIn(first, ui.tk.call("after", "info"))
        ui.observe({"status": "running", "job_id": "job_example1"})
        self.assertNotIn(first, ui.tk.call("after", "info"))
        owner_timers = set(ui.tk.call("after", "info")) - baseline
        self.assertIn(ui.job_timer, owner_timers)
        self.assertGreaterEqual(len(owner_timers), 2)
        ui.destroy()
        # Deleting only the Python Tk command leaves a dangling Tcl timer.
        self.assertTrue(owner_timers.isdisjoint(ui.tk.call("after", "info")))
        peer.update()
        self.assertFalse(peer._is_destroying)

    def test_profile_switch_detaches_pending_poll(self):
        from yt_downloader.contracts import snapshot

        ui = self.gui
        ui.observe(snapshot("download", "job_example1", "running", total=1))
        pending = ui.job_timer
        self.assertIn(pending, ui.tk.call("after", "info"))
        ui.forget_private()
        self.assertIsNone(ui.job_timer)
        self.assertNotIn(pending, ui.tk.call("after", "info"))

    def test_progress_uses_contract_bytes_and_clears_previous_percent(self):
        from yt_downloader.contracts import snapshot
        ui = self.gui
        with patch.object(ui, "after", wraps=ui.after):
            for downloaded, total, expected in [(25, 100, 25), (125, 100, 100), (25, None, None),
                                                 (0, 150, 0), (0, 0, None)]:
                event = dict(phase="fetching", index=1, downloaded_bytes=downloaded, total_bytes=total,
                             updated_at="2026-01-01T10:00:00Z")
                ui.observe(snapshot("download", "job_example1", "running", total=3, progress=event))
                self.assertIn("Item 2 of 3", ui.var_status_detail.get())
                if expected is None:
                    self.assertEqual(str(ui.progress.cget("mode")), "indeterminate")
                else:
                    self.assertEqual(str(ui.progress.cget("mode")), "determinate")
                    self.assertEqual(float(ui.progress.cget("value")), expected)

    def test_update_refreshes_worker_version_and_component_summary(self):
        import sys
        if sys.platform != "win32":
            self.skipTest("Windows generation updates")
        with patch("yt_downloader.ui.resolve_component", return_value=(None, "2026.12.12", "verified")), \
                patch("yt_downloader.ui.get_yt_dlp", side_effect=AssertionError("Stale import")), \
                patch.object(self.gui, "_log") as log:
            self.gui.update_result(dict(status="completed", exit_code=0, components=[
                dict(name="engine", status="updated", before="2026.11.23", after="2026.12.12")]))
            self.assertIn("2026.12.12", self.gui.var_tool_status.get())
            self.assertIn("2026.11.23 → 2026.12.12", str(log.call_args_list))

    def test_installed_two_window_scenario(self):
        from yt_downloader.package_smoke import check_windows
        output = str(self.path.parent / "Saved output")
        self.gui.var_out.set(output)
        self.gui.btn_save.invoke()
        check_windows(App, self.gui, self.path.parent, output)

    def test_bad_copy_request_keeps_clipboard_and_reports_inline(self):
        self.gui.txt_urls.delete("1.0", "end")
        self.gui.txt_urls.insert("1.0", "https://youtu.be/short")
        with patch.object(self.gui, "clipboard_clear") as clear, patch.object(self.gui, "clipboard_append") as put:
            for mcp in (True, False):
                self.gui.copy_request(mcp)
                self.assertTrue(self.gui.var_status_detail.get())
            clear.assert_not_called()
            put.assert_not_called()

    def test_real_save_button_and_default_name_are_stable(self):
        app = self.gui
        app.store.execute("create_profile", {"name": "editor", "display_name": "Editor",
                                             "revision": app.revision})
        self.assertTrue(app.load_profile("default"))
        self.assertEqual(app.profile_box.get(), "default")
        self.assertEqual(app.display_name.get(), "default")
        folder = str(self.path.parent / "My Downloads")
        app.var_out.set(folder)
        app.var_open_folder.set(True)
        with patch("tkinter.messagebox.showerror") as warning:
            app.btn_save.invoke()
            self.assertEqual(app.var_status_detail.get(), "default")
            reopened = self.new_app()
            self.assertEqual(reopened.profile_box.get(), "default")
            self.assertEqual(reopened.var_out.get(), folder)
            self.assertTrue(reopened.var_open_folder.get())
            self.assertTrue(reopened.load_profile("editor"))
            self.assertEqual(reopened.var_out.get(), folder)
            reopened.var_open_folder.set(False)
            self.assertTrue(reopened._save_config_from_ui(), reopened.var_status_detail.get())
            self.assertFalse(self.new_app().var_open_folder.get())
            warning.assert_not_called()

    def test_scaling_and_keyboard_access(self):
        app = self.gui
        app.geometry("920x660")
        original_scaling = app.tk.call("tk", "scaling")
        app.deiconify()
        try:
            app._refresh_ready_state()
            for percent in (100, 125, 150, 200):
                app.tk.call("tk", "scaling", percent / 75)
                app.update()
                self.assertFalse(app.btn_cancel.winfo_ismapped())
                for target in (app.btn_start, app.btn_preview, app.btn_save, app.profile_box, app.txt_log):
                    self.assertTrue(target.winfo_ismapped())
                    target.focus_set()
                    app.update()
                    self.assertLessEqual(target.winfo_rootx() + target.winfo_width(), app.winfo_rootx() + app.winfo_width())
                    self.assertLessEqual(target.winfo_rooty() + target.winfo_height(), app.winfo_rooty() + app.winfo_height())
            with patch.object(app, "_start_download") as start:
                app.txt_urls.focus_set()
                app._shortcut_start(None)
                app.update()
            start.assert_called_once()
        finally:
            app.tk.call("tk", "scaling", original_scaling)
            app.withdraw()

    def test_guest_and_pending_request_never_prompt_for_session_on_open(self):
        from yt_downloader.account_ui import AccountPanel
        from tkinter import ttk
        from unittest.mock import Mock
        app = self.gui
        service = Mock()
        parent = ttk.Frame(app)
        with patch("tkinter.filedialog.askopenfilename", side_effect=AssertionError("automatic file selection")):
            AccountPanel(parent, service, "default", "Guest", parent.destroy)
            service.details.assert_not_called()
            service.details.return_value = dict(profile="editor", state="unlinked", can_use=False,
                channel="mcp", request_kind="connect", request_state="pending", request_id="request_demo",
                expires_at="2028-01-01T04:00:00Z")
            panel = AccountPanel(parent, service, "editor", "Editor", parent.destroy, "request_demo")
            self.assertFalse(any(panel.permissions_dict().values()))
            service.approve.assert_not_called()
            panel.deny()
            service.deny.assert_called_once_with("editor", "request_demo")

    def test_request_modes_and_unsaved_preview(self):
        app = self.gui
        app.var_bitrate.set("5000")
        app.var_subs.set(True)
        app.sub_lang_vars["hu"].set(True)
        for mode in ("video", "video_only", "audio", "subtitles", "video"):
            app.var_mode.set(mode)
            app._refresh_mode_ui()
            op, args = app.request()
            validate_request(op, args)
            self.assertEqual(args.get("bitrate_kbps"), 5000 if mode in ("video", "video_only") else None)
        with patch.object(app, "submit") as submit:
            app.preview()
        self.assertTrue(submit.call_args.args[1]["dry_run"])
        self.assertFalse((self.path.parent / "profiles.json").exists())
        self.assertTrue(app._save_config_from_ui(), app.var_status_detail.get())
        self.assertEqual(self.new_app().request()[1]["bitrate_kbps"], 5000)

    def test_revision_collision_does_not_replace_draft(self):
        app = self.gui
        other = self.new_app()
        app.var_bitrate.set("5000")
        self.assertTrue(app._save_config_from_ui(), app.var_status_detail.get())
        other.var_bitrate.set("5100")
        with patch("tkinter.messagebox.showerror") as warning:
            self.assertFalse(other._save_config_from_ui())
            warning.assert_not_called()
        self.assertEqual(other.var_bitrate.get(), "5100")
        self.assertEqual(app.media_values()["bitrate_kbps"], 5000)

    def test_local_switch_drops_private_callbacks_and_preserves_input(self):
        app = self.gui
        app.store.execute("create_profile", {"name": "editor", "revision": app.revision})
        app.load_profile("editor")
        self.assertEqual(app.profile, "editor")
        app._log("private sample")
        app.probe_tracks["audio_track_ids"] = ["audio_hu_2"]
        with patch("threading.Thread") as thread:
            app.call("probe", {}, lambda result: app._log("stale callback"))
        delayed = thread.call_args.kwargs["args"][-1]
        app.load_profile("default")
        delayed({})
        self.assertFalse(app.probe_tracks)
        self.assertEqual(app._get_urls(), ["https://youtu.be/YE7VzlLtp-4"])
        self.assertTrue(app.access()["guest"])
        self.assertNotIn("private sample", app.txt_log.get("1.0", "end"))
        self.assertNotIn("stale callback", app.txt_log.get("1.0", "end"))
        self.assertEqual(self.new_app().profile, "default")

    def test_large_language_draft_keeps_pinned_buttons_and_no_new_selection(self):
        app = self.gui
        app.extra_languages = ["ja", "pt-BR", *[f"en-x-{i}" for i in range(498)]]
        app.sync_languages()
        self.assertFalse(app.sub_lang_vars["ja"].get())
        self.assertIn("pt-BR", app.audio_choices.values())
        self.assertEqual(len(app.sub_lang_buttons), 9)
        self.assertEqual(len(app.sub_lang_vars), 509)
        self.assertTrue(app._save_config_from_ui(), app.var_status_detail.get())
        self.assertEqual(len(app.extra_languages), 500)
        app.settings_window("Languages")
        app.update_idletasks()

    def test_copy_and_probe_request(self):
        app = self.gui
        app.probe_urls = tuple(app._get_urls())
        app.probe_tracks["audio_track_ids"] = ["a_hu_commentary", "a_hu_main"]
        operation, args = app.request()
        self.assertNotIn("audio_lang", args)
        self.assertEqual(args["audio_track_ids"][0], "a_hu_commentary")
        self.assertEqual(powershell(["a b", "O'Neil & $x"]), "& 'a b' 'O''Neil & $x'")
        from yt_downloader.cli import parse, to_argv
        command = to_argv(operation, args)
        self.assertIn("--guest", command)
        self.assertEqual(parse(command[1:]), (operation, args))

    def test_tabs_open_and_job_list_is_scoped(self):
        app = self.gui
        with patch.object(app, "call") as call:
            app.jobs_panel()
            self.assertTrue(call.call_args.args[1]["guest"])
            app.probe_panel()
            self.assertEqual(call.call_args.args[0], "probe")
        app.media_panel()
        app.update_idletasks()
        app.forget_private()

    def test_close_only_cancels_owned_job_on_explicit_stop(self):
        app = self.gui
        app.downloading = True
        app.job = "job_01JK2VZ9"
        with patch.object(app, "destroy") as destroy, patch.object(app, "send_cancel") as stop:
            app.own_job = False
            app._request_close()
            destroy.assert_called_once()
            stop.assert_not_called()
            app.own_job = True
            with patch("tkinter.messagebox.askyesnocancel", return_value=False):
                app._request_close()
            stop.assert_called_once()
