"""Local-only consent exercised through public CLI and MCP dispatchers."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout, redirect_stderr
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from yt_downloader import app_paths, cli, mcp_server
from yt_downloader.application import Application
from yt_downloader.contracts import AppError, PROTOCOLS, resource, validate_schema

PROFILE = dict(profile='studio')
FIXTURE = '# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tLOGIN_INFO\tsynthetic\n.youtube.com\tTRUE\t/\tTRUE\t0\tSAPISID\tsynthetic\n.youtube.com\tTRUE\t/\tTRUE\t0\tTEST_ONLY\tsynthetic_151\n'


@unittest.skipUnless(os.name == 'nt', 'Current-user Windows DPAPI required')
class AccountChannels151(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = self.home = Path(tmp.name)
        for p in (patch.dict(os.environ, {'YTDOWNLOADER_HOME': str(home)}),
                  patch.object(app_paths, 'DEFAULT_CONFIG_PATH', home / 'missing')):
            p.start()
            self.addCleanup(p.stop)
        self.gui = Application(dict(channel='gui', home=home))
        self.path = home / 'local-owner-file.txt'
        self.path.write_text(FIXTURE, 'ascii')
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.addCleanup(self.pool.shutdown)
        rev = self.gui.profiles.execute('profiles', {})['revision']
        self.gui.profiles.execute('create_profile', dict(name='studio', revision=rev))
        self.instance = self.gui.execution(PROFILE)['instance']

    def check_clean(self, raw):
        for private in ('TEST_ONLY', 'synthetic_151', 'youtube.com', self.path.name, str(self.home)):
            self.assertNotIn(private, raw)

    def cli_call(self, op, args):
        out, err = io.StringIO(), io.StringIO()
        argv = cli.to_argv(op, args)[1:]
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.run(argv)
        self.assertEqual(err.getvalue(), '')
        self.check_clean(out.getvalue())
        reply = json.loads(out.getvalue())
        self.assertEqual(reply['exit_code'], code)
        return reply

    def rpc(self, modern, **flags):
        context = dict(channel='mcp', home=self.home, toolset='extended', client_id='one',
                       account_profiles={'studio':self.instance}, account_management=True,
                       account_disconnect=True)
        context.update(flags)
        output = io.BytesIO()
        server = mcp_server.Server(context, output)
        counter = 0

        def send(method, params=None, notify=False):
            nonlocal counter
            counter += 1
            params = dict(params or {})
            if modern:
                params['_meta'] = {mcp_server.VERSION: PROTOCOLS[0], mcp_server.CAPABILITIES: {}}
            request = dict(jsonrpc='2.0', method=method, params=params)
            if not notify:
                request['id'] = counter
            start = output.tell()
            server.receive(request, self.pool)
            self.pool.submit(lambda: None).result(10)
            raw = output.getvalue()[start:].decode('utf8')
            self.check_clean(raw)
            if notify:
                self.assertEqual(raw, '')
                return None
            answer = json.loads(raw)
            self.assertEqual(answer['id'], counter)
            return answer

        if modern:
            send('server/discover')
        else:
            send('initialize', dict(protocolVersion=PROTOCOLS[1], capabilities={},
                                   clientInfo=dict(name='local-test', version='1')))
            send('notifications/initialized', notify=True)

        def call(op, args):
            reply = send('tools/call', dict(name='ytd_' + op, arguments=args))
            if 'error' in reply:
                return reply
            body = reply['result']
            self.assertEqual(json.loads(body['content'][0]['text']), body['structuredContent'])
            self.assertEqual(body['isError'], bool(body['structuredContent']['exit_code']))
            return body['structuredContent']

        return call, Application(context)

    def exercise(self, call, app):
        def ok(op, **extra):
            result = call('account_' + op, dict(PROFILE, **extra))
            self.assertEqual(result['exit_code'], 0, (op, result.get('error')))
            validate_schema(resource('data-result.schema.json'), result)
            return result['data']

        start = ok('status')['account_revision']
        req = ok('connect', account_revision=start, idempotency_key='cancel-me')
        self.assertEqual(ok('cancel', request_id=req['request_id'])['request_state'], 'cancelled')
        pending = ok('connect', account_revision=start, idempotency_key='link-me')
        self.gui.accounts.approve('studio', pending['request_id'], self.path, cli=True, mcp=True)
        granted = ok('status', request_id=pending['request_id'])
        self.assertTrue(granted['can_use'])
        scope = app.execution(PROFILE)
        self.assertEqual(scope['access']['access_mode'], 'linked')
        self.assertEqual(app.execution(dict(PROFILE, guest=True))['access']['access_mode'], 'guest')
        denied = call('account_disconnect', dict(PROFILE, account_revision=granted['account_revision']))
        self.assertEqual(denied['exit_code'], 13)
        renew = ok('renew', account_revision=granted['account_revision'],
                   idempotency_key='renew-me')
        self.gui.accounts.approve('studio', renew['request_id'], self.path, cli=True, mcp=True,
                                  cli_disconnect=True, mcp_disconnect=True)
        refreshed = ok('status', request_id=renew['request_id'])
        self.assertNotEqual(refreshed['account_revision'], granted['account_revision'])
        self.assertNotEqual(scope['scope'], app.execution(PROFILE)['scope'])
        with self.assertRaises(AppError):
            app.accounts.session(PROFILE, self.instance, app.context, scope['access'])
        ok('disconnect', account_revision=refreshed['account_revision'])
        self.assertEqual(app.execution(PROFILE)['access']['access_mode'], 'guest')
        request = ok('connect', account_revision=ok('status')['account_revision'],
                     idempotency_key='reconnect')
        self.gui.accounts.approve('studio', request['request_id'], self.path)
        self.assertFalse(ok('status', request_id=request['request_id'])['can_use'])
        self.assertEqual(app.execution(PROFILE)['access']['access_mode'], 'guest')
        with self.assertRaises(AppError):
            app.execution(dict(PROFILE, require_account=True))
        self.assertNotIn('synthetic_151', (self.home / 'profiles.json').read_text('utf8'))

    def test_interactive_cli_account_commands(self):
        self.exercise(self.cli_call, Application(dict(home=self.home, channel='cli')))

    def test_stateful_mcp_account_commands(self):
        self.exercise(*self.rpc(False))

    def test_stateless_mcp_account_commands(self):
        self.exercise(*self.rpc(True))

    def test_every_account_command_denied_without_startup_grant(self):
        rev = self.gui.accounts.details('studio')['account_revision']
        for modern in (False, True):
            hidden, _ = self.rpc(modern, account_profiles={}, account_management=False, account_disconnect=False)
            stale, _ = self.rpc(modern, account_profiles={'studio':'wrong-instance'})
            for verb, fields in [
                ('status', {}), ('connect', dict(account_revision=rev, idempotency_key='key1')),
                ('renew', dict(account_revision=rev, idempotency_key='key2')),
                ('cancel', dict(request_id='q_missing01')), ('disconnect', dict(account_revision=rev)),
            ]:
                op = 'account_' + verb
                args = dict(PROFILE, **fields)
                self.assertEqual(hidden(op, args)['error']['code'], -32602)
                self.assertEqual(stale(op, args)['exit_code'], 13)

    def test_cli_cannot_take_over_remote_requests_or_revoke_ungranted_links(self):
        remote, _ = self.rpc(False)
        rev = self.gui.accounts.details('studio')['account_revision']
        req = remote('account_connect',dict(PROFILE, account_revision=rev, idempotency_key='remote'))
        details = dict(PROFILE, request_id=req['data']['request_id'])
        for operation in ('account_status','account_cancel'):
            self.assertEqual(self.cli_call(operation,details)['exit_code'],13)
        second = dict(PROFILE, account_revision=rev, idempotency_key='separate')
        self.assertEqual(self.cli_call('account_connect',second)['exit_code'],17)
        self.gui.accounts.approve('studio',details['request_id'],self.path)
        self.assertEqual(self.cli_call('account_renew',second)['exit_code'],17)
        current = self.gui.accounts.details('studio')['account_revision']
        denied = self.cli_call('account_disconnect',dict(PROFILE, account_revision=current))
        self.assertEqual(denied['exit_code'],13)
