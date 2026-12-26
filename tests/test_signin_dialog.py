"""Drive the real modal review without starting a browser or accessing a user profile."""
import gc
import os
import threading

import tkinter as tk
import unittest
from tkinter import ttk
from unittest.mock import ANY, Mock, call, patch

from yt_downloader.account_ui import AccountPanel


def widgets(parent):
    for child in parent.winfo_children():
        yield child
        yield from widgets(child)


@unittest.skipUnless(os.name == "nt", "Windows desktop required")
class SignInDialogTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(gc.collect)
        self.addCleanup(lambda: setattr(self, "panel", None))
        self.addCleanup(lambda: setattr(self, "root", None))
        self.launch = self.enterContext(patch("yt_downloader.signin_ui.SignInWindow"))
        for target in ("subprocess.Popen", "webbrowser.open", "socket.socket.connect",
                       "yt_downloader.windows_hello.verify", "tkinter.messagebox._show"):
            guard = self.enterContext(patch(target, side_effect=AssertionError(target)))
            self.addCleanup(guard.assert_not_called)
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.root.attributes("-alpha", 0)
        self.root.update_idletasks()
        self.accounts = Mock()
        self.accounts.details.return_value = dict(request_id="q_demo", request_state="pending",
                                                   request_kind="connect", channel="mcp",
                                                   expires_at="2099-01-01T00:00:00Z", state="unlinked")
        self.changed = Mock()
        self.panel = AccountPanel(self.root, self.accounts, "studio", "Studio", self.changed, "q_demo")
        self.panel.flags["cli"].set(True)
        self.panel.flags["mcp_disconnect"].set(True)
        self.login = self.launch.return_value
        self.login.running.return_value = True

    def review(self, action):
        errors = []

        def drive():
            dialog = self.root.grab_current()
            try:
                self.assertIsInstance(dialog, tk.Toplevel)
                controls = {w.cget("text"): w for w in widgets(dialog) if isinstance(w, ttk.Button)}
                if not action(dialog, controls):
                    self.root.after(40, drive)
            except Exception as exc:
                errors.append(exc)
                if dialog:
                    dialog.destroy()

        def timeout():
            errors.append(AssertionError("Review did not finish in time"))
            for child in self.root.winfo_children():
                if isinstance(child, tk.Toplevel):
                    child.destroy()

        timer = self.root.after(4000, timeout)
        self.root.after(20, drive)
        self.panel.sign_in()
        self.root.after_cancel(timer)
        if errors:
            raise errors[0]
        self.assertEqual(self.launch.call_args_list[0],
                         call(self.accounts, "studio", "q_demo", cancellation=ANY))

    def test_confirm_only_after_browser_closes(self):
        def confirm(dialog, controls):
            button = controls["Confirm & link"]
            if not self.login.running.called:
                return False
            if self.login.running.return_value:
                self.assertTrue(button.instate(["disabled"]))
                button.invoke()
                self.login.running.return_value = False
                return False
            self.accounts.approve_sign_in.assert_not_called()
            if button.instate(["disabled"]):
                return False
            button.invoke()
            return True

        self.review(confirm)
        flags = dict(cli=True, mcp=False, cli_disconnect=False, mcp_disconnect=True)
        self.accounts.approve_sign_in.assert_called_once_with("studio", "q_demo", self.login,
                                                            choice_revision=None,
                                                            cancellation=self.launch.call_args.kwargs["cancellation"],
                                                            **flags)
        self.assertTrue(self.panel.approved)
        self.assertEqual(self.panel.saved_flags, flags)
        self.changed.assert_called_once_with()

    def assert_cancelled(self):
        self.changed.assert_not_called()
        self.assertFalse(self.panel.approved)
        self.assertFalse(any(self.panel.saved_flags.values()))

    def test_cancel_while_running(self):
        closed = threading.Event()
        self.login.close.side_effect = closed.set

        def cancel(dialog, controls):
            if not self.login.running.called:
                return False
            controls["Cancel"].invoke()
            self.assertFalse(dialog.winfo_exists())
            return True

        self.review(cancel)
        self.assertTrue(self.launch.call_args.kwargs["cancellation"].is_set())
        self.assertTrue(closed.wait(2))
        self.accounts.approve_sign_in.assert_not_called()
        self.assert_cancelled()

    def test_failed_approval_hides_native_error(self):
        self.login.running.return_value = False
        self.accounts.approve_sign_in.side_effect = RuntimeError("PRIVATE_FIXTURE_ERROR")

        def confirm_then_close(dialog, controls):
            if "Close" in controls:
                text = " ".join(w.cget("text") for w in widgets(dialog) if isinstance(w, ttk.Label))
                self.assertIn("Could not verify", text)
                self.assertNotIn("PRIVATE_FIXTURE_ERROR", text)
                controls["Close"].invoke()
                return True
            if controls["Confirm & link"].instate(["!disabled"]):
                controls["Confirm & link"].invoke()
            return False

        self.review(confirm_then_close)
        self.accounts.approve_sign_in.assert_called_once()
        self.changed.assert_not_called()
        self.assertFalse(self.panel.approved)


    def test_escape_during_browser_startup(self):
        started = threading.Event()
        release = threading.Event()
        cleaned = threading.Event()
        self.login.close.side_effect = cleaned.set

        def blocked_start(*args, **kwargs):
            started.set()
            release.wait(5)
            return self.login

        def escape(dialog, controls):
            if not started.is_set():
                return False
            dialog.focus_force()
            # Deliver Escape after the native focus change. Synchronously
            # destroying the window during that transition can crash Tk 8.6.
            dialog.after_idle(lambda: dialog.event_generate("<Escape>", when="tail"))
            return True

        self.launch.side_effect = blocked_start
        try:
            self.review(escape)
            self.assertTrue(self.launch.call_args.kwargs["cancellation"].is_set())
        finally:
            release.set()
        self.assertTrue(cleaned.wait(2))
        self.accounts.approve_sign_in.assert_not_called()
        self.assert_cancelled()

    def test_window_close_during_verification(self):
        started = threading.Event()
        release = threading.Event()
        finished = threading.Event()
        self.login.running.return_value = False

        def blocked_check(*args, **kwargs):
            started.set()
            release.wait(5)
            finished.set()

        def close(dialog, controls):
            if not started.is_set():
                if controls["Confirm & link"].instate(["!disabled"]):
                    controls["Confirm & link"].invoke()
                return False
            dialog.tk.call(dialog.protocol("WM_DELETE_WINDOW"))
            self.assertFalse(dialog.winfo_exists())
            return True

        self.accounts.approve_sign_in.side_effect = blocked_check
        try:
            self.review(close)
            token = self.accounts.approve_sign_in.call_args.kwargs["cancellation"]
            self.assertIs(token, self.launch.call_args.kwargs["cancellation"])
            self.assertTrue(token.is_set())
            self.assertFalse(finished.is_set())
        finally:
            release.set()
        self.assertTrue(finished.wait(2))
        self.root.update()
        self.assert_cancelled()
