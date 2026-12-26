import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from yt_downloader import login_runtime as runtime


@unittest.skipUnless(runtime.sys.platform == "win32", "Windows browser launch")
class YouTubeTests(unittest.TestCase):
    video = "https://www.youtube.com/watch?v=abc_123-XYZ"

    @patch.object(runtime.os, "startfile")
    def test_default(self, start):
        for target, url in (("home", "https://www.youtube.com/"),
                            ("studio", "https://studio.youtube.com/"),
                            ("studio:abc_123-XYZ", "https://studio.youtube.com/video/abc_123-XYZ/edit"),
                            (self.video, self.video)):
            self.assertTrue(runtime.open_youtube(target))
            start.assert_called_once_with(url)
            start.reset_mock()
            self.assertFalse(runtime.open_google(url))
            start.assert_not_called()

    @patch.object(runtime.os, "startfile")
    @patch.object(subprocess, "Popen")
    @patch.object(runtime, "_find")
    def test_reject_unsafe(self, find, launch, start):
        for target in ("https://www.youtube.com/", "https://studio.youtube.com/", "file:///test",
                       "studio:abc_123-XYZ?x", "studio:../anything", "studio:abc_123-XYZ\n",
                       self.video + "&t=1", self.video + "\n", self.video[:-1],
                       "https://youtu.be/abc_123-XYZ", "https://www.youtube.com.evil/watch?v=abc_123-XYZ"):
            for browser in ("Default browser", "Chrome"):
                self.assertFalse(runtime.open_youtube(target, browser))
        for browser in ("Firefox", "chrome", "C:/chrome.exe"):
            self.assertFalse(runtime.open_youtube("home", browser))
        find.assert_not_called()
        start.assert_not_called()
        launch.assert_not_called()

    @patch.object(runtime.os, "startfile")
    @patch.object(subprocess, "Popen")
    @patch.object(runtime, "_publisher_signed")
    @patch.object(runtime, "_local_file")
    @patch.object(runtime, "_program_files", return_value=Path("C:/PF"))
    def test_explicit(self, folders, local, signed, launch, start):
        for name, relative, publisher in (
            ("Chrome", "Google/Chrome/Application/chrome.exe", "Google LLC"),
            ("Edge", "Microsoft/Edge/Application/msedge.exe", "Microsoft Corporation"),
        ):
            path = Path("C:/PF") / relative
            for local.return_value, signed.return_value in ((False, True), (True, False)):
                self.assertFalse(runtime.open_youtube(self.video, name))
                launch.assert_not_called()
            signed.reset_mock()
            signed.return_value = True
            self.assertTrue(runtime.open_youtube(self.video, name))
            signed.assert_called_once_with(path, publisher)
            self.assertEqual(launch.call_args.args, ([str(path), self.video],))
            launch.reset_mock()
        start.assert_not_called()


