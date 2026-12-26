"""Offline Windows consent tests using a synthetic session."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yt_downloader import app_paths
from yt_downloader.account_service import AccountService
from yt_downloader.contracts import AppError
from yt_downloader.profile_store import ProfileStore


CLI = dict(channel="cli")
OFF = dict(cli=False, mcp=False, cli_disconnect=False, mcp_disconnect=False)
ON = dict.fromkeys(OFF, True)


@unittest.skipUnless(os.name == "nt", "Windows DPAPI required")
class AccountChoicesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home = Path(folder.name)
        self.enterContext(patch.object(app_paths, "DEFAULT_CONFIG_PATH", home / "missing"))
        store = ProfileStore(home)
        store.execute("create_profile", dict(name="studio", revision=store.execute("profiles", {})["revision"]))
        self.instance = store.resolve(dict(profile="studio"))[1]
        self.service = AccountService(home)
        self.session = home / "fixture.txt"
        self.session.write_text("# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tLOGIN_INFO\tsynthetic\n.youtube.com\tTRUE\t/\tTRUE\t0\tSAPISID\tsynthetic\n.youtube.com\tTRUE\t/\tTRUE\t0\tTEST\tsynthetic\n", "ascii")

    def start(self, key="first", operation="account_connect"):
        revision = self.service.details("studio")["account_revision"]
        args = dict(profile="studio", account_revision=revision, idempotency_key=key)
        return self.service.execute(operation, args, CLI)["request_id"]

    def conflict(self, request, previous, choices):
        with self.assertRaises(AppError) as error:
            self.service.save_choices("studio", request, previous, choices)
        self.assertEqual(error.exception.code, "CONFLICT")

    def test_draft_is_local_and_never_grants_access(self):
        request = self.start()
        self.assertEqual(self.service.details("studio")["pending_permissions"], OFF)
        self.service.save_choices("studio", request, OFF, ON)
        self.conflict(request, OFF, dict(OFF, cli=True))
        details = self.service.details("studio", request)
        self.assertEqual(details["pending_permissions"], ON)
        self.assertFalse(details["can_use"])
        self.assertEqual({key: details[key] for key in OFF}, OFF)
        args = dict(profile="studio", request_id=request)
        self.assertNotIn("pending_permissions", self.service.execute("account_status", args, CLI))
        for key in ("choices", "pending_permissions", "cli"):
            with self.subTest(key=key), self.assertRaises(AppError):
                self.service.execute("account_status", {**args, key: True if key == "cli" else OFF}, CLI)
        self.service.approve("studio", request, self.session, choice_revision=details["choice_revision"])
        self.assertEqual(self.service.access(dict(profile="studio"), self.instance, CLI)["access_mode"], "guest")
        self.conflict(request, ON, OFF)
        renewal = self.start("renew", "account_renew")
        self.assertEqual(self.service.details("studio", renewal)["pending_permissions"], OFF)

    def test_session_expiring_during_check_cannot_be_approved(self):
        request = self.start()
        with patch("yt_downloader.account_service.read_source", return_value=("synthetic", 1)), \
                patch("yt_downloader.account_check.check_session"), self.assertRaises(AppError) as error:
            self.service.approve("studio", request, self.session, **ON)
        self.assertEqual(error.exception.code, "AUTH_REQUIRED")
        status = self.service.details("studio", request)
        self.assertEqual(status["request_state"], "pending")
        self.assertFalse(status["can_use"])

    def test_closed_requests_do_not_share_choices(self):
        for state in ("cancelled", "denied", "expired"):
            with self.subTest(state=state):
                request = self.start(state)
                self.assertEqual(self.service.details("studio", request)["pending_permissions"], OFF)
                self.service.save_choices("studio", request, OFF, ON)
                if state == "cancelled":
                    self.service.execute("account_cancel", dict(profile="studio", request_id=request), CLI)
                elif state == "denied":
                    self.service.deny("studio", request)
                else:
                    with patch("yt_downloader.account_service.time.time", return_value=1):
                        self.assertEqual(self.service.details("studio", request)["request_state"], state)
                details = self.service.details("studio", request)
                self.assertEqual(details["request_state"], state)
                self.assertIsNone(details["pending_permissions"])
                self.conflict(request, ON, OFF)
        self.assertEqual(self.service.details("studio", self.start("fresh"))["pending_permissions"], OFF)

    def test_unchanged_permissions_preserve_renewal_and_revision(self):
        self.service.approve("studio", self.start(), self.session, cli=True)
        request = self.start("renew", "account_renew")
        self.service.save_choices("studio", request, OFF, ON)
        revision = self.service.details("studio")["account_revision"]
        self.service.permissions("studio", revision, cli=True)
        details = self.service.details("studio", request)
        self.assertEqual(details["account_revision"], revision)
        self.assertEqual(details["request_state"], "pending")
        self.assertEqual(details["pending_permissions"], ON)
        self.assertFalse(details["mcp"])
        self.assertFalse(details["cli_disconnect"])

    def test_owner_revision_guards_both_approval_sources(self):
        for firefox in (False, True):
            with self.subTest(firefox=firefox):
                request = self.start("firefox" if firefox else "file")
                self.service.save_choices("studio", request, OFF, ON)
                revision = self.service.details("studio")["choice_revision"]

                def approve(token):
                    if firefox:
                        from unittest.mock import Mock
                        login = Mock()
                        login.finish.return_value = ("synthetic", 0)
                        return self.service.approve_sign_in("studio", request, login, choice_revision=token, **ON)
                    return self.service.approve("studio", request, self.session, choice_revision=token, **ON)

                def change_draft(*args, **kwargs):
                    self.service.save_choices("studio", request, ON, OFF)

                with patch("yt_downloader.account_check.check_session", side_effect=change_draft) as check:
                    with self.assertRaises(AppError) as error:
                        approve(revision)
                    self.assertEqual(error.exception.code, "CONFLICT")
                    check.assert_called_once()
                    with self.assertRaises(AppError) as stale:
                        approve(revision)
                    self.assertEqual(stale.exception.code, "CONFLICT")
                    check.assert_called_once()
                current = self.service.details("studio")
                self.assertEqual(current["request_state"], "pending")
                self.assertFalse(current["can_use"])
                self.assertEqual(self.service.access(dict(profile="studio"), self.instance, CLI)["access_mode"], "guest")
                with patch("yt_downloader.account_check.check_session"):
                    self.assertTrue(approve(current["choice_revision"])["can_use"])
                self.service.execute("account_disconnect", dict(profile="studio",
                    account_revision=self.service.details("studio")["account_revision"]), CLI)
