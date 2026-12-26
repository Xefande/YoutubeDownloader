"""Offline local connection settings, with synthetic sessions only."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from yt_downloader import app_paths
from yt_downloader.account_service import AccountService, PERMISSIONS
from yt_downloader.contracts import AppError

OFF = dict.fromkeys(PERMISSIONS, False)
ON = dict.fromkeys(PERMISSIONS, True)
CLI = dict(channel="cli")
CHANNEL = dict(id="UC" + "a" * 22, title="Example")


@unittest.skipUnless(os.name == "nt", "Windows DPAPI required")
class ConnectionChoices(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home = Path(folder.name)
        self.enterContext(patch.object(app_paths, "DEFAULT_CONFIG_PATH", home / "missing"))
        self.service = AccountService(home)
        store = self.service.store
        store.execute("create_profile", dict(name="studio", revision=store.execute("profiles", {})["revision"]))
        self.instance = store.resolve(dict(profile="studio"))[1]
        self.enterContext(patch("yt_downloader.account_check.check_session"))
        self.enterContext(patch("yt_downloader.account_service.read_source", return_value=("synthetic", 0)))

    def details(self):
        return self.service.details("studio")

    def start(self, renew=False):
        args = dict(profile="studio", account_revision=self.details()["account_revision"],
                    idempotency_key="renew" if renew else "first")
        return self.service.execute("account_renew" if renew else "account_connect", args, CLI)["request_id"]

    def save(self, previous, method, choices=None):
        self.service.save_connection("studio", previous, method, "Edge", {} if choices is None else choices)

    def conflict(self, previous, choices=None):
        with self.assertRaises(AppError) as error:
            self.save(previous, "off", choices)
        self.assertEqual(error.exception.code, "CONFLICT")

    def test_local_preference_and_late_request(self):
        initial = self.details()
        self.save(initial, "browser")
        self.conflict(initial)
        self.assertEqual(self.details()["browser"], "Edge")
        self.assertIsNone(self.details()["session_method"])
        self.assertTrue({"method", "browser", "session_method"}.isdisjoint(
            self.service.execute("account_status", dict(profile="studio"), CLI)))
        before = self.details()
        request = self.start()
        self.conflict(before)
        pending = self.details()
        self.save(pending, "file", ON)
        self.assertEqual(self.details()["pending_permissions"], ON)
        self.assertFalse(self.details()["can_use"])
        self.conflict(pending, ON)
        before = self.details()
        self.service.save_choices("studio", request, ON, OFF)
        self.conflict(before, ON)
        self.save(self.details(), "browser", OFF)
        self.assertEqual(self.service.details("studio", request)["request_state"], "superseded")

    def test_source_grants_and_revocation(self):
        self.service.approve("studio", self.start(), "fixture", **ON)
        linked = self.details()
        self.assertEqual(linked["session_method"], "file")
        self.save(linked, "firefox", OFF)
        current = self.details()
        self.assertEqual((current["method"], current["session_method"]), ("firefox", "file"))
        self.assertNotEqual(linked["account_revision"], current["account_revision"])
        self.assertFalse(current["cli"])
        request = self.start(True)
        self.save(self.details(), "firefox", ON)
        self.assertFalse(self.details()["cli"])
        login = Mock()
        login.finish.return_value = ("synthetic", 0)
        self.service.approve_sign_in("studio", request, login, choice_revision=self.details()["choice_revision"], **ON)
        self.assertEqual(self.details()["session_method"], "firefox")
        previous = self.details()
        self.service.set_channel("studio", None, CHANNEL)
        self.conflict(previous, ON)
        self.save(self.details(), "browser", ON)
        after = self.details()
        self.assertEqual(after["google_channel"], CHANNEL)
        self.assertIsNone(after["session_method"])
        self.assertEqual({key: after[key] for key in PERMISSIONS}, OFF)
        self.assertEqual(self.service.access(dict(profile="studio"), self.instance, CLI)["access_mode"], "guest")
        self.save(after, "off")
        self.assertIsNone(self.details()["google_channel"])

    def test_legacy_expired_and_guest(self):
        with self.service._transaction("studio", dict(channel="gui")) as record:
            record.update(session="synthetic", deadline=1, state="linked", **ON)
        legacy = self.details()
        self.assertEqual((legacy["method"], legacy["session_method"]), ("saved", "saved"))
        self.save(legacy, "saved", OFF)
        self.save(self.details(), "off", OFF)
        self.assertEqual(self.details()["state"], "revoked")
        with self.assertRaises(AppError):
            self.save(self.details(), "saved")
        with self.assertRaises(AppError):
            self.service.save_connection("default", self.service.details("default"), "browser", "Chrome", {})
