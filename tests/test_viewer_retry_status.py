"""Desktop retry checks with isolated synthetic account records."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from yt_downloader import profile_store
from yt_downloader.account_service import AccountService
from yt_downloader.contracts import AppError


@unittest.skipUnless(os.name == 'nt', 'Current-user Windows DPAPI required')
class ViewerRetryStatus(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        legacy = patch.object(profile_store.app_paths, 'DEFAULT_CONFIG_PATH', home / 'missing')
        legacy.start()
        self.addCleanup(legacy.stop)
        self.service = AccountService(home)
        store = self.service.store
        store.execute('create_profile', dict(name='editor', revision=store.execute('profiles', {})['revision']))
        self.instance = store.resolve(dict(profile='editor'))[1]
        self.lock = self.service.set_desktop_lock('editor', self.instance, None)
        self.args = ('editor', self.instance, self.lock)
        self.record = self.service.vault.read()[self.instance]
        self.revision = self.record['revision']

    def link(self):
        self.record.update(state='linked', session='synthetic-private-data', deadline=time.time() + 3600)
        self.service.vault.write({self.instance: self.record})

    def test_only_media_revision_returned_without_changing_grants(self):
        self.link()
        for previous in (None, self.revision):
            result = self.service.viewer_revision(*self.args, previous=previous)
            self.assertIs(type(result), str)
            self.assertEqual(result, self.revision)
        self.assertEqual(self.service.vault.read(), {self.instance: self.record})

    def test_missing_channel_only_and_expired_require_media_sign_in(self):
        for changes in ({}, {'google_channel': {'id': 'synthetic'}, 'google_grant': {'refresh_token': 'fixture'}},
                        {'state': 'linked', 'session': 'expired-fixture', 'deadline': time.time() - 1}):
            with self.subTest(fields=list(changes)):
                self.service.vault.write({self.instance: dict(self.record, **changes)})
                with self.assertRaises(AppError) as error:
                    self.service.viewer_revision(*self.args)
                self.assertEqual(error.exception.code, 'AUTH_REQUIRED')

    def test_retry_rejects_stale_window_or_revision_and_guest(self):
        self.link()
        for args, previous, code in (
            (('editor', 'other-instance', self.lock), None, 'CONFLICT'),
            (('editor', self.instance, None), None, 'CONFLICT'),
            (self.args, 'old-revision', 'CONFLICT'),
            (('default', self.instance, self.lock), None, 'INVALID_REQUEST'),
        ):
            with self.subTest(args=args, previous=previous):
                with self.assertRaises(AppError) as error:
                    self.service.viewer_revision(*args, previous=previous)
                self.assertEqual(error.exception.code, code)
