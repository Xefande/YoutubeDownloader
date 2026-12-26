"""Synthetic OAuth, archive state and profile persistence boundaries."""
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from yt_downloader import owner_grant as owner
from yt_downloader.contracts import AppError

LINK = "https://storage.googleapis.com/bucket/archive.zip?signature=hidden"
READY = dict(state="COMPLETE", urls=[LINK])
JOB = dict(archiveJobId="123-abc", accessType="ACCESS_TYPE_ONE_TIME")


class OwnerGrantTests(unittest.TestCase):
    def setUp(self):
        self.client = owner.google._Client("app.apps.googleusercontent.com", "local_secret")
        self.reply = dict(access_token="private_token", expires_in=3600,
                          token_type="Bearer", scope=owner.SCOPE)
        patcher = patch.object(owner.google, "_google", return_value=self.reply)
        self.api = patcher.start()
        self.addCleanup(patcher.stop)
        self.save = Mock()
        self.progress = Mock()
        self.check = Mock()
        self.grant = self.exchange()
        self.api.reset_mock()

    def exchange(self):
        return owner._exchange(self.client, dict(grant_type="authorization_code", code="code"),
                               threading.Event(), time.monotonic() + 30)

    def fetch(self):
        return owner.urls(self.client, self.grant, self.check, self.progress, self.save)

    def test_isolated_scope(self):
        with patch.object(owner.google, "authorize", return_value=self.grant) as authorize:
            stop = threading.Event()
            owner.connect(self.client, None, stop)
            authorize.assert_called_once_with(self.client, None, stop,
                                              "https://www.googleapis.com/auth/dataportability.youtube.private_videos",
                                              owner._exchange)
        for scope in (None, owner.SCOPE + " openid", owner.google._SCOPE):
            self.reply["scope"] = scope
            with self.assertRaises(AppError):
                self.exchange()

    def test_reuse_one_time_archive_and_request_fresh_links(self):
        self.api.side_effect = [JOB, {"state": "IN_PROGRESS"}, READY, READY]
        with patch.object(owner.time, "sleep"):
            self.assertEqual(self.fetch(), [LINK])
            self.assertEqual(self.fetch(), [LINK])
        start, *reads = self.api.call_args_list
        self.assertEqual(start.args, ("dataportability.googleapis.com", "/v1/portabilityArchive:initiate"))
        self.assertEqual(start.kwargs["body"], {"resources": ["youtube.private_videos"]})
        self.assertTrue(start.kwargs["json_body"])
        for read in reads:
            self.assertEqual(read.args, ("dataportability.googleapis.com",
                                         "/v1/archiveJobs/123-abc/portabilityArchiveState"))
            self.assertEqual(read.kwargs, {"token": "private_token"})
        self.assertEqual(self.save.call_args_list[0].args[0]["archiveJobId"], "123-abc")
        self.assertNotIn("hidden", str(self.save.call_args_list))
        self.assertNotIn("private_token", str(self.progress.call_args_list))

    def test_refresh_rotates_credentials_and_reuses_job(self):
        self.grant.update(JOB, expires_at=1, refresh_token="old")
        self.api.side_effect = [dict(self.reply, access_token="new", refresh_token="rotated",
                                     refresh_token_expires_in=600), READY]
        self.assertEqual(self.fetch(), [LINK])
        body = parse_qs(self.api.call_args_list[0].kwargs["body"])
        self.assertEqual(body["refresh_token"], ["old"])
        self.assertEqual(self.api.call_args.kwargs["token"], "new")
        updated = self.save.call_args.args[0]
        self.assertEqual(updated["refresh_token"], "rotated")
        self.assertGreater(updated["refresh_expires_at"], time.time())

    def test_invalid_or_expired_grant_stops_before_api_call(self):
        for fields in (dict(expires_at=0), dict(expires_at=0, refresh_token="r", refresh_expires_at=1),
                       dict(scope=owner.google._SCOPE), dict(client_id="other"), dict(archiveJobId="../x")):
            self.grant = dict(self.exchange(), **fields)
            self.api.reset_mock()
            with self.assertRaises(AppError) as caught:
                self.fetch()
            self.assertEqual(caught.exception.code, "AUTH_REQUIRED")
            self.api.assert_not_called()

    def test_missing_time_based_archive_replaced_once(self):
        self.grant.update(JOB, accessType="ACCESS_TYPE_TIME_BASED", completed_at=1)
        self.api.side_effect = [AppError("JOB_NOT_FOUND"), dict(JOB, archiveJobId="new"), READY]
        self.fetch()
        self.assertIn("/new/", self.api.call_args.args[1])

    def test_missing_recent_archive_does_not_consume_another_export(self):
        self.grant.update(JOB, accessType="ACCESS_TYPE_TIME_BASED", completed_at=int(time.time()))
        self.api.side_effect = AppError("JOB_NOT_FOUND")
        with self.assertRaises(AppError) as caught:
            self.fetch()
        self.assertEqual(caught.exception.code, "UNAVAILABLE")
        self.assertTrue(caught.exception.retryable)
        self.assertEqual(self.api.call_count, 1)
        self.save.assert_not_called()

    def test_server_expiry_retries_only_state_read_once_and_keeps_refresh_deadline(self):
        deadline = int(time.time()) + 604800
        self.grant.update(JOB, refresh_token="existing", refresh_expires_at=deadline)
        reply = dict(self.reply, access_token="renewed")
        self.api.side_effect = [AppError("AUTH_REQUIRED"), reply, AppError("AUTH_REQUIRED")]
        with self.assertRaises(AppError) as caught:
            self.fetch()
        self.assertEqual(caught.exception.code, "AUTH_REQUIRED")
        self.assertEqual(self.api.call_count, 3)
        self.assertEqual(self.api.call_args_list[0].args, self.api.call_args.args)
        self.assertEqual(self.api.call_args.kwargs["token"], "renewed")
        self.assertEqual(self.save.call_args.args[0]["refresh_expires_at"], deadline)
        self.assertEqual(self.save.call_args.args[0]["refresh_token"], "existing")

    def test_expired_consent_stops_even_with_unexpired_access_token(self):
        self.grant.update(refresh_token="existing", refresh_expires_at=1)
        with self.assertRaises(AppError) as caught:
            self.fetch()
        self.assertEqual(caught.exception.code, "AUTH_REQUIRED")
        self.api.assert_not_called()

    def test_export_denial_identifies_permission_without_leaking_google_data(self):
        self.api.side_effect = AppError("POLICY_DENIED", "hidden")
        with self.assertRaises(AppError) as caught:
            self.fetch()
        self.assertEqual(caught.exception.code, "POLICY_DENIED")
        self.assertIn("private video export", caught.exception.message)
        self.assertNotIn("hidden", str(caught.exception.as_dict()))
        self.assertEqual(self.api.call_count, 1)
        self.save.assert_not_called()

    def test_missing_single_use_job_cannot_start_another_export(self):
        self.grant.update(JOB)
        self.api.side_effect = AppError("JOB_NOT_FOUND")
        with self.assertRaises(AppError):
            self.fetch()
        self.assertEqual(self.api.call_count, 1)

    def test_cancel_after_initiate_retains_job(self):
        def cancel():
            if self.api.called:
                raise AppError("CANCELLED")

        self.check.side_effect = cancel
        self.api.return_value = JOB
        with self.assertRaises(AppError) as caught:
            self.fetch()
        self.assertEqual(caught.exception.code, "CANCELLED")
        self.assertEqual(self.save.call_args.args[0]["archiveJobId"], "123-abc")

    def test_reject_external_links_and_redact_errors(self):
        self.grant.update(JOB)
        for result in (dict(state="COMPLETE", urls=[LINK, "https://evil.example/x?hidden"]),
                       dict(state="FAILED"), OSError("hidden"), AppError("UNAVAILABLE", "hidden")):
            self.api.side_effect = [result]
            with self.assertRaises(AppError) as caught:
                self.fetch()
            self.assertNotIn("hidden", str(caught.exception.as_dict()))
        self.save.assert_not_called()
