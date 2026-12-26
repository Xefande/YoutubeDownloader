"""Synthetic Google responses and real 127.0.0.1 callbacks only."""
import base64
import hashlib
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlencode, urlsplit

from yt_downloader import google_channel as google
from yt_downloader.contracts import AppError

CLIENT = {"client_id": "test-client.apps.googleusercontent.com", "client_secret": "fixture-secret"}
APP = dict(CLIENT, auth_uri="https://accounts.google.com/o/oauth2/auth",
           token_uri="https://oauth2.googleapis.com/token", redirect_uris=["http://localhost"])
ITEM = {"id": "UC" + "A" * 22, "snippet": {"title": "Próba"}}
TOKEN = {"access_token": "fixture-token", "token_type": "Bearer", "scope": google._SCOPE,
         "refresh_token": "fixture-refresh"}


class GoogleChannel(unittest.TestCase):
    def setUp(self):
        self.client = google.restore_client(CLIENT)
        self.stop = threading.Event()
        self.https = self.enterContext(patch.object(http.client, "HTTPSConnection"))
        self.https.side_effect = AssertionError("Unexpected external request")

    def test_client_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "client.json"
            path.write_text(json.dumps({"installed": APP}), encoding="utf-8-sig")
            client = google.read_client(path)
            fields = google.serialize_client(client)
            self.assertEqual(google.restore_client(json.loads(json.dumps(fields))), client)
            self.assertEqual(fields, CLIENT)
            for obj in (fields, client):
                for value in CLIENT.values():
                    self.assertNotIn(value, repr(obj))
                    self.assertNotIn(value, str(obj))

    def test_bad_clients_and_private_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "private-name.json"
            for data in ({"web": APP}, {"installed": APP, "web": APP},
                         {"installed": dict(APP, token_uri="https://example.invalid/")},
                         {"installed": dict(APP, auth_uri="https://example.invalid/")},
                         {"installed": dict(APP, client_id="not-google")},
                         {"installed": dict(APP, client_secret="private-name" * 7000)}):
                path.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(AppError) as caught:
                    google.read_client(path)
                self.assertEqual(caught.exception.code, "INVALID_REQUEST")
                self.assertNotIn("private-name", str(caught.exception))
            for invalid in ({}, dict(CLIENT, extra="unknown"), dict(CLIENT, client_secret=None)):
                with self.assertRaises(AppError):
                    google.restore_client(invalid)

    def browser(self, url, denied=False):
        self.url = urlsplit(url)
        self.query = parse_qs(self.url.query)
        redirect = urlsplit(self.query["redirect_uri"][0])
        if redirect.hostname != "127.0.0.1" or redirect.scheme != "http" or redirect.path != "/":
            raise AssertionError("Not loopback")
        state = self.query["state"][0]
        self.callbacks = []
        for args in ({"state": "unrelated", "code": "ignored"},
                     {"state": [state, state], "code": "ignored"},
                     {"state": state, "error": "access_denied"} if denied else
                     {"state": state, "code": "fixture-code"}):
            conn = http.client.HTTPConnection("127.0.0.1", redirect.port, timeout=1)
            try:
                conn.request("GET", "/?" + urlencode(args, doseq=True))
                with conn.getresponse() as response:
                    self.callbacks.append(response.read())
            except (http.client.RemoteDisconnected, ConnectionResetError):
                continue
            finally:
                conn.close()
        self.sent.set()
        return True

    def attempt(self, *, denied=False):
        self.sent = threading.Event()
        try:
            return google.connect(self.client, lambda url: self.browser(url, denied), self.stop)
        finally:
            self.assertTrue(self.sent.wait(1))

    def test_late_callback_gets_a_fresh_bounded_exchange(self):
        self.assertEqual(google.EXCHANGE_SECONDS, 30)
        clock = Mock()
        clock.monotonic.return_value = 100

        def callback(listener, state, cancellation, launch_failed):
            clock.monotonic.return_value = 86400
            return "fixture-code"

        def respond(host, path, **kwargs):
            if host == "oauth2.googleapis.com":
                clock.monotonic.return_value = 86400 + elapsed
                return TOKEN
            return {"items": [ITEM]}

        with patch.object(google, "time", clock), patch.object(google, "_callback", callback), \
                patch.object(google, "_google", side_effect=respond) as remote:
            elapsed = 29
            result = google.connect(self.client, lambda url: True, self.stop)
            self.assertEqual(result.channel["id"], ITEM["id"])

            clock.monotonic.return_value = 100
            elapsed = 30
            remote.reset_mock()
            with self.assertRaises(AppError) as caught:
                google.connect(self.client, lambda url: True, self.stop)
            self.assertEqual(caught.exception.code, "TIMEOUT")
            remote.assert_called_once()

    def test_pkce_state_and_minimal_result(self):
        with patch.object(google, "_google", side_effect=[TOKEN, {"items": [ITEM]}]) as remote:
            result = self.attempt()
            self.assertEqual(result.channel, {"id": ITEM["id"], "title": "Próba"})
            self.assertEqual(result.refresh_token, TOKEN["refresh_token"])
            self.assertNotIn(TOKEN["refresh_token"], repr(result))
            self.assertNotIn(TOKEN["access_token"], repr(result))
        self.assertEqual(len(self.callbacks), 1)
        self.assertNotIn(b"fixture-code", self.callbacks[0])
        self.assertIn(b"Checking your channel", self.callbacks[0])
        self.assertNotIn(self.query["state"][0].encode("ascii"), self.callbacks[0])
        self.assertEqual(self.url._replace(query="").geturl(), google._AUTH)
        self.assertEqual(self.query["access_type"], ["offline"])
        self.assertEqual(self.query["prompt"], ["select_account consent"])
        self.assertEqual(self.query["scope"], [google._SCOPE])
        self.assertNotIn("client_secret", self.query)
        self.assertEqual(self.query["code_challenge_method"], ["S256"])
        exchange, channel = remote.call_args_list
        self.assertEqual(exchange.args, ("oauth2.googleapis.com", "/token"))
        post = parse_qs(exchange.kwargs["body"])
        self.assertEqual(post["code"], ["fixture-code"])
        self.assertEqual(post["redirect_uri"], self.query["redirect_uri"])
        verifier = post["code_verifier"][0]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        self.assertEqual(self.query["code_challenge"], [challenge])
        self.assertEqual(channel.args[0], "www.googleapis.com")
        self.assertEqual(parse_qs(urlsplit(channel.args[1]).query)["mine"], ["true"])
        self.assertEqual(channel.kwargs["token"], "fixture-token")

    def test_check_only_the_requested_upload_on_the_saved_channel(self):
        stored = google.Connection({"id": ITEM["id"], "title": "Before"}, self.client.client_id, "fixture")
        upload = {"id": "abc_123-XYZ", "snippet": {"channelId": ITEM["id"]}}
        with patch.object(google, "_google") as remote, self.assertRaises(AppError):
            google.recheck(self.client, stored, self.stop, upload_id="abc_123-XYZ&list=bad")
        remote.assert_not_called()
        for items in ([upload], [], [upload, upload], [dict(upload, id="xxxxxxxxxxx")],
                      [dict(upload, snippet={"channelId": "UC" + "B" * 22})], [None]):
            with self.subTest(items=items), patch.object(google, "_google", side_effect=[
                    TOKEN, {"items": [ITEM]}, {"items": items}]) as remote:
                if items == [upload]:
                    google.recheck(self.client, stored, self.stop, upload_id=upload["id"])
                else:
                    with self.assertRaises(AppError):
                        google.recheck(self.client, stored, self.stop, upload_id=upload["id"])
                host, path = remote.call_args.args
                self.assertEqual(host, "www.googleapis.com")
                self.assertEqual(path.split("?")[0], "/youtube/v3/videos")
                self.assertEqual(parse_qs(path.split("?")[1]), dict(id=[upload["id"]], part=["snippet"],
                                                                   fields=["items(id,snippet/channelId)"]))

    def test_recheck_uses_only_bound_client_and_channel(self):
        stored = google.Connection({"id": ITEM["id"], "title": "Before"}, self.client.client_id, "fixture")
        other = google.restore_client(dict(CLIENT, client_id="other.apps.googleusercontent.com"))
        with patch.object(google, "_google") as remote, self.assertRaises(AppError):
            google.recheck(other, stored, self.stop)
        remote.assert_not_called()
        refresh = {"access_token": "new", "token_type": "Bearer"}
        for token in (refresh, dict(refresh, refresh_token="replacement")):
            with patch.object(google, "_google", side_effect=[token, {"items": [ITEM]}]) as remote:
                updated = google.recheck(self.client, stored, self.stop)
                self.assertEqual(updated.channel["title"], "Próba")
                self.assertEqual(updated.refresh_token, token.get("refresh_token", "fixture"))
                post = parse_qs(remote.call_args_list[0].kwargs["body"])
                self.assertEqual(post["grant_type"], ["refresh_token"])
                self.assertEqual(post["refresh_token"], ["fixture"])
                self.assertNotIn("code", post)
                self.assertEqual(remote.call_args_list[1].kwargs["token"], "new")
        wrong = dict(ITEM, id="UC" + "B" * 22)
        with patch.object(google, "_google", side_effect=[refresh, {"items": [wrong]}]), self.assertRaises(AppError):
            google.recheck(self.client, stored, self.stop)

    def test_incomplete_or_excessive_grant_is_rejected(self):
        for overrides in (dict(refresh_token=None), dict(refresh_token="bad\n"), dict(scope=None),
                          dict(scope=google._SCOPE + " other")):
            with patch.object(google, "_google", side_effect=[dict(TOKEN, **overrides), {"items": [ITEM]}]), \
                    self.assertRaises(AppError) as error:
                self.attempt()
            self.assertEqual(error.exception.code, "AUTH_REQUIRED")

    def test_export_denial_does_not_report_channel_failure(self):
        from yt_downloader import owner_grant
        self.sent = threading.Event()
        with patch.object(google, "_google") as remote:
            with self.assertRaises(AppError) as caught:
                owner_grant.connect(self.client, lambda url: self.browser(url, True), self.stop)
            self.assertTrue(self.sent.wait(1))
            self.assertEqual(caught.exception.code, "POLICY_DENIED")
            self.assertIn("still linked", caught.exception.message)
            self.assertIn(b"Private export not approved", self.callbacks[0])
            self.assertNotIn(b"access_denied", self.callbacks[0])
            remote.assert_not_called()

    def test_denial_and_cancellation(self):
        with patch.object(google, "_google") as remote:
            with self.assertRaises(AppError) as caught:
                self.attempt(denied=True)
            self.assertEqual(caught.exception.code, "POLICY_DENIED")
            self.assertIn(b"Sign-in cancelled", self.callbacks[0])
            self.assertNotIn(b"access_denied", self.callbacks[0])
            with self.assertRaises(AppError) as caught:
                google.connect(self.client, lambda url: self.stop.set(), self.stop)
            self.assertEqual(caught.exception.code, "CANCELLED")
            remote.assert_not_called()

    def test_browser_failure(self):
        with self.assertRaises(AppError) as caught:
            google.connect(self.client, Mock(side_effect=RuntimeError("private")), self.stop)
        self.assertEqual(caught.exception.code, "UNAVAILABLE")
        self.assertNotIn("private", str(caught.exception))

    def test_cancel_after_a_long_browser_wait(self):
        clock = Mock()
        clock.monotonic.return_value = 100

        def wait_in_browser(url):
            clock.monotonic.return_value = 86400
            return True

        # Bound the real loopback wait even if cancellation handling regresses.
        watchdog = threading.Timer(.25, self.stop.set)
        watchdog.start()
        try:
            with patch.object(google, "time", clock), patch.object(google, "_google") as remote, \
                    self.assertRaises(AppError) as caught:
                google.connect(self.client, wait_in_browser, self.stop)
            self.assertEqual(caught.exception.code, "CANCELLED")
            self.assertEqual(clock.monotonic.return_value, 86400)
            remote.assert_not_called()
        finally:
            watchdog.cancel()

    def test_ambiguous_or_empty_channel(self):
        for result in ({"items": []}, {"items": [ITEM, ITEM]}, {"items": [ITEM], "nextPageToken": "more"},
                       {"items": [ITEM], "pageInfo": {"totalResults": 2}},
                       {"items": [dict(ITEM, snippet={"title": "bad\ntitle"})]}):
            with patch.object(google, "_google", side_effect=[TOKEN, result]), self.assertRaises(AppError) as caught:
                self.attempt()
            self.assertEqual(caught.exception.code, "UNAVAILABLE")

    def test_cancel_during_exchange_prevents_second_call(self):
        def cancel(*args, **kwargs):
            self.stop.set()
            return TOKEN

        with patch.object(google, "_google", side_effect=cancel) as remote, self.assertRaises(AppError) as caught:
            self.attempt()
        self.assertEqual(caught.exception.code, "CANCELLED")
        remote.assert_called_once()

    def test_redirect_is_never_followed(self):
        self.https.side_effect = None
        connection = self.https.return_value
        response = connection.getresponse.return_value.__enter__.return_value
        response.status = 302
        with self.assertRaises(AppError) as caught:
            self.attempt()
        self.assertEqual(caught.exception.code, "AUTH_REQUIRED")
        self.https.assert_called_once()
        connection.request.assert_called_once()
        connection.close.assert_called_once()
        self.assertNotIn(CLIENT["client_secret"], str(caught.exception))
