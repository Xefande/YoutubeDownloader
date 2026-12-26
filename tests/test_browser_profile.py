"""Profile targeting never consumes a stored relaunch command as executable code."""
import os
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from yt_downloader import browser_profile, browser_windows, login_runtime


class BrowserProfileTests(unittest.TestCase):
    def setUp(self):
        self.path = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
        self.base = f'"{self.path}" --profile-directory='
        self.windows = Mock()
        self.windows.candidates.return_value = [(n, "Chrome") for n in range(10, 0, -1)]
        self.enterContext(patch.object(login_runtime, "_find", return_value=self.path))
        self.launch = self.enterContext(patch.object(login_runtime.subprocess, "Popen"))
        self.detect = self.enterContext(patch.object(browser_windows, "browser_for_window", return_value="Chrome"))
        self.lookup = self.enterContext(patch.object(browser_profile, "_properties", side_effect=self.properties))
        self.system = self.enterContext(patch.object(os, "startfile", create=True))

    def properties(self, hwnd):
        return f"Chrome.UserData.Profile{hwnd}", self.base + f'"Profile {hwnd}"', False

    def test_ten_windows_follow_the_latest_activation(self):
        for hwnd in (10, 2, 8, 1, 6, 9, 3, 5, 4, 7):
            self.windows.candidates.return_value.sort(key=lambda pair: pair[0] != hwnd)
            self.assertTrue(login_runtime.open_youtube("home", "Automatic", self.windows))
            self.assertEqual(self.lookup.call_args.args, (hwnd,))
            self.assertEqual(self.launch.call_args.args[0], [
                str(self.path), "--profile-directory=Profile " + str(hwnd), "https://www.youtube.com/"])
        self.assertEqual(self.launch.call_count, 10)
        self.system.assert_not_called()

    def test_allow_only_exact_profile_and_sanitized_link(self):
        self.lookup.side_effect = None
        self.lookup.return_value = ("Chrome", self.base + "Default", None)
        self.assertTrue(login_runtime.open_youtube("studio", "Chrome", self.windows))
        self.assertEqual(self.launch.call_args.args[0],
                         [str(self.path), "--profile-directory=Default", "https://studio.youtube.com/"])
        self.launch.reset_mock()
        self.assertFalse(login_runtime.open_youtube("https://www.youtube.com/watch?v=abc_123-XYZ&next=x",
                                                    "Automatic", self.windows))
        self.launch.assert_not_called()

    def test_reject_ambiguous_stale_or_nonstandard_multi_profile(self):
        self.lookup.side_effect = None
        model, line, _ = self.properties(10)
        for value in ((None, None, None), (model, "", False), ("Chrome", line, False),
                      (model, line + " --guest", False), (model, line, True),
                      (model, self.base + '"../Profile 10"', False),
                      (model, line.replace("chrome.exe", "other.exe"), False),
                      (model, self.base + '"Guest Profile"', False)):
            self.lookup.return_value = value
            self.assertFalse(login_runtime.open_youtube("home", "Automatic", self.windows))
        self.lookup.side_effect = OSError()
        self.assertFalse(login_runtime.open_youtube("home", "Automatic", self.windows))
        self.lookup.side_effect = self.properties
        self.detect.side_effect = ["Chrome", None]
        self.assertFalse(login_runtime.open_youtube("home", "Automatic", self.windows))
        self.launch.assert_not_called()
        self.system.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows association")
    def test_default_browser_is_available_and_does_not_inspect_other_windows(self):
        self.assertTrue(login_runtime.open_youtube("home", "Default browser", self.windows))
        self.windows.candidates.assert_not_called()
        self.windows.candidates.return_value = []
        self.assertTrue(login_runtime.open_youtube("home", "Automatic", self.windows))
        self.assertEqual(self.system.call_count, 2)
        self.launch.assert_not_called()

    def test_preferred_browser_and_age_check_target(self):
        self.windows.candidates.return_value.insert(0, (200, "Edge"))
        self.assertTrue(login_runtime.open_youtube("age", "Chrome", self.windows))
        self.assertEqual(self.launch.call_args.args[0][1:], [
            "--profile-directory=Profile 10", "https://myaccount.google.com/age-verification"])
        self.lookup.assert_called_once_with(10)
