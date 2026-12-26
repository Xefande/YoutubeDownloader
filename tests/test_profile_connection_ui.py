import gc
import os
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

from yt_downloader import app_paths, channel_ui, google_channel
from yt_downloader.account_ui import AccountPanel
from yt_downloader.contracts import AppError
from yt_downloader.ui import App


def descendants(parent):
    for child in parent.winfo_children():
        yield child
        yield from descendants(child)


@unittest.skipUnless(os.name == "nt", "Windows profile settings")
class ProfileConnectionTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(folder) / "legacy.json"
        self.enterContext(patch.object(app_paths, "DEFAULT_CONFIG_PATH", self.path))
        self.launch = self.enterContext(patch("yt_downloader.browser_ui.launch"))
        self.enterContext(patch.object(app_paths, "APP_DIR", self.path.parent))
        self.enterContext(patch.object(google_channel, "publisher_client", return_value=None))
        self.connect = self.enterContext(patch.object(google_channel, "connect"))
        self.open_google = self.enterContext(patch.object(channel_ui, "open_google", return_value=True))
        for target in ("webbrowser.open", "os.startfile", "socket.socket.connect", "tkinter.filedialog.askopenfilename",
                       "tkinter.messagebox._show"):
            guard = self.enterContext(patch(target, side_effect=AssertionError(target)))
            self.addCleanup(guard.assert_not_called)
        initialize = tk.Toplevel.__init__

        def hidden(dialog, master=None, **kwargs):
            initialize(dialog, master, **kwargs)
            dialog.attributes("-alpha", 0)

        self.enterContext(patch.object(tk.Toplevel, "__init__", hidden))
        self.addCleanup(self.close_app)
        self.start_app()
        for name in ("studio", "other"):
            self.app.store.execute("create_profile", {"name": name, "revision": self.app.revision})
            self.assertTrue(self.app.load_profile(name))

    def close_app(self):
        self.app.destroy()
        self.app = None
        gc.collect()

    def start_app(self):
        self.app = App(hidden=True, config_path=self.path)
        self.app.withdraw()

    def settings(self, profile):
        self.assertTrue(self.app.load_profile(profile))
        self.window = self.app.settings_window("YouTube")
        panel, = [w for w in descendants(self.window) if isinstance(w, AccountPanel)]
        self.assertEqual(panel.profile, profile)
        return panel

    def save(self):
        button, = [w for w in descendants(self.window) if isinstance(w, ttk.Button) and w.cget("text") == "Save"]
        button.invoke()
        self.assertFalse(self.window.winfo_exists())
        self.launch.assert_not_called()

    def select(self, box, value):
        box.current(box.cget("values").index(value))
        box.event_generate("<<ComboboxSelected>>")

    def guest(self, browser):
        self.assertEqual(self.app.youtube_browser, browser)
        self.assertEqual(self.app.identity.get(), "Guest")
        self.assertFalse(self.app.use_account.get())
        self.assertIsNone(self.app.account_revision)
        self.assertFalse(self.app.service.accounts.details(self.app.profile)["can_use"])

    def browser_box(self, panel):
        box, = [w for w in descendants(panel) if isinstance(w, ttk.Combobox)]
        self.assertEqual(str(box.cget("textvariable")), str(panel.browser))
        self.assertNotIn("Firefox", box.cget("values"))
        return box

    def button(self, panel, label):
        button, = [w for w in descendants(panel) if isinstance(w, ttk.Button) and w.cget("text") == label]
        return button

    def test_profiles_do_not_request_a_second_age_confirmation(self):
        for name in ("default", "studio"):
            self.assertTrue(self.app.load_profile(name))
            self.window = self.app.settings_window("Profiles")
            self.assertFalse(any(isinstance(w, ttk.Checkbutton) and w.cget("text") == "I am 18 or older"
                                 for w in descendants(self.window)))
            self.save()
        self.connect.assert_not_called()
        self.open_google.assert_not_called()

    def test_changing_only_the_browser_does_not_rewrite_unrelated_settings(self):
        panel = self.settings("studio")
        panel.toggle_advanced()
        self.select(self.browser_box(panel), "Chrome")
        with patch.object(self.app, "_save_config_from_ui", return_value=False) as save_media:
            self.save()
        save_media.assert_not_called()
        self.guest("Chrome")
        self.connect.assert_not_called()

    def test_default_has_no_external_actions(self):
        panel = self.settings("default")
        self.assertFalse(any(isinstance(w, (ttk.Button, ttk.Combobox)) for w in descendants(panel)))
        self.guest("Automatic")
        self.connect.assert_not_called()
        self.open_google.assert_not_called()
        self.save()

    def test_selecting_a_personal_profile_keeps_youtube_tab_open(self):
        self.app.attributes("-alpha", 0.0)
        self.app.deiconify()
        self.app.update()
        self.settings("default")
        self.window.update()
        box, = [w for w in descendants(self.window) if isinstance(w, tk.Listbox)]
        self.assertTrue(box.winfo_ismapped())
        box.selection_clear(0, "end")
        box.selection_set(self.app.profile_ids.index("studio"))
        box.event_generate("<ButtonRelease-1>")
        self.app.update()
        self.assertEqual(self.app.profile, "studio")
        panel, = [w for w in descendants(self.app) if isinstance(w, AccountPanel)]
        self.assertEqual(panel.profile, "studio")
        self.assertTrue(panel.winfo_manager())
        self.launch.assert_not_called()
        self.guest("Automatic")

    def link_session(self):
        accounts = self.app.service.accounts
        args = dict(profile="studio", account_revision=accounts.details("studio")["account_revision"],
                    idempotency_key="browser-pref")
        request = accounts.execute("account_connect", args, {"channel": "gui"})
        with patch("yt_downloader.account_service.read_source", return_value=("synthetic", 0)), \
                patch("yt_downloader.account_check.check_session"):
            accounts.approve("studio", request["request_id"], "fixture", cli=True, mcp=True)
        return accounts

    def test_age_denial_opens_download_settings_without_triggering_google_or_studio(self):
        from yt_downloader.media_probe import sanitized
        ui = self.app
        self.assertTrue(ui.load_profile("other"))
        ui.txt_urls.insert("1.0", "https://youtu.be/abc_123-XYZ")
        ui.update()
        with patch.object(ui, "call") as call, patch.object(ui, "browser_download") as studio:
            ui.btn_start.invoke()
            call.call_args.args[-1](dict(status="failed", access_mode="guest", items=[],
                                         error=sanitized(Exception("Verify your age")).as_dict()))
            self.assertFalse(ui.btn_viewer.winfo_manager())
            self.assertEqual(ui.btn_access.cget("text"), "Download access")
            ui.btn_access.invoke()
            ui.update()
            panel, = [w for w in descendants(ui) if isinstance(w, AccountPanel)]
            self.assertEqual(panel.profile, "other")
            self.assertTrue(panel.more.winfo_manager())
            self.assertFalse(panel.pending)
            self.assertFalse(ui.use_account.get())
            panel.winfo_toplevel().destroy()
            self.connect.assert_not_called()
            studio.assert_not_called()
            self.launch.assert_not_called()

    def test_google_age_step_requires_an_approved_session_before_retrying_both_links(self):
        from yt_downloader.media_probe import sanitized
        ui = self.app
        self.assertTrue(ui.load_profile("studio"))
        urls = ["https://youtu.be/abc_123-XYZ", "https://youtu.be/abc_123-XYY"]
        ui.txt_urls.insert("1.0", "\n".join(urls))
        ui.update()
        denial = sanitized(Exception("Sign in to confirm your age")).as_dict()
        with patch.object(ui, "call") as call, patch.object(ui, "browser_download") as studio:
            ui.btn_start.invoke()
            self.assertTrue(call.call_args.args[1]["guest"])
            call.call_args.args[-1](dict(status="failed", access_mode="guest", items=[
                dict(index=i, status="failed", error=denial) for i in range(2)]))
            call.reset_mock()
            ui.btn_verify_age.invoke()
            self.assertEqual(self.launch.call_args.args[1:3], ("age", "Chrome"))
            self.launch.call_args.args[3](True)
            self.assertIn("Retry with account", ui.btn_start.cget("text"))
            self.assertFalse(ui.use_account.get())
            call.assert_not_called()
            ui.btn_start.invoke()
            self.assertIn("Download access needed", ui.lbl_status_badge.cget("text"))
            ui.btn_preview.invoke()
            ui._clear_log()
            ui._shortcut_start(None)
            self.assertIn("Retry with account", ui.btn_start.cget("text"))
            self.assertIn("Enable approved download access", ui.copy_request(mcp=True))
            call.assert_not_called()
            self.assertFalse(ui.use_account.get())
            # The owner approved download access while the verification page was open.
            accounts = self.link_session()
            ui.btn_start.invoke()
            call.assert_called_once()
            op, args, _ = call.call_args.args
            self.assertEqual((op, args["profile"], args["urls"]), ("download_batch", "studio", urls))
            self.assertEqual(args["account_revision"], accounts.details("studio")["account_revision"])
            self.assertTrue(args["require_account"])
            self.assertNotIn("guest", args)
            self.assertTrue(ui.use_account.get())
            studio.assert_not_called()

    def test_verified_viewer_retry_rechecks_access_without_reopening_google_or_retrying_as_guest(self):
        from yt_downloader.media_probe import sanitized
        ui = self.app
        self.assertTrue(ui.load_profile("studio"))
        urls = ["https://youtu.be/abc_123-XYZ", "https://youtu.be/abc_123-XYY"]
        ui.txt_urls.insert("1.0", "\n".join(urls))
        ui.update()
        denial = sanitized(Exception("Sign in to confirm your age")).as_dict()
        with patch.object(ui, "call") as call, patch.object(ui, "browser_download") as studio:
            ui.btn_start.invoke()
            call.call_args.args[-1](dict(status="failed", access_mode="guest", items=[
                dict(index=i, status="failed", error=denial) for i in range(len(urls))]))
            ui.update()
            self.assertIn("Retry with account", ui.btn_start.cget("text"))
            call.reset_mock()
            ui.btn_start.invoke()
            call.assert_not_called()
            self.assertIn("Download access needed", ui.lbl_status_badge.cget("text"))
            accounts = self.link_session()
            ui.btn_start.invoke()
            call.assert_called_once()
            op, args, _ = call.call_args.args
            self.assertEqual((op, args["profile"], args["urls"]), ("download_batch", "studio", urls))
            self.assertTrue(args["require_account"])
            self.assertFalse(args.get("guest"))
            self.assertEqual(args["account_revision"], accounts.details("studio")["account_revision"])
            studio.assert_not_called()
            self.launch.assert_not_called()

    def test_viewer_can_retry_the_whole_denied_batch_with_saved_access(self):
        from yt_downloader.media_probe import sanitized
        ui = self.app
        accounts = self.link_session()
        self.assertTrue(ui.load_profile("studio"))
        self.assertTrue(ui.use_account.get())
        ui.account_button.invoke()
        urls = ["https://youtu.be/abc_123-XYZ", "https://youtu.be/abc_123-XYY"]
        ui.txt_urls.insert("1.0", "\n".join(urls))
        ui.update()
        denial = sanitized(Exception("Sign in to confirm your age")).as_dict()
        with patch.object(ui, "call") as call, patch.object(ui, "browser_download") as studio:
            ui.btn_start.invoke()
            self.assertTrue(call.call_args.args[1]["guest"])
            call.call_args.args[-1](dict(status="failed", access_mode="guest", items=[
                dict(index=i, status="failed", error=denial) for i in range(len(urls))]))
            ui.update()
            self.assertTrue(ui.btn_viewer.winfo_manager())
            self.assertFalse(ui.btn_save_own.winfo_manager())
            call.reset_mock()
            ui.btn_viewer.invoke()
            call.assert_called_once()
            op, args, _ = call.call_args.args
            self.assertEqual((op, args["profile"], args["urls"]), ("download_batch", "studio", urls))
            self.assertTrue(args["require_account"])
            self.assertFalse(args.get("guest"))
            self.assertEqual(args["account_revision"], accounts.details("studio")["account_revision"])
            studio.assert_not_called()
            self.launch.assert_not_called()

    def test_mixed_batch_does_not_replay_other_links_with_an_account(self):
        from yt_downloader.media_probe import sanitized
        ui = self.app
        self.assertTrue(ui.load_profile("studio"))
        ui.txt_urls.insert("1.0", "https://youtu.be/abc_123-XYZ\nhttps://youtu.be/abc_123-XYY")
        ui.update()
        denial = sanitized(Exception("Sign in to confirm your age")).as_dict()
        with patch.object(ui, "call") as call:
            ui.btn_start.invoke()
            call.call_args.args[-1](dict(status="failed", access_mode="guest", items=[
                dict(index=0, status="failed", error=denial),
                dict(index=1, status="failed", error=AppError("NETWORK").as_dict())]))
            ui.btn_verify_age.invoke()
            self.launch.call_args.args[3](True)
            self.assertNotIn("Retry with account", ui.btn_start.cget("text"))
            self.assertFalse(ui.use_account.get())
            call.assert_called_once()

    def test_late_google_launch_cannot_arm_a_different_link_or_a_new_profile(self):
        from yt_downloader.media_probe import sanitized
        ui = self.app
        self.assertTrue(ui.load_profile("studio"))
        ui.txt_urls.insert("1.0", "https://youtu.be/abc_123-XYZ")
        ui.update()
        denial = sanitized(Exception("Sign in to confirm your age")).as_dict()
        with patch.object(ui, "call") as call:
            for change in ("url", "profile"):
                ui.btn_start.invoke()
                call.call_args.args[-1](dict(status="failed", access_mode="guest", items=[],
                                             error=denial))
                ui.btn_verify_age.invoke()
                callback = self.launch.call_args.args[3]
                if change == "url":
                    ui.txt_urls.delete("1.0", "end")
                    ui.txt_urls.insert("1.0", "https://youtu.be/abc_123-XYY")
                else:
                    self.assertTrue(ui.load_profile("other"))
                ui.update()
                callback(True)
                self.assertNotIn("Retry with account", ui.btn_start.cget("text"))
                self.assertFalse(ui.use_account.get())
            self.assertEqual(call.call_count, 2)

    def test_viewer_retry_cannot_follow_an_edit_different_profile_or_revoked_approval(self):
        from yt_downloader.media_probe import sanitized
        ui = self.app
        accounts = self.link_session()
        self.assertTrue(ui.load_profile("studio"))
        ui.account_button.invoke()
        ui.txt_urls.insert("1.0", "https://youtu.be/abc_123-XYZ")
        ui.update()
        with patch.object(ui, "call") as call, patch.object(ui, "browser_download") as studio:
            def expect_offer():
                ui.btn_start.invoke()
                call.call_args.args[-1](dict(status="failed", access_mode="guest", items=[],
                                             error=sanitized(Exception("Age restricted")).as_dict()))
                self.assertTrue(ui.viewer_choice())
                call.reset_mock()
            expect_offer()
            ui.txt_urls.delete("1.0", "end")
            ui.txt_urls.insert("1.0", "https://youtu.be/abc_123-XYY")
            ui.update()
            ui.download_as_viewer()
            call.assert_not_called()
            self.assertFalse(ui.use_account.get())
            expect_offer()
            self.assertTrue(ui.load_profile("other"))
            ui.download_as_viewer()
            call.assert_not_called()
            self.assertFalse(ui.use_account.get())
            self.assertTrue(ui.load_profile("studio"))
            ui.account_button.invoke()
            expect_offer()
            accounts.execute("account_disconnect", dict(profile="studio", account_revision=ui.account_revision),
                             {"channel": "gui"})
            ui.btn_viewer.invoke()
            op, args, _ = call.call_args.args
            self.assertEqual(op, "download")
            self.assertTrue(args["require_account"])
            self.assertNotIn("guest", args)
            self.assertEqual(ui.service.execute(op, args)["error"]["code"], "AUTH_REQUIRED")
            studio.assert_not_called()
            self.launch.assert_not_called()

    def test_change_browser_without_changing_or_revoking_download_access(self):
        accounts = self.link_session()
        before = accounts.details("studio")
        panel = self.settings("studio")
        self.select(self.browser_box(panel), "Edge")
        self.save()
        self.assertEqual(accounts.details("studio"), dict(before, browser="Edge"))
        self.assertEqual(self.app.youtube_browser, "Edge")
        self.assertTrue(self.app.use_account.get())
        self.assertTrue(self.app.load_profile("other"))
        self.guest("Automatic")

    def test_unlinking_channel_preserves_session_and_unsaved_permission_edits(self):
        accounts = self.link_session()
        before = accounts.details("studio")
        accounts.set_channel("studio", None, {"id": "UC" + "t" * 22, "title": "Synthetic channel"})
        panel = self.settings("studio")
        panel.flags["mcp"].set(False)
        self.button(panel, "Unlink channel").invoke()
        cleared = accounts.details("studio")
        # A new empty-slot revision rejects stale sign-ins without changing any media grants.
        self.assertTrue(cleared["google_revision"])
        self.assertEqual(cleared, dict(before, google_revision=cleared["google_revision"]))
        self.assertEqual(panel.data["google_revision"], cleared["google_revision"])
        self.assertTrue(panel.has_edits())
        self.assertFalse(panel.flags["mcp"].get())
        self.save()
        after = accounts.details("studio")
        self.assertTrue(after["cli"] and after["can_use"])
        self.assertFalse(after["mcp"])
        self.assertIsNone(after["google_channel"])

    def test_only_confirmed_disconnect_revokes_download_permissions(self):
        accounts = self.link_session()
        channel = {"id": "UC" + "t" * 22, "title": "Synthetic channel"}
        accounts.set_channel("studio", None, channel)
        before = accounts.details("studio")
        panel = self.settings("studio")
        with patch("tkinter.messagebox.askyesno", return_value=False) as prompt:
            self.button(panel, "Disconnect").invoke()
            self.assertEqual(prompt.call_args.kwargs["default"], "no")
            self.assertEqual(accounts.details("studio"), before)
            prompt.return_value = True
            self.button(panel, "Disconnect").invoke()
        result = accounts.details("studio")
        self.assertFalse(result["cli"] or result["mcp"])
        self.assertIsNone(result["session_method"])
        self.assertEqual(result["google_channel"], channel)
        self.assertIsNone(accounts.details("other")["session_method"])
        self.guest(before["browser"])

    def test_opening_studio_with_saved_browser_keeps_guest_after_restart(self):
        other = self.app.service.accounts.details("other")
        panel = self.settings("studio")
        panel.toggle_advanced()
        self.select(self.browser_box(panel), "Edge")
        self.save()
        self.guest("Edge")
        self.app.open_studio()
        self.assertEqual(self.launch.call_args.args[1:3], ("studio", "Edge"))
        self.launch.call_args.args[3](True)
        self.launch.reset_mock()
        self.guest("Edge")
        del panel
        self.close_app()
        self.start_app()
        panel = self.settings("studio")
        panel.toggle_advanced()
        self.assertEqual(self.browser_box(panel).get(), "Edge")
        self.guest("Edge")
        self.assertEqual(self.app.service.accounts.details("other"), other)
        self.connect.assert_not_called()
        self.save()

    def configure_channel(self):
        client = google_channel.restore_client({"client_id": "test-client.apps.googleusercontent.com",
                                                "client_secret": "local-test-only"})
        channel = {"id": "UC" + "t" * 22, "title": "Synthetic channel"}
        self.app.service.accounts.configure_google(client)
        self.recheck = self.enterContext(patch.object(google_channel, "recheck"))
        return client, google_channel.Connection(channel, client.client_id, "synthetic-refresh-grant-for-studio")

    def wait_for_channel(self, panel):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            self.app.update()
            if panel.channel_panel.token is None:
                return
            time.sleep(0.01)
        self.fail("Channel operation did not finish in time")

    def assert_private_guest_link(self, connection):
        accounts = self.app.service.accounts
        details = accounts.details("studio")
        self.assertEqual(details["google_channel"], connection.channel)
        self.assertFalse(details["can_use"] or details["cli"] or details["mcp"])
        instance = accounts.store.resolve_gui("studio")[1]
        for channel in ("cli", "mcp"):
            context = dict(channel=channel, client_id="tester", account_profiles={"studio": instance})
            status = accounts.execute("account_status", {"profile": "studio"}, context)
            self.assertFalse(status["can_use"])
            self.assertNotIn(connection.refresh_token, str(status))
        instance_record = accounts.vault.read()[instance]
        self.assertEqual(instance_record["google_grant"]["refresh_token"], connection.refresh_token)
        self.assertNotIn(connection.refresh_token, str(details))
        self.assertNotIn(connection.refresh_token.encode(), accounts.vault.path.read_bytes())

    def test_personal_profile_can_download_own_upload_without_a_google_client(self):
        self.assertTrue(self.app.load_profile("studio"))
        self.app.txt_urls.insert("1.0", "https://youtu.be/abc_123-XYZ")
        self.app.var_dry.set(True)
        self.app.update()
        self.assertEqual(self.app.btn_upload.cget("text"), "Check my upload")
        with patch("yt_downloader.studio_download.download", return_value=dict(dry_run=True)) as transfer:
            self.app.btn_upload.invoke()
            self.app.btn_upload.invoke()
            self.assertTrue(self.app.profile_busy())
            self.assertTrue(self.app.btn_settings.instate(["disabled"]))
            deadline = time.monotonic() + 5
            while self.app.upload_check and time.monotonic() < deadline:
                self.app.update()
                time.sleep(.01)
            transfer.assert_called_once()
            self.assertTrue(transfer.call_args.kwargs["dry_run"])
            self.assertEqual(self.app.lbl_status_badge.cget("text"), "Checked")
            self.assertFalse(self.app.profile_busy())
            self.assertFalse(self.app.btn_settings.instate(["disabled"]))
            self.connect.assert_not_called()
        self.assertTrue(self.app.load_profile("default"))
        self.assertFalse(self.app.btn_upload.winfo_manager())

    def test_private_grant_resumes_only_the_exact_desktop_request_without_studio(self):
        from yt_downloader import media_probe, owner_grant
        client, connection = self.configure_channel()
        accounts = self.app.service.accounts
        instance = accounts.store.resolve_gui("studio")[1]
        accounts.set_channel("studio", None, connection, instance=instance)
        self.assertTrue(self.app.load_profile("studio"))
        url = "https://youtu.be/abc_123-XYZ"
        self.app.txt_urls.insert("1.0", url)
        self.app.update()
        self.assertFalse(self.app.btn_upload.winfo_manager())
        self.recheck.return_value = connection, dict(channel_id=connection.channel["id"], width=1920, height=1080)
        transfer = self.enterContext(patch("yt_downloader.studio_download.download"))
        send = self.enterContext(patch.object(self.app, "call"))
        grant = self.enterContext(patch.object(owner_grant, "connect", return_value=dict(
            client_id=client.client_id, scope=owner_grant.SCOPE, access_token="fixture",
            expires_at=int(time.time()) + 3600)))
        def consent():
            controls = [w for w in descendants(self.app) if isinstance(w, ttk.Button)
                        and w.cget("text") == "Allow export with Google"]
            if controls:
                controls[0].invoke()
            elif time.monotonic() < deadline:
                self.app.after(20, consent)

        self.app.btn_start.invoke()
        op, first, done = send.call_args.args
        self.assertTrue(first["guest"])
        error = media_probe.sanitized(Exception("Private video.")).as_dict()
        done(dict(status="failed", access_mode="guest", items=[dict(index=0, status="failed", error=error)]))
        deadline = time.monotonic() + 5
        self.app.after(20, consent)
        def close_modal():
            for w in self.app.winfo_children():
                if isinstance(w, tk.Toplevel):
                    w.destroy()
        timer = self.app.after(5500, close_modal)
        while self.app.upload_check and time.monotonic() < deadline:
            self.app.update()
            time.sleep(.01)
        self.app.after_cancel(timer)
        grant.assert_called_once()
        self.assertEqual(send.call_count, 2)
        self.assertTrue(self.app.private_originals)
        self.assertTrue(self.app.use_account.get())
        self.assertEqual(send.call_args.args[:2], (op, dict(
            {k: v for k, v in first.items() if k != "guest"}, require_account=True,
            account_revision=self.app.account_revision)))
        transfer.assert_not_called()
        self.launch.assert_not_called()

    def linked_batch(self, count):
        client, connection = self.configure_channel()
        accounts = self.app.service.accounts
        instance = accounts.store.resolve_gui("studio")[1]
        accounts.set_channel("studio", None, connection, instance=instance)
        self.assertTrue(self.app.load_profile("studio"))
        self.assertFalse(self.app.account_revision)
        self.app.txt_urls.insert("1.0", "https://youtu.be/abc_123-XYZ\nhttps://youtu.be/YE7VzlLtp-4")
        self.app.update()
        self.batch_request = self.app.request()
        self.assertEqual(self.batch_request[0], "download_batch")
        self.assertTrue(self.batch_request[1]["guest"])
        self.inspect_batch = self.enterContext(patch("yt_downloader.owner_download.inspect_batch", return_value=count))
        self.authorize = self.enterContext(patch("yt_downloader.owner_ui.authorize", return_value=None))
        self.send = self.enterContext(patch.object(self.app, "call"))
        return client

    def run_batch_check(self):
        self.app.btn_start.invoke()
        deadline = time.monotonic() + 5
        while self.app.upload_check and time.monotonic() < deadline:
            self.app.update()
            time.sleep(.01)
        self.assertIsNone(self.app.upload_check)
        self.inspect_batch.assert_called_once()
        self.assertEqual(self.inspect_batch.call_args.args[5], tuple(self.batch_request[1]["urls"]))

    def test_mixed_batch_approves_once_and_reuses_saved_revision(self):
        from yt_downloader import owner_grant
        from yt_downloader.consent import Consent
        client = self.linked_batch(1)
        grant = self.enterContext(patch.object(owner_grant, "connect", return_value=dict(
            client_id=client.client_id, scope=owner_grant.SCOPE, access_token="fixture",
            expires_at=int(time.time()) + 3600)))

        def approve(parent, service, profile, instance, lock, data, **kwargs):
            return service.approve_originals(profile, instance, lock, data["google_revision"],
                                             data["account_revision"], Consent(None), self.fail)

        self.authorize.side_effect = approve
        self.run_batch_check()
        self.assertEqual(self.authorize.call_args.kwargs, dict(resume=True, batch_count=1))
        op, args = self.batch_request
        expected = dict(args)
        expected.pop("guest")
        revision = self.app.service.accounts.details("studio")["account_revision"]
        self.assertTrue(revision)
        expected.update(require_account=True, account_revision=revision)
        self.send.assert_called_once_with(op, expected, self.app.observe)
        self.app._download_finished("success", "Finished", "")
        self.send.reset_mock()
        self.app.btn_start.invoke()
        self.send.assert_called_once_with(op, expected, self.app.observe)
        self.inspect_batch.assert_called_once()
        self.authorize.assert_called_once()
        grant.assert_called_once()

    def test_public_batch_keeps_guest_without_rechecking(self):
        self.linked_batch(0)
        self.run_batch_check()
        self.send.assert_called_once_with(*self.batch_request, self.app.observe)
        self.authorize.assert_not_called()

    def test_cancelled_batch_approval_starts_no_job(self):
        self.linked_batch(1)
        self.run_batch_check()
        self.authorize.assert_called_once()
        self.send.assert_not_called()
        self.assertFalse(self.app.downloading)

    def test_edited_batch_cannot_resume_after_approval(self):
        self.linked_batch(1)

        def edit(*args, **kwargs):
            self.app.txt_urls.insert("end", "\nhttps://youtu.be/EXAMPLE0002")
            return "approved"

        self.authorize.side_effect = edit
        self.run_batch_check()
        self.authorize.assert_called_once()
        self.send.assert_not_called()
        self.assertFalse(self.app.downloading)

    def test_legacy_studio_action_checks_owner_but_is_hidden_for_linked_channels(self):
        _, connection = self.configure_channel()
        accounts = self.app.service.accounts
        instance = accounts.store.resolve_gui("studio")[1]
        accounts.set_channel("studio", None, connection, instance=instance)
        self.assertTrue(self.app.load_profile("studio"))
        self.assertTrue(self.app.channel_hint.winfo_manager())
        self.app.txt_urls.insert("1.0", "https://youtu.be/abc_123-XYZ")
        self.app.update()
        self.assertFalse(self.app.btn_upload.winfo_manager())
        self.recheck.assert_not_called()
        self.recheck.return_value = connection
        self.app.var_open_folder.set(False)
        destination = str(self.path.parent / "saved.mp4")
        transfer = self.enterContext(patch("yt_downloader.studio_download.download", return_value={
            "file_path": destination, "width": 1280, "height": 720, "has_audio": True}))
        self.app.open_studio()
        deadline = time.monotonic() + 5
        while self.app.upload_check and time.monotonic() < deadline:
            self.app.update()
            time.sleep(.01)
        self.assertEqual(self.recheck.call_args.kwargs, {"upload_id": "abc_123-XYZ"})
        self.assertEqual(transfer.call_args.args[0], "https://www.youtube.com/watch?v=abc_123-XYZ")
        self.assertIn(destination, self.app.txt_log.get("1.0", "end"))
        self.assertEqual(self.app.lbl_status_badge.cget("text"), "Video saved")
        transfer.reset_mock()
        self.assert_private_guest_link(connection)
        self.launch.reset_mock()
        self.recheck.side_effect = AppError("POLICY_DENIED", "Different uploader.")
        self.app.open_studio()
        deadline = time.monotonic() + 5
        while self.app.upload_check and time.monotonic() < deadline:
            self.app.update()
            time.sleep(.01)
        self.assertIn("Different uploader.", self.app.txt_log.get("1.0", "end"))
        transfer.assert_not_called()
        self.launch.assert_not_called()
        self.app.txt_urls.insert("end", "\nhttps://youtu.be/abc_123-XYY")
        self.app.update()
        self.assertFalse(self.app.btn_upload.winfo_manager())
        self.assertTrue(self.app.load_profile("other"))
        self.assertFalse(self.app.channel_hint.winfo_manager())

    def test_busy_owner_check_locks_link_and_cancellation_does_not_invoke_chrome(self):
        _, connection = self.configure_channel()
        accounts = self.app.service.accounts
        instance = accounts.store.resolve_gui("studio")[1]
        accounts.set_channel("studio", None, connection, instance=instance)
        self.assertTrue(self.app.load_profile("studio"))
        self.app.txt_urls.insert("1.0", "https://youtu.be/abc_123-XYZ")
        self.app.update()
        started, resume = threading.Event(), threading.Event()

        def slow(*args, **kwargs):
            started.set()
            resume.wait(4)
            return connection

        self.recheck.side_effect = slow
        transfer = self.enterContext(patch("yt_downloader.studio_download.download"))
        try:
            self.app.open_studio()
            self.assertTrue(started.wait(3))
            self.app.txt_urls.delete("1.0", "end")
            self.app.update()
            self.assertTrue(self.app._get_urls())
            self.app.btn_cancel.invoke()
            self.assertTrue(self.app.upload_check.is_set())
        finally:
            resume.set()
            for worker in threading.enumerate():
                if worker.name == "gui-upload-check":
                    worker.join(4)
        self.app.poll_application()
        self.assertIsNone(self.app.upload_check)
        self.assertFalse(self.app.downloading)
        transfer.assert_not_called()
        self.launch.assert_not_called()

    def test_explicit_google_sign_in_rechecks_saved_identity_across_restart(self):
        client, connection = self.configure_channel()
        channel = connection.channel

        def connect(configured, open_url, token):
            open_url("https://accounts.google.com/synthetic")
            return connection

        self.connect.side_effect = connect
        panel = self.settings("studio")
        self.connect.assert_not_called()
        self.open_google.assert_not_called()
        panel.toggle_advanced()
        self.select(self.browser_box(panel), "Edge")
        self.button(panel, "Continue with Google").invoke()
        self.wait_for_channel(panel)
        self.connect.assert_called_once()
        self.assertEqual(self.connect.call_args.args[0], client)
        self.open_google.assert_called_once()
        self.assertEqual(self.open_google.call_args.args[:2], ("https://accounts.google.com/synthetic", "Chrome"))
        self.assertTrue(self.app.channel_hint.winfo_manager())
        self.button(panel, "Unlink channel")
        self.save()
        del panel
        self.close_app()
        self.start_app()
        panel = self.settings("studio")
        self.connect.assert_called_once()
        self.open_google.assert_called_once()
        self.recheck.assert_not_called()
        accounts = self.app.service.accounts
        self.assert_private_guest_link(connection)
        self.assertIsNone(accounts.details("other")["google_channel"])
        self.assertIn(channel["title"], panel.channel_panel.message.cget("text"))
        self.guest("Edge")
        updated = google_channel.Connection(dict(channel, title="Renamed studio"), client.client_id,
                                            connection.refresh_token)
        self.recheck.return_value = updated
        self.button(panel, "Check channel").invoke()
        self.wait_for_channel(panel)
        self.recheck.assert_called_once()
        self.assertEqual(self.recheck.call_args.args[:2], (client, connection))
        self.assertIn(updated.channel["title"], panel.channel_panel.message.cget("text"))
        self.assert_private_guest_link(updated)
        self.button(panel, "Unlink channel").invoke()
        self.assertIsNone(accounts.details("studio")["google_channel"])
        instance = accounts.store.resolve_gui("studio")[1]
        self.assertNotIn("google_grant", accounts.vault.read().get(instance, {}))
        self.button(panel, "Continue with Google")
        self.connect.assert_called_once()
        self.open_google.assert_called_once()
        self.save()

    def test_failed_channel_checks_do_not_replace_saved_identity_or_grant_downloads(self):
        client, connection = self.configure_channel()
        self.connect.return_value = connection
        panel = self.settings("studio")
        self.button(panel, "Continue with Google").invoke()
        self.wait_for_channel(panel)
        self.recheck.return_value = google_channel.Connection(
            {"id": "UC" + "x" * 22, "title": "Another channel"}, client.client_id, connection.refresh_token)
        self.button(panel, "Check channel").invoke()
        self.wait_for_channel(panel)
        self.assert_private_guest_link(connection)
        self.assertEqual(panel.channel_panel.channel, connection.channel)
        self.recheck.side_effect = AppError("AUTH_REQUIRED", "Please reconnect.")
        self.button(panel, "Check channel").invoke()
        self.wait_for_channel(panel)
        self.assertEqual(self.recheck.call_count, 2)
        self.assertEqual(self.recheck.call_args.args[1], connection)
        self.assert_private_guest_link(connection)
        self.button(panel, "Reconnect")
        self.connect.assert_called_once()
        self.save()

    def test_legacy_channel_requires_explicit_reconnect(self):
        _, connection = self.configure_channel()
        accounts = self.app.service.accounts
        accounts.set_channel("studio", None, connection.channel)
        panel = self.settings("studio")
        self.recheck.assert_not_called()
        self.connect.assert_not_called()
        self.assertIn(connection.channel["title"], panel.channel_panel.message.cget("text"))
        self.connect.return_value = connection
        self.button(panel, "Reconnect").invoke()
        self.wait_for_channel(panel)
        self.connect.assert_called_once()
        self.button(panel, "Check channel")
        self.assert_private_guest_link(connection)
        self.save()

    def test_cancelled_recheck_cannot_publish_a_late_title_change(self):
        client, connection = self.configure_channel()
        self.connect.return_value = connection
        panel = self.settings("studio")
        self.button(panel, "Continue with Google").invoke()
        self.wait_for_channel(panel)
        entered, release = threading.Event(), threading.Event()

        workers = []

        def delayed(*args):
            workers.append(threading.current_thread())
            entered.set()
            release.wait(5)
            return google_channel.Connection(dict(connection.channel, title="Late response"),
                                             client.client_id, connection.refresh_token)

        self.recheck.side_effect = delayed
        self.button(panel, "Check channel").invoke()
        try:
            self.assertTrue(entered.wait(3))
            self.button(panel, "Cancel").invoke()
        finally:
            release.set()
            for worker in workers:
                worker.join(3)
                self.assertFalse(worker.is_alive())
        self.assert_private_guest_link(connection)
        self.assertEqual(panel.channel_panel.channel, connection.channel)
        self.save()
