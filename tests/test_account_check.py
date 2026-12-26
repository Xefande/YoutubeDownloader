"""Exercise the local engine and simulate every online response at the HTTP adapter."""
import io
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from yt_downloader import app_paths, media_probe
from yt_downloader.account_service import AccountService
from yt_downloader.contracts import AppError
from yt_downloader.profile_store import ProfileStore
from yt_downloader.session_vault import read_source


HEADER = "# Netscape HTTP Cookie File\n"
PREF = ".youtube.com\tTRUE\t/\tTRUE\t0\tPREF\tfake\n"
SESSION = (HEADER + ".youtube.com\tTRUE\t/\tTRUE\t0\tLOGIN_INFO\tsynthetic\n"
           ".youtube.com\tTRUE\t/\tTRUE\t0\tSAPISID\tsynthetic\n")
URL = "https://www.youtube.com/"


@unittest.skipUnless(os.name == "nt", "Windows DPAPI required")
class AccountCheckTests(unittest.TestCase):
    def setUp(self):
        import requests
        import yt_dlp

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home = Path(folder.name)
        self.enterContext(patch.object(app_paths, "DEFAULT_CONFIG_PATH", home / "missing"))
        self.enterContext(patch.object(app_paths, "get_yt_dlp", return_value=yt_dlp))
        self.connect = self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))
        self.addCleanup(self.connect.assert_not_called)
        self.send = self.enterContext(patch.object(requests.adapters.HTTPAdapter, "send", autospec=True,
                                                   side_effect=AssertionError("unexpected HTTP")))
        store = ProfileStore(home)
        store.execute("create_profile", dict(name="studio", revision=store.execute("profiles", {})["revision"]))
        self.service = AccountService(home)
        revision = self.service.details("studio")["account_revision"]
        args = dict(profile="studio", account_revision=revision, idempotency_key="demo")
        self.request = self.service.execute("account_connect", args, dict(channel="gui"))["request_id"]
        self.path = home / "fixture.txt"

    def link(self):
        self.path.write_text(SESSION, "ascii")
        self.service.approve("studio", self.request, self.path)
        self.send.assert_not_called()
        return self.service.details("studio")["account_revision"]

    def test_anonymous_preferences_leave_request_pending(self):
        self.path.write_text(HEADER + PREF, "ascii")
        with self.assertRaises(AppError) as error:
            self.service.approve("studio", self.request, self.path)
        self.assertEqual(error.exception.code, "AUTH_REQUIRED")
        self.send.assert_not_called()
        details = self.service.details("studio", self.request)
        self.assertFalse(details["can_use"])
        self.assertEqual(details["request_state"], "pending")

    def test_legacy_or_partially_expired_sessions_stop_before_network(self):
        now = int(time.time()) + 1
        partial = SESSION.replace("\t0\tLOGIN_INFO", f"\t{now + 3600}\tLOGIN_INFO").replace(
            "\t0\tSAPISID", f"\t{now + 5}\tSAPISID")
        with patch("time.time", return_value=now + 60):
            for source in (HEADER + PREF, partial + PREF):
                with self.subTest(source=source), self.assertRaises(AppError) as error:
                    with media_probe.engine({}, io.StringIO(source), lambda: None, lambda _: None):
                        self.fail("An unauthenticated engine should not be exposed.")
                self.assertEqual(error.exception.code, "AUTH_REQUIRED")
        self.send.assert_not_called()

    def test_expiry_tracks_the_last_usable_alternative(self):
        now = int(time.time()) + 1
        partial = SESSION.replace("\t0\tLOGIN_INFO", f"\t{now + 3600}\tLOGIN_INFO").replace(
            "\t0\tSAPISID", f"\t{now + 5}\tSAPISID")
        alternate = ".youtube.com\tTRUE\t/\tTRUE\t{}\t__Secure-3PAPISID\tsynthetic\n"
        with patch("time.time", return_value=now):
            for expiry, deadline in ((None, now + 5), (now + 600, now + 600), (0, now + 3600),
                                     (now + 7200, now + 3600)):
                self.path.write_text(partial + PREF + (alternate.format(expiry) if expiry is not None else ""), "ascii")
                self.assertEqual(read_source(self.path)[1], deadline)
            self.path.write_text(partial + PREF + alternate.format(now + 600), "ascii")
            self.service.approve("studio", self.request, self.path, cli=True)
        with patch("time.time", return_value=now + 60):
            self.assertTrue(self.service.details("studio")["can_use"])
            with media_probe.engine({}, io.StringIO(self.path.read_text("ascii")), lambda: None, lambda _: None):
                pass
        with patch("time.time", return_value=now + 600):
            self.assertEqual(self.service.details("studio")["state"], "expired")
        self.send.assert_not_called()

    def test_local_bom_and_insecure_preferences(self):
        original = (SESSION + PREF.replace("/\tTRUE", "/\tFALSE")).encode("utf-8-sig")
        self.path.write_bytes(original)
        self.assertEqual(read_source(self.path), (SESSION, 0))
        self.service.approve("studio", self.request, self.path)
        self.send.assert_not_called()
        self.assertEqual(self.path.read_bytes(), original)
        self.assertTrue(self.service.details("studio")["can_use"])

    @staticmethod
    def response(data, url=URL):
        from requests import Response
        response = Response()
        response.status_code = 200
        response.url = url
        from urllib3.response import HTTPResponse
        response.raw = HTTPResponse(preload_content=False, body=io.BytesIO(('ytcfg.set(' + data + ');').encode()))
        return response

    def test_explicit_online_check(self):
        revision = self.link()
        for data, url, code in (('{"LOGGED_IN":true}', URL, None),
                                ('{"LOGGED_IN":false}', URL, "AUTH_REQUIRED"),
                                ('{}', URL, "UNAVAILABLE"),
                                ('{"LOGGED_IN":true}', "https://example.invalid/", "UNAVAILABLE")):
            with self.subTest(data=data, url=url):
                self.send.reset_mock()
                self.send.side_effect = lambda *a, **kw: self.response(data, url)
                if code:
                    with self.assertRaises(AppError) as error:
                        self.service.test_connection("studio", revision)
                    self.assertEqual(error.exception.code, code)
                else:
                    self.service.test_connection("studio", revision)
                self.send.assert_called_once()
                self.assertEqual(self.send.call_args.args[1].url, URL)
                self.assertEqual(self.service.details("studio")["account_revision"], revision)

    def test_stale_revision_stops_before_http(self):
        revision = self.link()
        self.service.permissions("studio", revision, cli=True)
        with self.assertRaises(AppError) as error:
            self.service.test_connection("studio", revision)
        self.assertEqual(error.exception.code, "CONFLICT")
        self.send.assert_not_called()
