"""Real hidden Tk and isolated Windows storage. Browser and Google responses are synthetic."""
import gc
import os
import tempfile
import threading
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from unittest.mock import Mock, patch

from yt_downloader import app_paths, channel_ui, consent, google_channel
from yt_downloader.account_service import AccountService
from yt_downloader.contracts import AppError
from yt_downloader.profile_store import locked

CLIENT = {"client_id": "test-client.apps.googleusercontent.com", "client_secret": "local-test-only"}
CHANNEL = {"id": "UC" + "t" * 22, "title": "Synthetic channel"}
CONNECTION = google_channel.Connection(CHANNEL, CLIENT["client_id"], "refresh-fixture")


def button(parent, label):
    def descendants(widget):
        for child in widget.winfo_children():
            yield child
            yield from descendants(child)

    match, = [w for w in descendants(parent) if isinstance(w, ttk.Button) and w.cget("text") == label]
    return match


@unittest.skipUnless(os.name == "nt", "Windows DPAPI and desktop required")
class ChannelUiTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app_paths, "DEFAULT_CONFIG_PATH", self.home / "missing"))
        self.enterContext(patch.object(app_paths, "APP_DIR", self.home))
        self.enterContext(patch.object(google_channel, "publisher_client", return_value=None))
        for target in ("socket.socket.connect", "webbrowser.open", "os.startfile", "subprocess.Popen"):
            guard = self.enterContext(patch(target, side_effect=AssertionError(target)))
            self.addCleanup(guard.assert_not_called)
        self.browser = self.enterContext(patch.object(channel_ui, "open_google", return_value=True))
        self.connect = self.enterContext(patch.object(google_channel, "connect", return_value=CONNECTION))
        self.service = AccountService(self.home)
        store = self.service.store
        store.execute("create_profile", dict(name="studio", revision=store.execute("profiles", {})["revision"]))
        self.instance = store.resolve_gui("studio")[1]
        self.client = google_channel.restore_client(CLIENT)
        self.root = tk.Tk()
        self.root.attributes("-alpha", 0)
        self.root.withdraw()
        self.addCleanup(self.close)
        self.errors = []
        self.root.report_callback_exception = lambda _, exc, tb: self.errors.append(exc)

    def close(self):
        self.root.destroy()
        self.panel = self.root = None
        gc.collect()
        if self.errors:
            raise self.errors[0]

    def show(self, configured=True):
        if configured:
            self.service.configure_google(self.client)
        self.panel = channel_ui.ChannelPanel(self.root, self.service, "studio", None)
        self.panel.pack()

    def test_unconfigured_build_offers_no_cloud_setup(self):
        self.show(configured=False)
        self.assertFalse(self.panel.row.winfo_children())
        self.assertNotIn("Google Cloud", self.panel.message.cget("text"))
        self.connect.assert_not_called()

    def test_configured_client_survives_reopen_in_protected_store(self):
        self.show()
        self.assertEqual(AccountService(self.home).google_client(), self.client)
        self.assertNotIn(CLIENT["client_secret"].encode(), self.service.vault.path.read_bytes())
        self.assertTrue(button(self.panel, "Continue with Google").instate(["!disabled"]))
        self.service.configure_google(None)
        self.assertIsNone(AccountService(self.home).google_client())
        self.connect.assert_not_called()

    def test_connect_and_unlink_without_download_grants(self):
        self.show()
        before = self.service.details("studio")

        def connect(client, open_url, token):
            open_url("https://accounts.google.com/synthetic")
            return CONNECTION

        self.connect.side_effect = connect
        button(self.panel, "Continue with Google").invoke()
        timer = self.root.after(3000, self.root.quit)

        def watch():
            if self.panel.token is None:
                self.root.quit()
            else:
                self.root.after(20, watch)

        self.root.after(20, watch)
        self.root.mainloop()
        self.root.after_cancel(timer)
        self.browser.assert_called_once_with("https://accounts.google.com/synthetic", "Chrome", None)
        self.assertIn(CHANNEL["title"], self.panel.message.cget("text"))
        self.assertIn("Checked at", self.panel.message.cget("text"))
        saved = AccountService(self.home).details("studio")
        self.assertTrue(saved["google_revision"])
        self.assertEqual(saved, dict(before, google_channel=CHANNEL, google_revision=saved["google_revision"]))
        self.assertFalse(saved["can_use"])
        self.assertNotIn(CHANNEL["id"].encode(), self.service.vault.path.read_bytes())
        for channel in ("gui", "cli", "mcp"):
            context = dict(channel=channel, client_id="tester", account_profiles={"studio": self.instance})
            with self.assertRaises(AppError) as error:
                self.service.access(dict(profile="studio", require_account=True), self.instance, context)
            self.assertEqual(error.exception.code, "AUTH_REQUIRED")
            self.assertIn("download session", error.exception.message)
            self.assertIn("does not grant download access", error.exception.action)
            self.assertNotIn(CHANNEL["title"], str(error.exception.as_dict()))
        button(self.panel, "Unlink channel").invoke()
        cleared = self.service.details("studio")
        self.assertNotEqual(cleared["google_revision"], saved["google_revision"])
        self.assertEqual(cleared, dict(before, google_revision=cleared["google_revision"]))
        with self.assertRaises(AppError) as fail:
            self.service.set_channel("studio", None, CONNECTION, instance=self.instance)
        self.assertEqual(fail.exception.code, "CONFLICT")
        self.assertIsNone(self.service.details("studio")["google_channel"])
        self.assertTrue(self.service.set_channel("studio", None, CONNECTION, instance=self.instance,
                                                 revision=cleared["google_revision"]))

    def test_long_browser_wait_exchange_cancel_and_retry(self):
        self.show()
        clock = Mock()
        clock.monotonic.return_value = 100
        with patch.object(consent, "time", clock), patch.object(channel_ui.threading, "Thread"):
            button(self.panel, "Continue with Google").invoke()
            token = self.panel.token
            waiting = self.panel.message.cget("text")
            self.assertNotRegex(waiting, r"\d+:\d{2}")

            def poll():
                self.panel.after_cancel(self.panel.timer)
                self.panel.poll(token, self.panel.results)

            clock.monotonic.return_value = 86400
            poll()
            self.assertFalse(token.is_set())
            self.assertEqual(self.panel.message.cget("text"), waiting)
            token.exchanging.set()
            poll()
            self.assertIn("Checking your channel", self.panel.message.cget("text"))
            button(self.panel, "Cancel").invoke()
            self.assertTrue(token.is_set())
            self.assertIsNone(self.panel.timer)
            button(self.panel, "Continue with Google").invoke()
            retry = self.panel.token
            self.assertFalse(retry.is_set())
            self.assertEqual(self.panel.message.cget("text"), waiting)
            self.panel.destroy()
            self.assertTrue(retry.is_set())
            self.assertIsNone(self.panel.timer)
            self.assertIsNone(self.panel.channel)

    def test_late_browser_result_after_cancel_or_destroy_is_ignored(self):
        for action in ("cancel", "destroy"):
            with self.subTest(action=action):
                self.show()
                entered, release, exited = threading.Event(), threading.Event(), threading.Event()

                def delayed(*args):
                    entered.set()
                    release.wait(3)
                    return CONNECTION

                worker = channel_ui._connect

                def tracked(*args):
                    try:
                        worker(*args)
                    finally:
                        exited.set()

                self.connect.side_effect = delayed
                with patch.object(channel_ui, "_connect", tracked):
                    button(self.panel, "Continue with Google").invoke()
                    try:
                        self.assertTrue(entered.wait(2))
                        token = self.panel.token
                        if action == "cancel":
                            button(self.panel, "Cancel").invoke()
                        else:
                            self.panel.destroy()
                        self.assertTrue(token.is_set())
                        self.assertIsNone(self.panel.timer)
                    finally:
                        release.set()
                        self.assertTrue(exited.wait(3))
                self.assertIsNone(self.service.details("studio")["google_channel"])
                self.assertFalse(token.committed)
                if self.panel.winfo_exists():
                    self.panel.destroy()

    def test_upload_check_rotates_only_current_grant_and_rejects_late_unlink(self):
        self.show()
        revision = self.service.set_channel("studio", None, CONNECTION, instance=self.instance)
        next_grant = google_channel.Connection(CHANNEL, self.client.client_id, "replacement")

        def verify(rev, lock=None):
            return self.service.check_upload("studio", self.instance, lock, rev,
                                             "https://youtu.be/abcdefghijk", consent.Consent(None))

        with patch.object(google_channel, "recheck", return_value=next_grant) as remote:
            with self.assertRaises(AppError):
                verify(revision, "wrong-lock")
            remote.assert_not_called()
            updated = verify(revision)
            self.assertNotEqual(updated, revision)
            self.assertEqual(self.service.saved_channel("studio", self.instance, updated), next_grant)
            self.assertFalse(self.service.details("studio")["can_use"])
            with self.assertRaises(AppError):
                verify(revision)
            remote.assert_called_once()

            def unlink(*args, **kwargs):
                self.service.set_channel("studio", CHANNEL, None, instance=self.instance, revision=updated)
                return next_grant

            remote.side_effect = unlink
            with self.assertRaises(AppError) as caught:
                verify(updated)
            self.assertEqual(caught.exception.code, "CONFLICT")
            self.assertIsNone(self.service.details("studio")["google_channel"])

    def test_slow_check_cannot_replace_newer_grant_for_same_channel(self):
        self.show()
        revision = self.service.set_channel("studio", None, CONNECTION, instance=self.instance)
        next_grant = google_channel.Connection(CHANNEL, self.client.client_id, "replacement")
        latest = self.service.set_channel("studio", CHANNEL, next_grant, instance=self.instance, revision=revision)
        for stale in (CONNECTION, None):
            with self.assertRaises(AppError) as fail:
                self.service.set_channel("studio", CHANNEL, stale, instance=self.instance, revision=revision)
            self.assertEqual(fail.exception.code, "CONFLICT")
        self.assertEqual(self.service.saved_channel("studio", self.instance, latest), next_grant)
        self.service.configure_google(None)
        with self.assertRaises(AppError) as fail:
            self.service.set_channel("studio", CHANNEL, CONNECTION, instance=self.instance, revision=latest)
        self.assertEqual(fail.exception.code, "CONFLICT")
        self.assertEqual(self.service.saved_channel("studio", self.instance, latest), next_grant)

    def test_busy_unlink_never_sleeps_on_tk_thread(self):
        self.show()
        revision = self.service.set_channel("studio", None, CONNECTION, instance=self.instance)
        self.panel._saved(CHANNEL, revision)
        self.panel.render()
        with locked(self.home), patch("yt_downloader.profile_store.time.sleep", side_effect=AssertionError):
            button(self.panel, "Unlink channel").invoke()
        self.assertIn("busy", self.panel.message.cget("text"))
        self.assertEqual(self.service.saved_channel("studio", self.instance, revision), CONNECTION)
        button(self.panel, "Unlink channel").invoke()
        self.assertIsNone(self.service.details("studio")["google_channel"])

    def test_unicode_channel_titles_round_trip_without_direction_overrides(self):
        for title in ("a\u202eb", "a\u2028b", "a\nb"):
            self.assertFalse(google_channel.valid_title(title))
        channel = dict(CHANNEL, title="Video\u00a0Studio \U0001f469\u200d\U0001f4bb")
        connection = google_channel.Connection(channel, CLIENT["client_id"], "refresh-fixture")
        self.show()
        revision = self.service.set_channel("studio", None, connection, instance=self.instance)
        self.assertEqual(self.service.saved_channel("studio", self.instance, revision), connection)

    def test_cancel_after_commit_reports_saved_channel(self):
        self.show()
        committed = threading.Event()
        save = self.service.set_channel

        def notify(*args, **kwargs):
            revision = save(*args, **kwargs)
            committed.set()
            return revision

        with patch.object(self.service, "set_channel", notify):
            button(self.panel, "Continue with Google").invoke()
            self.assertTrue(committed.wait(3))
            # The worker committed but Tk has not consumed the result queue yet.
            with patch.object(self.service, "details", side_effect=AssertionError("Must not reopen the vault")):
                button(self.panel, "Cancel").invoke()
                if self.panel.token:
                    self.root.after(200, self.root.quit)
                    self.root.mainloop()
        self.assertEqual(self.panel.channel, CHANNEL)
        self.assertIsNone(self.panel.timer)
        self.assertFalse(self.service.details("studio")["can_use"])
