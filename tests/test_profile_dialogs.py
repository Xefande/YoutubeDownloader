"""Profile naming and isolated, hidden YouTube consent panels."""
import gc
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from unittest.mock import Mock, patch

from yt_downloader.account_ui import AccountPanel
from yt_downloader.contracts import AppError, TOOLS, validate_schema
from yt_downloader.profile_ui import ADD_PROFILE, _checked_name, _profile_id, _profile_labels
from yt_downloader.ui_theme import configure_styles


class ProfileNameTests(unittest.TestCase):
    def test_automatic_names_match_the_existing_automation_schema(self):
        used = {"default"}
        for display, expected in (("Saját zenék", "sajat-zenek"), ("Sajat zenek", "sajat-zenek-2"),
                                  ("---_mix", "_mix"), ("desktop", "desktop-2"), ("日本語", "profile"),
                                  ("音乐", "profile-2"), ("---", "profile-3"), ("Dëfault", "default-2"),
                                  ("a" * 80, "a" * 48), ("a" * 79 + "b", "a" * 46 + "-2")):
            with self.subTest(display=display):
                name = _profile_id(display, used)
                self.assertEqual(name, expected)
                self.assertNotIn(name, used)
                validate_schema(TOOLS["create_profile"]["inputSchema"],
                                {"revision": "demo", "name": name, "display_name": display})
                used.add(name)

    def test_long_collisions_leave_room_for_every_digit(self):
        existing = {"x" * 48, *("x" * 46 + f"-{i}" for i in range(2, 10))}
        self.assertEqual(_profile_id("X" * 80, existing), "x" * 45 + "-10")

    def test_names_are_preserved_while_duplicates_are_compared_as_unicode(self):
        existing = {"default": "default", "my_id": "Saját zenék"}
        for value in (" saJÁt   zenék ", "Saja\u0301t zene\u0301k", "DEFAULT", "＋ Add profile...",
                      "x\rname", "a\x7fb", "a\x85b", "\u200b", "a\u2028b", "x" * 81):
            with self.subTest(value=value), self.assertRaises(AppError):
                _checked_name(value, existing)
        self.assertEqual(_checked_name("  音楽  🎧  ", existing), "音楽  🎧")
        self.assertEqual(_checked_name("SAJÁT ZENÉK", existing, "my_id"), "SAJÁT ZENÉK")

    def test_legacy_duplicates_and_command_collisions_remain_selectable(self):
        names = {"default": "default", "alpha": "Work", "beta": "work", "gamma": "Work  ·  alpha",
                 "old": "default", "command": ADD_PROFILE, "blank": "   ", "my_id": "Home"}
        labels = _profile_labels(names)
        self.assertEqual(len(set(labels + [ADD_PROFILE])), len(names) + 1)
        self.assertEqual(labels[0], "default")
        self.assertEqual(labels[-1], "Home")
        for name, display in names.items():
            self.assertEqual(_checked_name(display, names, name), display)


def descendants(parent):
    for child in parent.winfo_children():
        yield child
        yield from descendants(child)


class AccountDialogTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(gc.collect)
        self.addCleanup(lambda: setattr(self, "root", None))
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            if "display" in str(exc):
                self.skipTest(str(exc))
            raise
        self.root.withdraw()
        self.root.attributes("-alpha", 0)
        self.addCleanup(self.root.destroy)
        configure_styles(self.root)
        self.service = Mock()
        self.service.google_client.return_value = None
        self.changed = Mock()
        for target in ("tkinter.messagebox._show", "tkinter.filedialog.askopenfilename", "webbrowser.open",
                       "yt_downloader.google_channel.connect", "yt_downloader.browser_ui.launch"):
            guard = patch(target, side_effect=AssertionError("Unexpected external action"))
            mock = self.enterContext(guard)
            self.addCleanup(mock.assert_not_called)

    def panel(self, state="unlinked", *, request=None, pending=False):
        self.service.details.return_value = dict(
            profile="p", state=state, can_use=state == "linked", channel="mcp",
            request_state="pending" if pending else None, request_id="q_demo" if pending else None,
            request_kind="connect", expires_at="2030-01-02T03:04:05Z",
            method="off", browser="Automatic", google_channel=None,
            account_revision="demo", cli=True, mcp=True, cli_disconnect=True, mcp_disconnect=True)
        return AccountPanel(self.root, self.service, "p", "Video", self.changed, request)

    @staticmethod
    def labels(panel):
        return " ".join(w.cget("text") for w in descendants(panel) if isinstance(w, ttk.Label))

    @staticmethod
    def buttons(panel):
        return {w.cget("text"): w for w in descendants(panel) if isinstance(w, ttk.Button)}

    def assert_no_method_or_site_actions(self, panel):
        for text in ("Connection method", "Browser only", "Firefox sign-in"):
            self.assertNotIn(text, self.labels(panel))
        for button in ("Open YouTube", "YouTube Studio", "Open Firefox", "Firefox sign-in", "Browser only"):
            self.assertNotIn(button, self.buttons(panel))
        for box in (w for w in descendants(panel) if isinstance(w, ttk.Combobox)):
            self.assertEqual(str(box.cget("textvariable")), str(panel.browser))
            self.assertFalse(any("Firefox" in option or option == "Browser only" for option in box.cget("values")))

    def test_public_downloads_need_no_connection_or_prompt(self):
        default = AccountPanel(self.root, self.service, "default", "default", self.changed)
        self.assertIn("without a YouTube account", self.labels(default))
        self.assertFalse(self.buttons(default))
        self.service.details.assert_not_called()
        self.service.google_client.assert_not_called()
        panel = self.panel()
        self.assert_no_method_or_site_actions(panel)
        self.assertIn("unavailable", self.labels(panel).lower())
        self.assertNotIn("Continue with Google", self.buttons(panel))
        self.assertNotIn("Set up download access", self.buttons(panel))
        self.assertFalse(any(isinstance(w, ttk.Combobox) for w in descendants(panel)))
        self.buttons(panel)["Advanced"].invoke()
        self.assert_no_method_or_site_actions(panel)
        self.assertIn("Set up download access", self.buttons(panel))
        self.assertEqual(sum(isinstance(w, ttk.Combobox) for w in descendants(panel)), 1)
        self.assertFalse(panel.has_edits())
        self.service.execute.assert_not_called()
        self.service.approve.assert_not_called()

    def test_expanding_advanced_does_not_change_sign_in_browser_or_start_google(self):
        self.service.google_client.return_value = object()
        panel = self.panel()
        self.assertIn("Continue with Google", self.buttons(panel))
        panel.toggle_advanced()
        panel.browser.set("Edge")
        self.assert_no_method_or_site_actions(panel)
        self.assertIn("Continue with Google", self.buttons(panel))
        self.service.execute.assert_not_called()
        self.service.save_connection.assert_not_called()
        self.service.approve.assert_not_called()

    def test_profile_browser_and_permissions_reopen_after_save(self):
        panel = self.panel("linked")
        self.changed.side_effect = panel.refresh
        data = self.service.details.return_value
        data["session_method"] = "file"

        def save(profile, previous, mode, browser, choices):
            self.assertEqual((profile, mode), ("p", "file"))
            data.update(browser=browser, **choices)

        self.service.save_connection.side_effect = save
        panel.browser.set("Chrome")
        panel.flags["cli"].set(False)
        self.buttons(panel)["Save access"].invoke()
        self.assertIn("permissions saved", self.labels(panel))
        reopened = AccountPanel(self.root, self.service, "p", "Video", self.changed)
        self.assertEqual(reopened.browser.get(), "Chrome")
        self.assertFalse(reopened.flags["cli"].get())
        self.assertTrue(reopened.flags["mcp"].get())
        self.assertFalse(reopened.has_edits())

    def test_approval_preserves_unsaved_browser_for_explicit_save(self):
        panel = self.panel(pending=True)
        self.changed.side_effect = panel.refresh
        panel.browser.set("Chrome")
        data = self.service.details.return_value
        self.service.approve.side_effect = lambda *a, **kw: data.update(state="linked", request_state=None, **kw)
        with patch("tkinter.filedialog.askopenfilename", return_value="example.txt"), \
                patch("tkinter.messagebox.askyesno", return_value=True):
            panel.approve()
        self.assertEqual(panel.browser.get(), "Chrome")
        self.assertTrue(panel.has_edits())
        self.assertIn("still pending", self.labels(panel))

    def test_pending_settings_show_immediate_review_and_separate_permissions(self):
        panel = self.panel(pending=True)
        self.assert_no_method_or_site_actions(panel)
        self.assertIn("Choose session file (.txt)", self.buttons(panel))
        self.assertEqual(sum(isinstance(w, ttk.Combobox) for w in descendants(panel)), 1)
        self.assertEqual(sum(isinstance(w, ttk.Checkbutton) for w in descendants(panel)), 4)
        panel.flags["mcp_disconnect"].set(True)
        self.assertEqual(panel.permissions_dict(), dict(cli=False, mcp=False, cli_disconnect=False, mcp_disconnect=True))
        self.service.approve.assert_not_called()

    def test_pending_connection_does_not_inherit_automation_access_or_open_anything(self):
        panel = self.panel("linked", request="q_demo", pending=True)
        self.assertEqual(panel.permissions_dict(), dict(cli=False, mcp=False, cli_disconnect=False, mcp_disconnect=False))
        self.assertIn("MCP", self.labels(panel))
        self.assertIn("q_demo", self.labels(panel))
        self.assertIn("unverified", self.labels(panel))
        self.assertNotIn("Open Firefox", self.buttons(panel))
        self.assertIn("Choose session file (.txt)", self.buttons(panel))
        self.service.approve.assert_not_called()
        self.assertFalse(any(isinstance(w, ttk.Combobox) for w in descendants(panel)))
        self.assertNotIn("Continue with Google", self.buttons(panel))
        self.buttons(panel)["Reject"].invoke()
        self.service.deny.assert_called_once_with("p", "q_demo")
        self.changed.assert_called_once()

    def test_review_requires_explicit_consent_for_the_selected_permissions(self):
        panel = self.panel(pending=True)
        panel.flags["mcp"].set(True)
        with patch("tkinter.filedialog.askopenfilename", return_value="example.txt"), \
                patch("tkinter.messagebox.askyesno", side_effect=[False, True]) as consent:
            panel.approve()
            self.service.approve.assert_not_called()
            self.assertEqual(consent.call_args.kwargs["default"], "no")
            panel.approve()
        self.service.approve.assert_called_once_with("p", "q_demo", Path("example.txt"),
                                                     choice_revision=None,
                                                     cli=False, mcp=True, cli_disconnect=False, mcp_disconnect=False)
        self.changed.assert_called_once()

    def test_expired_session_offers_renewal_instead_of_an_invalid_new_connection(self):
        panel = self.panel("expired")
        buttons = self.buttons(panel)
        self.assertIn("Disconnect", buttons)
        self.assertNotIn("Set up download access", buttons)
        buttons["Renew"].invoke()
        operation, args, context = self.service.execute.call_args.args
        self.assertEqual(operation, "account_renew")
        self.assertEqual(context, {"channel": "gui"})
        self.assertEqual(args["account_revision"], "demo")
        self.assertEqual(args["profile"], "p")

    def test_wrong_request_cannot_be_approved_and_service_errors_hide_private_details(self):
        panel = self.panel(request="q_other", pending=True)
        self.assertNotIn("Choose session file (.txt)", self.buttons(panel))
        self.service.details.side_effect = OSError("private detail")
        panel.refresh()
        self.assertNotIn("private detail", self.labels(panel))
        self.assertIn("Try again", self.buttons(panel))
        self.service.approve.assert_not_called()
