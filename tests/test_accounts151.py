"""Synthetic session fixtures only. No browser, user profile, or online request."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yt_downloader import profile_store as ps
from yt_downloader.account_service import AccountService
from yt_downloader.contracts import AppError
from yt_downloader.session_vault import read_source

HEADER = '# Netscape HTTP Cookie File\n'
ROW = '.youtube.com\tTRUE\t/\tTRUE\t0\tTEST_ONLY\tsynthetic_151\n'
CLI = dict(channel='cli')
GUI = dict(channel='gui')


@unittest.skipUnless(os.name == 'nt', 'Current-user Windows DPAPI required')
class Accounts151(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = self.home = Path(tmp.name)
        legacy = patch.object(ps.app_paths, 'DEFAULT_CONFIG_PATH', home / 'missing')
        legacy.start()
        self.addCleanup(legacy.stop)
        self.store = ps.ProfileStore(home)
        self.service = AccountService(home)
        self.args = dict(profile='editor')
        self.store.execute('create_profile', dict(name='editor', revision=self.store.execute('profiles', {})['revision']))
        self.instance = self.store.resolve(self.args)[1]
        self.path = home / 'fixture.txt'
        self.path.write_text(HEADER + ROW, 'ascii')
        self.mcp = dict(channel='mcp', account_profiles={'editor': self.instance}, client_id='one',
                        account_management=True)

    def start(self, key='demo', op='account_connect'):
        summary = self.service.execute('account_status', self.args, CLI)
        args = dict(self.args, account_revision=summary['account_revision'], idempotency_key=key)
        response = self.service.execute(op, args, CLI)
        self.assertEqual(self.service.execute(op, args, CLI), response)
        return response['request_id']

    def test_guest_no_read_and_strict_errors(self):
        with patch.object(self.service.vault, 'read', side_effect=AssertionError):
            for args in ({}, dict(profile='default'), dict(self.args, guest=True)):
                self.assertEqual(self.service.access(args, self.instance, CLI)['access_mode'], 'guest')
        with self.assertRaises(AppError) as err:
            self.service.access(dict(self.args, require_account=True), self.instance, CLI)
        self.assertEqual(err.exception.code, 'AUTH_REQUIRED')

    def test_synthetic_consent_fencing_and_revoke(self):
        request = self.start()
        with self.assertRaises(AppError):
            self.service.execute('account_status', dict(self.args, request_id=request), self.mcp)
        with self.assertRaises(AppError):
            self.store.execute('delete_profile', dict(name='editor', revision=self.store.execute('settings', {})['revision']))
        fixture = HEADER + ROW + '.youtube.com\tTRUE\t/\tTRUE\t0\tLOGIN_INFO\tsynthetic\n.youtube.com\tTRUE\t/\tTRUE\t0\tSAPISID\tsynthetic\n'
        self.path.write_text(fixture, 'ascii')
        data = self.service.approve('editor', request, self.path, cli=True)
        self.assertTrue(data['can_use'])
        access = self.service.access(self.args, self.instance, CLI)
        self.assertEqual(access['access_mode'], 'linked')
        self.assertEqual(self.service.access(self.args, self.instance, self.mcp)['access_mode'], 'guest')
        self.assertNotIn(b'synthetic_151', self.service.vault.path.read_bytes())
        self.assertNotIn(b'synthetic_151', self.store.path.read_bytes())
        with self.service.session(self.args, self.instance, CLI, access) as stream:
            self.assertIn('synthetic_151', stream.read())
            stream.truncate(0)
        renew = self.start('another', 'account_renew')
        self.service.deny('editor', renew)
        self.assertEqual(access, self.service.access(self.args, self.instance, CLI))
        with self.assertRaises(AppError):
            self.service.execute('account_disconnect', dict(self.args, account_revision=data['account_revision']), CLI)
        self.service.execute('account_disconnect', dict(self.args, account_revision=data['account_revision']), GUI)
        with self.assertRaises(AppError):
            self.service.session(self.args, self.instance, CLI, access)
        self.assertEqual(self.path.read_text('ascii'), fixture)

    def test_pending_scope_replay_and_timeout(self):
        req = self.start()
        args = dict(self.args, request_id=req)
        with patch('yt_downloader.account_service.time.time', return_value=1):
            data = self.service.execute('account_status', args, CLI)
            self.assertEqual(data['request_state'], 'expired')
        with self.assertRaises(AppError):
            self.service.approve('editor', req, self.path, cli=True)

    def test_import_denies_ambiguous_mixed_and_expired(self):
        for body in (ROW + ROW, ROW + ROW.replace('youtube.com','example.org'),
                     ROW.replace('\t0\t','\t1\t'), ROW.replace('\t/\t','\t/abc\t'),
                     ROW.replace('TRUE\t0','FALSE\t0'), 'x' * 1048577):
            self.path.write_text(HEADER + body, 'ascii')
            with self.assertRaises(AppError):
                read_source(self.path)

    def test_guest_recovers_from_vault_failure(self):
        self.start()
        self.service.vault.path.write_bytes(b'bad')
        self.assertEqual(self.service.access(self.args, self.instance, CLI)['access_mode'], 'guest')
        with self.assertRaises(AppError) as error:
            self.service.access(dict(self.args, require_account=True), self.instance, CLI)
        self.assertEqual(error.exception.code, 'CONFIG_ERROR')

    def test_install_identity_and_onefile_restart(self):
        import uuid
        from yt_downloader import session_vault
        installation = self.home / 'application'
        installation.mkdir()
        marker = installation / '.installation-id'
        with patch.object(ps.app_paths, 'APP_DIR', installation):
            marker.write_text(str(uuid.uuid4()), 'ascii')
            self.start()
            with patch.object(session_vault, '__file__', str(self.home / 'other' / 'module.py')):
                self.assertIn(self.instance, AccountService(self.home).vault.read())
            for replacement in ('invalid', str(uuid.uuid4())):
                marker.write_text(replacement, 'ascii')
                with self.assertRaises(AppError):
                    self.service.vault.read()
