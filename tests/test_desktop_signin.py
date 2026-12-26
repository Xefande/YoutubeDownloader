"""No browser, browser files or external network. Exercise a one-use sign-in and actual DPAPI."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from yt_downloader import app_paths
from yt_downloader.account_service import AccountService
from yt_downloader.contracts import AppError
from yt_downloader.desktop_signin import SignInWindow


@unittest.skipUnless(os.name == "nt", "Windows DPAPI required")
class SignInTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.enterContext(patch.object(app_paths, "DEFAULT_CONFIG_PATH", self.home / "missing"))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))
        self.browser = self.enterContext(patch("yt_downloader.desktop_signin.find_firefox",
                                               return_value=self.home / "stub.exe"))
        self.popen = self.enterContext(patch("yt_downloader.desktop_signin.subprocess.Popen"))
        self.popen.return_value.poll.return_value = self.popen.return_value.returncode = 0
        self.service = AccountService(self.home)
        self.service.store.execute("create_profile", dict(
            name="studio", revision=self.service.store.execute("profiles", {})["revision"]))
        req = self.service.execute("account_connect", dict(profile="studio", idempotency_key="test-signin",
                                   account_revision=self.service.details("studio")["account_revision"]),
                                   dict(channel="gui"))
        self.request = req["request_id"]

    def start(self):
        login = SignInWindow(self.service, "studio", self.request)
        self.addCleanup(login.close)
        args = self.popen.call_args.args[0]
        self.assertIn("--no-remote", args)
        self.assertEqual(args[-1], "https://www.youtube.com/signin")
        self.folder = Path(args[args.index("--profile") + 1])
        self.assertEqual(self.folder.parent, self.service.vault.directory)
        self.assertEqual({p.name for p in self.folder.iterdir()}, {"user.js", ".ytd-login"})
        return login

    @staticmethod
    def record(key, value="SYNTHETIC_ABC", domain=".youtube.com", secure=True):
        item = Mock(domain=domain, path="/", secure=secure, value=value, expires=None)
        item.name = key
        item.is_expired.return_value = False
        return item

    def simulate(self):
        runtime = self.enterContext(patch.object(app_paths, "get_yt_dlp")).return_value
        client = runtime.YoutubeDL.return_value.__enter__.return_value
        client.cookiejar = [self.record("LOGIN_INFO"), self.record("SAPISID"),
                            self.record("X", "DROP_THIS", domain="unrelated.invalid"),
                            self.record("Y", "DROP_THIS", secure=False)]
        return runtime

    def test_owner_confirmed_signin_is_checked_and_scoped(self):
        login = self.start()
        runtime = self.simulate()
        with patch("yt_downloader.account_check.check_session") as check:
            result = self.service.approve_sign_in("studio", self.request, login, cli=True)
            self.assertTrue(check.call_args.kwargs["online"])
            self.assertNotIn("DROP_THIS", check.call_args.args[0])
        self.assertTrue(result["can_use"])
        self.assertEqual(runtime.YoutubeDL.call_args.args[0]["cookiesfrombrowser"][1], str(self.folder))
        self.assertNotIn(b"SYNTHETIC_ABC", self.service.vault.path.read_bytes())
        self.assertFalse(self.folder.exists())
        self.assertTrue(self.service.details("studio")["cli"])
        self.assertFalse(self.service.details("studio")["mcp"])
        with self.assertRaises(AppError):
            login.finish("studio", self.request)

    def test_wrong_request_cancel_and_missing_runtime(self):
        with self.assertRaises(AppError):
            SignInWindow(self.service, "default", self.request)
        self.browser.return_value = None
        with self.assertRaises(AppError):
            SignInWindow(self.service, "studio", self.request)
        self.popen.assert_not_called()
        self.browser.return_value = self.home / "stub.exe"
        login = self.start()
        with self.assertRaises(AppError):
            login.finish("other", self.request)
        self.popen.return_value.poll.return_value = None
        with self.assertRaises(AppError):
            login.finish("studio", self.request)
        self.popen.return_value.poll.return_value = 0
        login.close()
        self.assertFalse(self.folder.exists())
        self.assertFalse(self.service.details("studio")["can_use"])

    def test_expiry_or_denial_during_check_cannot_save(self):
        login = self.start()
        self.simulate()
        with patch("yt_downloader.account_check.check_session",
                   side_effect=lambda *a, **k: self.service.deny("studio", self.request)):
            with self.assertRaises(AppError):
                self.service.approve_sign_in("studio", self.request, login, cli=True)
        self.assertFalse(self.folder.exists())
        self.assertFalse(self.service.details("studio")["can_use"])

    def test_network_failure_does_not_link_or_expose_data(self):
        login = self.start()
        self.simulate()
        with patch("yt_downloader.account_check.check_session", side_effect=AppError("NETWORK")):
            with self.assertRaises(AppError):
                self.service.approve_sign_in("studio", self.request, login, mcp=True)
        self.assertFalse(self.folder.exists())
        self.assertFalse(self.service.details("studio")["can_use"])
        self.assertEqual(self.service.details("studio")["request_state"], "pending")

    def test_interruption_cleanup_never_reclaims_an_unrelated_folder(self):
        self.start()
        old = self.folder
        unrelated = old.parent / "signin-12345678"
        unrelated.mkdir()
        marker = old / ".ytd-login"
        copied = unrelated / ".ytd-login"
        copied.write_bytes(marker.read_bytes())
        for item in (marker, copied):
            os.utime(item, (1, 1))
        self.start()
        self.assertFalse(old.exists())
        self.assertTrue(copied.is_file())
