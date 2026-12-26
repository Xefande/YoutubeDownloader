"""Private original access, isolated profile permissions and synthetic YouTube v3 replies."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from yt_downloader import app_paths, google_channel, owner_download, owner_grant
from yt_downloader.account_service import AccountService, PERMISSIONS
from yt_downloader.contracts import AppError

CHANNEL = {"id": "UC" + "t" * 22, "title": "Synthetic uploader"}
VIDEO = "abc123def45"


@unittest.skipUnless(os.name == "nt", "Windows protected storage")
class OwnerPermissions(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app_paths, "DEFAULT_CONFIG_PATH", home / "missing"))
        self.enterContext(patch.object(app_paths, "APP_DIR", home))
        self.enterContext(patch.object(google_channel, "publisher_client", return_value=None))
        self.service = AccountService(home)
        store = self.service.store
        store.execute("create_profile", dict(name="studio", revision=store.execute("profiles", {})["revision"]))
        self.instance = store.resolve_gui("studio")[1]
        self.client = google_channel.restore_client(dict(client_id="fixture.apps.googleusercontent.com",
                                                         client_secret="local-fixture"))
        self.service.configure_google(self.client)
        connection = google_channel.Connection(CHANNEL, self.client.client_id, "youtube-fixture")
        self.revision = self.service.set_channel("studio", None, connection, instance=self.instance)
        self.initial = self.service.details("studio")
        self.stop = google_channel.SignInConsent()
        self.consent = self.enterContext(patch.object(owner_grant, "connect", return_value=dict(
            client_id=self.client.client_id, scope=owner_grant.SCOPE, access_token="private-fixture",
            expires_at=int(time.time()) + 3600)))
        self.open_url = Mock()

    def approve(self):
        return self.service.approve_originals("studio", self.instance, None, self.revision,
                                              self.initial["account_revision"], self.stop, self.open_url)

    def test_batch_checks_distinct_private_ids_without_exporting(self):
        ids = [f"example{i:04d}" for i in range(52)]
        urls = ["https://youtu.be/" + key for key in ids + [ids[0]]]

        def recheck(client, saved, cancel, *, inspect_upload):
            return saved, inspect_upload("fixture", saved.channel["id"])

        def lookup(host, path, *, token):
            query = parse_qs(urlsplit(path).query)
            self.assertEqual(query["part"], ["snippet,status"])
            group = query["id"][0].split(",")
            self.assertLessEqual(len(group), 50)
            return dict(items=[dict(id=key, snippet=dict(channelId=CHANNEL["id"] if key != ids[2] else "other"),
                                    status=dict(privacyStatus="private" if key in (ids[0], ids[2], ids[-1]) else "public"))
                               for key in group if key != ids[1]])

        with patch.object(google_channel, "recheck", side_effect=recheck), \
                patch.object(google_channel, "_google", side_effect=lookup) as api:
            count = owner_download.inspect_batch(self.service, "studio", self.instance, None,
                                                 self.revision, urls, self.stop)
        self.assertEqual(count, 2)
        self.assertEqual(api.call_count, 2)
        self.consent.assert_not_called()
        self.assertFalse(self.service.details("studio")["can_use"])

    def unlink(self):
        self.service.set_channel("studio", CHANNEL, None, instance=self.instance, revision=self.revision)

    def access(self, surface, revision, expected=None, *, trusted=True):
        context = dict(channel=surface, client_id="local",
                       account_profiles={"studio": self.instance} if trusted else {})
        access = dict(access_mode="linked", account_revision=revision)
        with self.subTest(surface=surface, expected=expected, trusted=trusted):
            try:
                with self.service.guard(dict(profile="studio"), self.instance, context, access) as record:
                    self.assertIn("owner_grant", record)
            except AppError as error:
                self.assertEqual(error.code, expected)
            else:
                self.assertIsNone(expected)

    def test_standalone_client_knows_when_local_approval_is_needed(self):
        def status():
            return self.service.execute("account_status", dict(profile="studio"), {"channel": "cli"})

        self.assertEqual(status()["private_originals"], "enable_export")
        revision = self.approve()
        self.assertEqual(status()["private_originals"], "allow_client")
        self.service.permissions("studio", revision, cli=True)
        current = status()
        self.assertEqual(current["private_originals"], "ready")
        self.assertTrue(current["can_use"])
        self.assertNotIn(CHANNEL["title"], str(current))
        self.assertNotIn(CHANNEL["id"], str(current))
        self.unlink()
        self.assertNotIn("private_originals", status())

    def test_explicit_surface_permissions_and_reapproval(self):
        revision = self.approve()
        self.consent.assert_called_once_with(self.client, self.open_url, self.stop)
        self.assertNotEqual(revision, self.initial["account_revision"])
        for surface in ("gui", "cli", "mcp"):
            self.access(surface, revision, None if surface == "gui" else "POLICY_DENIED")
        for surface in ("cli", "mcp"):
            previous = self.service.details("studio")
            choices = dict.fromkeys(PERMISSIONS, False)
            choices[surface] = True
            self.service.save_connection("studio", previous, "original", "Automatic", choices)
            self.access("gui", revision, "CONFLICT")
            details = self.service.details("studio")
            revision = details["account_revision"]
            self.access(surface, revision)
            self.access("cli" if surface == "mcp" else "mcp", revision, "POLICY_DENIED")
            self.access("mcp", revision, "POLICY_DENIED", trusted=False)
            self.assertNotIn("private-fixture", str(details))
        self.initial = details
        renewed = self.approve()
        self.access("mcp", renewed, "POLICY_DENIED")
        self.access("gui", renewed)

    def test_unlink_revokes_private_access(self):
        revision = self.approve()
        self.unlink()
        self.access("gui", revision, "CONFLICT")
        details = self.service.details("studio")
        self.assertEqual(details["state"], "revoked")
        self.assertIsNone(details["google_channel"])
        self.access("gui", details["account_revision"], "AUTH_REQUIRED")
        self.assertFalse({"google_grant", "owner_grant", "deadline"} & self.service.vault.read()[self.instance].keys())

    def test_cancel_or_unlink_after_browser_consent_blocks_commit(self):
        def cancelled(*args):
            self.stop.cancel()
            return self.consent.return_value

        self.consent.side_effect = cancelled
        with self.assertRaises(AppError) as caught:
            self.approve()
        # Consent.check uses CONFLICT when cancellation wins the storage race.
        self.assertEqual(caught.exception.code, "CONFLICT")
        self.assertEqual(self.service.details("studio"), self.initial)
        self.stop = google_channel.SignInConsent()

        def raced(*args):
            self.unlink()
            return self.consent.return_value

        self.consent.side_effect = raced
        with self.assertRaises(AppError) as caught:
            self.approve()
        self.assertEqual(caught.exception.code, "CONFLICT")
        self.assertNotIn("owner_grant", self.service.vault.read()[self.instance])


class OwnerLookup(unittest.TestCase):
    def setUp(self):
        self.entry = dict(id=VIDEO, snippet=dict(channelId=CHANNEL["id"], title="Árvíz",
                                                 publishedAt="2026-03-07T08:30:01Z"),
                          status=dict(privacyStatus="private"))
        self.file = dict(id=VIDEO, fileDetails=dict(fileName="phone.mov", fileSize="123456",
                                                   durationMs="12500", videoStreams=[
                                                       dict(widthPixels=1920, heightPixels=1080,
                                                            rotation="clockwise")]))
        self.api = self.enterContext(patch.object(google_channel, "_google"))

    def lookup(self):
        self.api.side_effect = [dict(items=[self.entry]), dict(items=[self.file])]
        return owner_download._lookup("fixture-only", CHANNEL["id"], VIDEO)

    def test_single_owner_file_metadata(self):
        self.assertEqual(self.lookup(), dict(id=VIDEO, channel_id=CHANNEL["id"], title="Árvíz",
                                             filename="phone.mov", size=123456, duration=12.5,
                                             width=1080, height=1920, upload_date="20260307"))
        self.assertEqual(self.api.call_count, 2)
        for call, part in zip(self.api.call_args_list, ("snippet,status", "fileDetails")):
            host, path = call.args
            self.assertEqual(host, "www.googleapis.com")
            self.assertEqual(urlsplit(path).path, "/youtube/v3/videos")
            query = parse_qs(urlsplit(path).query)
            self.assertEqual(query["part"], [part])
            self.assertEqual(query["id"], [VIDEO])
            self.assertEqual(call.kwargs, {"token": "fixture-only"})

    def test_foreign_or_public_upload_never_requests_file_details(self):
        self.entry["snippet"]["channelId"] = "UC" + "z" * 22
        with self.assertRaises(AppError) as caught:
            self.lookup()
        self.assertEqual(caught.exception.code, "POLICY_DENIED")
        for status in ("public", "unlisted"):
            self.entry["status"]["privacyStatus"] = status
            self.assertIsNone(self.lookup())
        self.assertEqual(self.api.call_count, 3)

    def test_reject_swapped_video_during_owner_only_lookup(self):
        self.file["id"] = "def123abc45"
        with self.assertRaises(AppError) as caught:
            self.lookup()
        self.assertEqual(caught.exception.code, "UNAVAILABLE")