@unittest.skipUnless(runtime.sys.platform == "win32", "Windows resolver")
class FirefoxTests(unittest.TestCase):
    @patch.object(runtime, "_publisher_signed", side_effect=[False, True])
    @patch.object(runtime, "_local_file", return_value=True)
    @patch.object(runtime, "_program_files", side_effect=[Path("C:/PF"), Path("C:/PF86")])
    def test_second_installation(self, folders, local, signed):
        self.assertEqual(runtime.find_firefox(), Path("C:/PF86/Mozilla Firefox/firefox.exe"))

    @patch.object(runtime, "_publisher_signed", side_effect=subprocess.TimeoutExpired("ps", 10))
    @patch.object(runtime, "_local_file", return_value=True)
    @patch.object(runtime, "_program_files", return_value=None)
    def test_no_fallback_to_user_writable_folders(self, folders, local, signed):
        self.assertIsNone(runtime.find_firefox())
        signed.assert_not_called()
        local.assert_not_called()

    @patch.object(runtime, "_publisher_signed", side_effect=subprocess.TimeoutExpired("ps", 10))
    @patch.object(runtime, "_local_file", return_value=True)
    @patch.object(runtime, "_program_files", return_value=Path("C:/PF"))
    def test_signature_timeout(self, folders, local, signed):
        self.assertIsNone(runtime.find_firefox())
        signed.assert_called_once_with(Path("C:/PF/Mozilla Firefox/firefox.exe"), "Mozilla Corporation")

    @patch.object(runtime.ctypes, "windll", create=True, return_value=4)
    def test_network(self, drive):
        drive.kernel32.GetDriveTypeW.return_value = 4
        self.assertFalse(runtime._local_file(Path("//host/share/firefox.exe")))
        self.assertFalse(runtime._local_file(Path("Z:/firefox.exe")))

    @patch.object(runtime.ctypes, "windll", create=True, return_value=3)
    @patch.object(Path, "lstat")
    def test_reparse(self, lstat, drive):
        drive.kernel32.GetDriveTypeW.return_value = 3
        lstat.return_value.st_file_attributes = 1024
        self.assertFalse(runtime._local_file(Path("C:/Firefox/firefox.exe")))

    @patch.object(runtime, "_local_file", return_value=True)
    @patch.object(subprocess, "run")
    def test_signature_failure(self, run, local):
        run.return_value.returncode = 1
        self.assertFalse(runtime._publisher_signed(Path("C:/O'Brien/firefox.exe"), "Mozilla Corporation"))
        args = run.call_args.args[0]
        self.assertTrue(Path(args[0]).is_absolute())
        self.assertNotIn("O'Brien", args[-1])
        self.assertEqual(run.call_args.kwargs["env"]["YTD_BROWSER_TO_VERIFY"], str(Path("C:/O'Brien/firefox.exe")))
        self.assertEqual(run.call_args.kwargs["env"]["YTD_EXPECTED_PUBLISHER"], "Mozilla Corporation")
        self.assertIn("$sig.Status -ne 'Valid'", args[-1])
        self.assertNotIn("NotAfter", args[-1])

    @patch.object(runtime, "_local_file", return_value=True)
    @patch.object(runtime, "_program_files", return_value=Path("C:/PF"))
    def test_default_and_publishers(self, folders, local):
        firefox = Path("C:/PF/Mozilla Firefox/firefox.exe")
        chrome = Path("C:/PF/Google/Chrome/Application/chrome.exe")
        edge = Path("C:/PF/Microsoft/Edge/Application/msedge.exe")
        publishers = {firefox: "Mozilla Corporation", chrome: "Google LLC", edge: "Microsoft Corporation"}
        with patch.object(runtime, "_publisher_signed", side_effect=lambda path, org: publishers[path] == org), \
                patch.object(runtime, "_https_executable", return_value=edge):
            self.assertEqual(runtime.detected_browsers(), (("Edge", edge), ("Firefox", firefox), ("Chrome", chrome)))
            self.assertEqual(runtime.default_browser_name(), "Edge")

    @patch.object(runtime, "_local_file", return_value=True)
    @patch.object(runtime, "_program_files", return_value=Path("C:/PF"))
    @patch.object(runtime, "_publisher_signed", side_effect=lambda path, org: org != "Google LLC")
    def test_untrusted_or_unrelated_default(self, signed, folders, local):
        for path in (None, Path("C:/PF/Google/Chrome/Application/chrome.exe"), Path("C:/Other/msedge.exe")):
            with patch.object(runtime, "_https_executable", return_value=path):
                self.assertIsNone(runtime.default_browser_name())
                self.assertEqual([name for name, _ in runtime.detected_browsers()], ["Firefox", "Edge"])

    @patch.object(runtime.ctypes, "windll", create=True)
    def test_association_failure(self, dll):
        query = dll.shlwapi.AssocQueryStringW
        query.return_value = 1
        self.assertIsNone(runtime._https_executable())
        self.assertEqual(query.call_args.args[:4], (0x1000, 2, "https", "open"))
