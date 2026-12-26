"""Exercise profile and account use cases through the host boundary, fully offline."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yt_downloader import app_paths
from yt_downloader.application import Application
from yt_downloader.contracts import AppError, resource, validate_schema


class ApplicationAccounts151(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = self.home = Path(tmp.name)
        legacy = patch.object(app_paths, 'DEFAULT_CONFIG_PATH', home / 'missing')
        legacy.start()
        self.addCleanup(legacy.stop)
        self.gui = Application(dict(channel='gui', home=home))
        self.cli = Application(dict(channel='cli', home=home))
        self.basic = Application(dict(channel='mcp', home=home, client_id='one'))
        self.profile = dict(profile='studio')
        self.rev = self.ok(self.gui, 'profiles')['revision']
        self.rev = self.ok(self.cli, 'create_profile', name='studio', revision=self.rev)['revision']
        self.ident = self.cli.execution(self.profile)['instance']
        self.context = dict(channel='mcp', home=home, toolset='extended', client_id='agent',
                            account_profiles={'studio':self.ident}, account_management=True)
        self.extended = Application(self.context)

    def ok(self, app, op, **args):
        reply = app.execute(op, args)
        self.assertEqual(reply['exit_code'], 0, (op,reply['error']))
        validate_schema(resource('data-result.schema.json'), reply)
        return reply['data']

    def test_profile_writes_and_boundaries(self):
        self.assertEqual(self.basic.execute('save_profile', dict(name='studio', revision=self.rev,
                                                                settings={}))['exit_code'], 13)
        self.ok(self.gui, 'save_profile', name='studio', revision=self.rev, settings=dict(quality='2160p'))
        self.assertEqual(self.basic.execution(self.profile)['options']['quality'], '2160p')
        self.assertEqual(self.cli.execution({})['options']['quality'], '1080p')
        self.assertEqual(self.cli.execute('save_profile', dict(name='studio', revision=self.rev,
                                                              settings={}))['exit_code'], 17)
        self.assertEqual(self.basic.execute('account_status', self.profile)['exit_code'], 13)
        self.assertFalse((self.home / 'profiles.sqlite').exists())

    @unittest.skipUnless(os.name == 'nt', 'Current-user Windows DPAPI required')
    def test_consent_scope_guest_and_stale_instances(self):
        status = self.ok(self.extended, 'account_status', **self.profile)
        args = dict(self.profile, account_revision=status['account_revision'], idempotency_key='sample')
        request = self.ok(self.extended, 'account_connect', **args)
        query = dict(self.profile, request_id=request['request_id'])
        other = Application(dict(self.context, client_id='other'))
        self.assertEqual(other.execute('account_status', query)['exit_code'], 13)
        self.assertEqual(self.cli.execute('account_cancel', query)['exit_code'], 13)
        session = self.home / 'synthetic.txt'
        session.write_text('# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tLOGIN_INFO\tsynthetic\n.youtube.com\tTRUE\t/\tTRUE\t0\tSAPISID\tsynthetic\n.youtube.com\tTRUE\t/\tTRUE\t0\tTEST\tsynthetic\n','ascii')
        self.gui.accounts.approve('studio', request['request_id'], session, mcp=True)
        self.assertTrue(self.ok(self.extended, 'account_status', **query)['can_use'])
        self.assertFalse(self.ok(self.cli, 'account_status', **self.profile)['can_use'])
        linked = self.extended.execution(self.profile)
        self.assertEqual(linked['access']['access_mode'], 'linked')
        self.assertEqual(self.cli.execution(self.profile)['access']['access_mode'], 'guest')
        self.assertEqual(self.basic.execution(self.profile)['access']['access_mode'], 'guest')
        with patch.object(self.extended.accounts.vault, 'read', side_effect=AssertionError):
            guest = self.extended.execution(dict(self.profile, guest=True))
            self.assertEqual(guest['access']['access_mode'], 'guest')
            self.assertNotEqual(guest['scope'], linked['scope'])
        with self.assertRaises(AppError):
            self.basic.execution(dict(self.profile, require_account=True))
        args = dict(self.profile, account_revision=linked['access']['account_revision'])
        self.assertEqual(self.extended.execute('account_disconnect', args)['exit_code'], 13)
        self.ok(self.gui, 'account_disconnect', **args)
        rev = self.ok(self.cli, 'delete_profile', name='studio', revision=self.rev)['revision']
        self.ok(self.cli, 'create_profile', name='studio', revision=rev)
        self.assertNotEqual(self.cli.execution(self.profile)['instance'], self.ident)
        self.assertEqual(self.extended.execute('account_status', self.profile)['exit_code'], 13)
