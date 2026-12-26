"""Local session lifecycle. Only the interactive owner methods accept approval."""
from __future__ import annotations

import io
import re
import secrets
import time
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone

from .account_policy import allowed, authorize, check_scope, owner
from .contracts import AppError, TOOLS, validate_schema
from .profile_store import ProfileStore, _find, locked
from .session_vault import SessionVault, read_source

GUI = {'channel': 'gui'}
PERMISSIONS = ('cli', 'mcp', 'cli_disconnect', 'mcp_disconnect')


def _revision():
    return 'c' + secrets.token_hex(16)


def _media(record):
    return bool(record.get('session') or record.get('owner_grant'))


def _pending(record):
    return next((r for r in record['requests'] if r['state'] == 'pending'), None)


def _close(req, state, when):
    req.pop('choices', None)
    req.pop('choice_revision', None)
    req.update(state=state, closed=when)


def _refresh(record, now):
    if record.get('deadline') and record['deadline'] <= now:
        record['state'] = 'expired'
    live = []
    for req in record['requests']:
        if req['state'] == 'pending' and not req['start'] <= now < req['expiry']:
            _close(req, 'expired', req['expiry'])
        if req.get('closed', now) + 86400 > now:
            live.append(req)
    record['requests'] = live


def _lookup(record, request_id, context):
    for req in record['requests']:
        if req['id'] == request_id and (owner(context) == req['owner'] or context['channel'] == 'gui'):
            return req
    raise AppError('POLICY_DENIED')


def _summary(profile, record, context, req=None):
    state = record['state']
    can_use = state == 'linked' and (context['channel'] == 'gui' or record.get(context['channel'], False))
    action = {'guest_only': 'choose_profile', 'unlinked': 'connect', 'expired': 'renew',
              'linked': 'use_account' if can_use else 'ask_owner',
              'unavailable': 'check_local', 'revoked': 'none'}[state]
    if req and req['state'] == 'pending':
        action = 'approve_locally'
    return dict(profile=profile, state=state, account_revision=record['revision'],
                can_use=can_use, next_action=action, request_id=req['id'] if req else None,
                request_kind=req['kind'] if req else None, request_state=req['state'] if req else None,
                expires_at=datetime.fromtimestamp(req['expiry'], timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
                if req else None)


class AccountService:
    def __init__(self, home):
        self.store = ProfileStore(home)
        self.vault = SessionVault(home)
        # Only interactive development windows may opt in. Never take this from RPC arguments.
        self.allow_source_client = False

    @contextmanager
    def _transaction(self, profile, context, operation='account_status', instance=None, cancellation=None,
                     *, lock_timeout=5):
        from .profile_store import DraftId
        with locked(self.store.home, timeout=lock_timeout):
            current = _find(self.store.read()[0], profile)['profile_instance_id']
            if isinstance(current, DraftId):
                raise AppError('CONFIG_ERROR', 'Save this profile before connecting a YouTube account.')
            authorize(operation, profile, current, context)
            if instance is not None and current != instance:
                raise AppError('CONFLICT')
            records = self.vault.read()
            before = deepcopy(records.get(current))
            if current not in records:
                records[current] = dict(profile=profile, revision=_revision(), state='unlinked', requests=[])
            record = records[current]
            if record['profile'] != profile:
                raise AppError('CONFIG_ERROR')
            _refresh(record, time.time())
            yield record
            # Polls must persist expiry and the first revision, but an unchanged
            # status check need not replace the vault while another reader uses it.
            if record != before:
                self.vault.write(records, cancellation=cancellation)

    def prepare_delete(self, name, instance, confirmed_gui):
        # Called under the profile lock. A GUI confirmation applies only to
        # the currently unlocked instance. Machine clients cannot supply it.
        records = self.vault.read()
        record = records.get(instance)
        if record is not None and record.get('profile') != name:
            raise AppError('CONFIG_ERROR')
        lock = record.get('desktop_lock') if record else None
        if confirmed_gui is not None and confirmed_gui != (instance, lock):
            raise AppError('CONFLICT')
        if record is None:
            return None
        _refresh(record, time.time())
        if confirmed_gui is None and (lock or _media(record) or _pending(record)):
            raise AppError('CONFLICT', 'Turn off Windows Hello, cancel pending requests and disconnect first.')
        del records[instance]
        return records

    def desktop_lock(self, profile, instance):
        """Only the interactive desktop uses this gate. Automation has separate explicit grants."""
        from .profile_store import DraftId
        if profile == 'default' or isinstance(instance, DraftId):
            return None
        if not self.vault.directory.exists():
            return None
        with locked(self.store.home):
            if _find(self.store.read()[0], profile)['profile_instance_id'] != instance:
                raise AppError('CONFLICT')
            record = self.vault.read().get(instance, {})
            if record and record['profile'] != profile:
                raise AppError('CONFIG_ERROR')
            return record.get('desktop_lock')

    def set_desktop_lock(self, profile, instance, previous):
        """Toggle after OS verification, only for the exact profile the user reviewed."""
        if profile == 'default' or not instance:
            raise AppError('INVALID_REQUEST')
        with self._transaction(profile, GUI, instance=instance) as record:
            if previous != record.get('desktop_lock'):
                raise AppError('CONFLICT')
            if previous:
                record.pop('desktop_lock')
                return None
            record['desktop_lock'] = _revision()
            return record['desktop_lock']

    def execute(self, operation, args, context):
        validate_schema(TOOLS[operation]['inputSchema'], args)
        profile = args['profile']
        if profile == 'default':
            if operation != 'account_status':
                raise AppError('INVALID_REQUEST')
            if 'request_id' in args or context.get('channel') not in ('gui', 'cli'):
                raise AppError('POLICY_DENIED')
            return _summary(profile, dict(state='guest_only', revision=None), context)
        with self._transaction(profile, context, operation) as record:
            req = None
            if 'request_id' in args:
                req = _lookup(record, args['request_id'], context)
            if operation == 'account_cancel':
                if req['state'] != 'pending':
                    raise AppError('CONFLICT')
                _close(req, 'cancelled', time.time())
            elif operation == 'account_disconnect':
                if context['channel'] != 'gui' and not record.get(context['channel'] + '_disconnect'):
                    raise AppError('POLICY_DENIED')
                if record['revision'] != args['account_revision'] or not _media(record):
                    raise AppError('CONFLICT')
                self._disconnect(record)
            elif operation in ('account_connect', 'account_renew'):
                req = self._start(record, operation.removeprefix('account_'), args, context)
            status = _summary(profile, record, context, req)
            if operation == 'account_status' and record.get('google_channel'):
                # The channel may be linked while no media access has been granted.
                # Do not expose the channel name, IDs or provider tokens to callers.
                if record.get('owner_grant'):
                    permission = ('renew' if status['state'] == 'expired' else
                                  'ready' if status['can_use'] else 'allow_client')
                else:
                    permission = 'review_access' if record.get('session') or _pending(record) else 'enable_export'
                status['private_originals'] = permission
            return status

    @staticmethod
    def _start(record, kind, args, context):
        if record.get('owner_grant'):
            raise AppError('CONFLICT', 'Manage private upload access in Settings → YouTube.')
        identity = owner(context)
        key = args['idempotency_key']
        for old in record['requests']:
            if old['owner'] == identity and old['key'] == key:
                if (old['state'] == 'pending' and old['kind'] == kind and
                        old['revision'] == args['account_revision']):
                    return old
                raise AppError('CONFLICT')
        if (_pending(record) or record['revision'] != args['account_revision']
                or (kind == 'renew') != bool(record.get('session'))):
            raise AppError('CONFLICT')
        now = time.time()
        req = dict(id='q_' + secrets.token_hex(16), kind=kind, owner=identity, start=now,
                   expiry=now + 600, key=key, revision=record['revision'], state='pending')
        record['requests'].append(req)
        return req

    @staticmethod
    def _invalidate(record):
        record['revision'] = _revision()
        req = _pending(record)
        if req:
            _close(req, 'superseded', time.time())

    @classmethod
    def _disconnect(cls, record):
        cls._invalidate(record)
        record.pop('owner_grant', None)
        record.pop('session', None)
        record.pop('deadline', None)
        record.pop('session_method', None)
        record.update(state='revoked', method='off', **dict.fromkeys(PERMISSIONS, False))

    def details(self, profile, request_id=None, *, lock_timeout=5):
        if profile == 'default':
            return dict(self.execute('account_status', dict(profile=profile), GUI),
                        channel=None, method='off', browser='Automatic', session_method=None,
                        **dict.fromkeys(PERMISSIONS, False))
        with self._transaction(profile, GUI, lock_timeout=lock_timeout) as record:
            req = _lookup(record, request_id, GUI) if request_id else _pending(record)
            return self._details(profile, record, req)

    @staticmethod
    def _details(profile, record, req):
        pending = req is not None and req['state'] == 'pending'
        source = record.get('session_method', 'saved') if _media(record) else None
        return dict(_summary(profile, record, GUI, req),
                    choice_revision=req.get('choice_revision') if pending else None,
                    method=record.get('method', source or 'off'),
                    browser=record.get('browser', 'Automatic'), session_method=source,
                    google_channel=deepcopy(record.get('google_channel')),
                    google_revision=record.get('google_revision'),
                    channel=req['owner'].partition(':')[0] if req else None,
                    pending_permissions=deepcopy(req.get('choices', dict.fromkeys(PERMISSIONS, False)))
                    if pending else None,
                    **{k: record.get(k, False) for k in PERMISSIONS})

    def save_connection(self, profile, previous, method, browser, choices):
        """Save the reviewed local settings without approving a sign-in request."""
        if (profile == 'default' or not isinstance(previous, dict)
                or method not in ('off', 'browser', 'file', 'firefox', 'saved', 'original')
                or (method == 'saved' and previous.get('method') != 'saved')
                or browser not in ('Automatic', 'Default browser', 'Chrome', 'Edge')
                or not isinstance(choices, dict)):
            raise AppError('INVALID_REQUEST')
        with self._transaction(profile, GUI) as record:
            req = _pending(record)
            if previous != self._details(profile, record, req) or (req and req['revision'] != record['revision']):
                raise AppError('CONFLICT')
            if (method == 'original') != bool(record.get('owner_grant')) and method not in ('off', 'browser'):
                raise AppError('INVALID_REQUEST')
            expected = set(PERMISSIONS) if req or _media(record) else set()
            if set(choices) != expected or any(type(value) is not bool for value in choices.values()):
                raise AppError('INVALID_REQUEST')
            if method in ('off', 'browser'):
                if _media(record) or req or any(record.get(key) for key in PERMISSIONS):
                    self._disconnect(record)
                elif method != previous['method'] or browser != previous['browser']:
                    self._invalidate(record)
                if method == 'off':
                    self._clear_channel(record)
            elif req:
                req['choices'] = choices.copy()
                req['choice_revision'] = _revision()
            elif any(record.get(key, False) != value for key, value in choices.items()):
                self._invalidate(record)
                record.update(choices)
            record.update(method=method, browser=browser)

    @staticmethod
    def _clear_channel(record):
        if record.get('owner_grant'):
            AccountService._disconnect(record)
        # An empty slot after unlink must not match an older sign-in still open in another window.
        if record.pop('google_channel', None) is not None:
            record['google_revision'] = _revision()
        record.pop('google_grant', None)

    def saved_channel(self, profile, instance, revision):
        """Only for the desktop worker. Do not send this object to the UI or media engine."""
        from .google_channel import Connection
        if profile == 'default' or not instance or not revision:
            raise AppError('CONFLICT')
        with self._transaction(profile, GUI, instance=instance) as record:
            if revision != record.get('google_revision') or not record.get('google_grant'):
                raise AppError('CONFLICT', 'The channel changed. Reopen Settings and try again.')
            grant = record['google_grant']
            return Connection(dict(record['google_channel']), grant['client_id'], grant['refresh_token'])

    def check_upload(self, profile, instance, lock, revision, url, cancellation):
        """Check a single owner-initiated Studio action without changing media permissions."""
        from .contracts import source
        from .google_channel import recheck
        ident, _ = source(url)
        cancellation.check()
        if not revision or not instance or profile == 'default' or self.desktop_lock(profile, instance) != lock:
            raise AppError('CONFLICT')
        saved = self.saved_channel(profile, instance, revision)
        checked = recheck(self.google_client(), saved, cancellation, upload_id=ident)
        # A long network call must not hold the file lock or survive a change of identity.
        with self._transaction(profile, GUI, instance=instance, cancellation=cancellation) as record:
            cancellation.check()
            client = self._current_client()
            if (client is None or client.client_id != checked.client_id or record.get('desktop_lock') != lock
                    or checked.channel['id'] != saved.channel['id']
                    or revision != record.get('google_revision') or saved.channel != record.get('google_channel')):
                raise AppError('CONFLICT', 'Profile access changed. Reopen this profile and try again.')
            if checked.refresh_token != saved.refresh_token:
                record['google_grant']['refresh_token'] = checked.refresh_token
                record['google_revision'] = _revision()
            return record['google_revision']

    def set_channel(self, profile, previous, channel, cancellation=None, *, instance=None, revision=None):
        """Commit a verified channel separately from media grants and pending requests."""
        from .google_channel import Connection, valid_title
        connection = channel if isinstance(channel, Connection) else None
        if connection:
            channel = connection.channel
            if not instance or channel is None:
                raise AppError('INVALID_REQUEST')
        if profile == 'default' or (channel is not None and (
                not isinstance(channel, dict) or set(channel) != {'id', 'title'}
                or not isinstance(channel['id'], str) or not re.fullmatch(r'UC[\w-]{22}', channel['id'], re.ASCII)
                or not valid_title(channel['title']))):
            raise AppError('INVALID_REQUEST')
        with self._transaction(profile, GUI, instance=instance, cancellation=cancellation,
                               lock_timeout=0 if channel is None else 5) as record:
            if previous != record.get('google_channel') or revision != record.get('google_revision'):
                raise AppError('CONFLICT', 'The channel changed. Reopen Settings and try again.')
            if channel and previous and previous['id'] != channel['id']:
                raise AppError('CONFLICT', 'Select the original channel or unlink it before changing accounts.')
            if cancellation is not None:
                cancellation.check()
            if channel is None:
                self._clear_channel(record)
                return record.get('google_revision')
            record['google_channel'] = dict(channel)
            if connection:
                client = self._current_client()
                if client is None or connection.client_id != client.client_id:
                    raise AppError('CONFLICT', 'Sign-in settings changed. Reopen Settings and try again.')
                record['google_grant'] = dict(client_id=connection.client_id, refresh_token=connection.refresh_token)
                record['google_revision'] = _revision()
            elif record.get('google_grant') or revision:
                raise AppError('CONFLICT')
            return record.get('google_revision')

    def _current_client(self):
        # Called with the profile lock held. Check again at commit after the network round trip.
        from .google_channel import publisher_client, restore_client, source_client
        # A previous developer/test override must not shadow the signed installer.
        embedded = publisher_client()
        if embedded is not None:
            return embedded
        saved = self.vault.read().get('_google_desktop')
        if saved is not None:
            return restore_client(saved)
        return source_client() if self.allow_source_client else None

    def approve_originals(self, profile, instance, lock, revision, account_revision, cancellation, open_url):
        """Only the local user can approve Google export for an already linked channel."""
        from . import owner_grant
        if profile == 'default' or not instance or not revision:
            raise AppError('POLICY_DENIED')

        def verify(record):
            cancellation.check()
            if (record.get('desktop_lock') != lock or revision != record.get('google_revision')
                    or not record.get('google_grant') or not record.get('google_channel')
                    or record['revision'] != account_revision or _pending(record) or record.get('session')):
                raise AppError('CONFLICT', 'Access changed. Reopen this profile.')
            client = self._current_client()
            if not client or record['google_grant']['client_id'] != client.client_id:
                raise AppError('AUTH_REQUIRED', 'Reconnect the channel before enabling private uploads.')
            return client

        with self._transaction(profile, GUI, instance=instance) as record:
            client = verify(record)
        grant = owner_grant.connect(client, open_url, cancellation)
        with self._transaction(profile, GUI, instance=instance, cancellation=cancellation) as record:
            if (verify(record) != client or grant.get('client_id') != client.client_id
                    or grant.get('scope') != owner_grant.SCOPE):
                raise AppError('CONFLICT')
            self._invalidate(record)
            # Every new grant starts desktop-only. No permissions carry over to another account.
            until = grant.get('refresh_expires_at') if grant.get('refresh_token') else grant['expires_at']
            record.update(owner_grant=grant, deadline=until, state='linked', method='original',
                          session_method='original', **dict.fromkeys(PERMISSIONS, False))
            return record['revision']

    def google_client(self, *, timeout=5):
        with locked(self.store.home, timeout=timeout):
            return self._current_client()

    def configure_google(self, client):
        from .google_channel import serialize_client
        with locked(self.store.home):
            records = self.vault.read()
            if client is None:
                records.pop('_google_desktop', None)
            else:
                records['_google_desktop'] = serialize_client(client)
            self.vault.write(records)

    def save_choices(self, profile, request_id, previous, choices):
        """Local UI draft only. Neither access checks nor approval read the draft."""
        if (profile == 'default' or set(choices) != set(PERMISSIONS)
                or not all(type(v) is bool for v in choices.values())):
            raise AppError('INVALID_REQUEST')
        with self._transaction(profile, GUI) as record:
            req = _lookup(record, request_id, GUI)
            if (req['state'] != 'pending' or req['revision'] != record['revision']
                    or previous != req.get('choices', dict.fromkeys(PERMISSIONS, False))):
                raise AppError('CONFLICT')
            req['choices'] = choices.copy()
            req['choice_revision'] = _revision()

    def _decide(self, profile, request_id, session=None, deadline=0, *, cancellation=None, method=None,
                choice_revision=None, **permissions):
        if profile == 'default':
            raise AppError('INVALID_REQUEST')
        with self._transaction(profile, GUI, cancellation=cancellation) as record:
            req = _lookup(record, request_id, GUI)
            if req['state'] != 'pending' or req['revision'] != record['revision']:
                raise AppError('CONFLICT')
            # Another window may have changed the proposed grants during sign-in.
            if session and choice_revision != req.get('choice_revision'):
                raise AppError('CONFLICT')
            now = time.time()
            if session and deadline and deadline <= now:
                raise AppError('AUTH_REQUIRED')
            _close(req, 'approved' if session else 'denied', now)
            if session:
                record.update(session=session, deadline=deadline, state='linked', method=method, session_method=method,
                              revision=_revision(), **permissions)
            return _summary(profile, record, GUI, req)

    def deny(self, profile, request_id):
        return self._decide(profile, request_id)

    def approve(self, profile, request_id, path, *, choice_revision=None, cli=False, mcp=False,
                cli_disconnect=False, mcp_disconnect=False):
        from .account_check import check_session
        current = self.details(profile, request_id)
        if current['request_state'] != 'pending' or current['choice_revision'] != choice_revision:
            raise AppError('CONFLICT')
        session, deadline = read_source(path)
        check_session(session)
        return self._decide(profile, request_id, session, deadline, method='file', choice_revision=choice_revision,
                            cli=cli, mcp=mcp,
                            cli_disconnect=cli_disconnect, mcp_disconnect=mcp_disconnect)

    def approve_sign_in(self, profile, request_id, login, *, cancellation=None, choice_revision=None, cli=False, mcp=False,
                        cli_disconnect=False, mcp_disconnect=False):
        """Only reached from the interactive confirmation. Recheck the request after network I/O."""
        from .account_check import check_session

        def pending():
            if cancellation is not None:
                cancellation.check()
            current = self.details(profile, request_id)
            if current['request_state'] != 'pending' or current['choice_revision'] != choice_revision:
                raise AppError('CONFLICT')

        pending()
        session, deadline = login.finish(profile, request_id)
        pending()
        check_session(session, online=True, check=pending)
        pending()
        return self._decide(profile, request_id, session, deadline, method='firefox', choice_revision=choice_revision,
                            cancellation=cancellation, cli=cli, mcp=mcp,
                            cli_disconnect=cli_disconnect, mcp_disconnect=mcp_disconnect)

    def test_connection(self, profile, account_revision):
        from .account_check import check_session
        if profile == 'default':
            raise AppError('INVALID_REQUEST')

        def current():
            with self._transaction(profile, GUI) as record:
                if record['revision'] != account_revision or record['state'] != 'linked' or not record.get('session'):
                    raise AppError('CONFLICT')
                return record['session']

        # Never hold the profile lock across network I/O.
        check_session(current(), online=True, check=current)
        current()

    def permissions(self, profile, account_revision, *, cli=False, mcp=False,
                    cli_disconnect=False, mcp_disconnect=False):
        if profile == 'default':
            raise AppError('INVALID_REQUEST')
        with self._transaction(profile, GUI) as record:
            if record['revision'] != account_revision or not _media(record):
                raise AppError('CONFLICT')
            choices = dict(cli=cli, mcp=mcp, cli_disconnect=cli_disconnect, mcp_disconnect=mcp_disconnect)
            if any(record.get(key, False) != value for key, value in choices.items()):
                self._invalidate(record)
                record.update(choices)
            return _summary(profile, record, GUI)

    def viewer_revision(self, profile, instance, desktop_lock, *, previous=None):
        """Resolve an explicit desktop retry without granting access or exposing the session."""
        if profile == 'default' or not instance:
            raise AppError('INVALID_REQUEST')
        # A browser launch is not proof of verification. Only an independently
        # approved media session can be used, even if a channel grant exists.
        with self._transaction(profile, GUI, instance=instance, lock_timeout=0) as record:
            if (record.get('desktop_lock') != desktop_lock
                    or previous is not None and record['revision'] != previous):
                raise AppError('CONFLICT')
            if record['state'] != 'linked' or not record.get('session'):
                raise AppError('AUTH_REQUIRED')
            return record['revision']

    def access(self, args, instance_id, context):
        guest = dict(access_mode='guest', account_revision=None)
        name = args.get('profile', 'default')
        strict = args.get('require_account', False)
        if (strict and (args.get('guest') or name == 'default')
                or 'account_revision' in args and not strict):
            raise AppError('INVALID_REQUEST')
        from .profile_store import DraftId
        if isinstance(instance_id, DraftId) and strict:
            raise AppError('AUTH_REQUIRED')
        if name == 'default' or args.get('guest') or isinstance(instance_id, DraftId):
            return guest
        if not allowed(name, instance_id, context):
            if strict:
                raise AppError('POLICY_DENIED')
            return guest
        try:
            records = self.vault.read()
        except AppError:
            if strict:
                raise
            return guest
        record = records.get(instance_id)
        if not record or record['profile'] != name or not _media(record):
            if strict:
                raise AppError(
                    'AUTH_REQUIRED', 'This profile has no approved download session.',
                    'Google channel verification does not grant download access. '
                    'For your own upload, select Settings → YouTube → Enable private originals. '
                    'Allow CLI or MCP there if needed.')
            return guest
        if context['channel'] != 'gui' and not record.get(context['channel']):
            if strict:
                raise AppError('POLICY_DENIED')
            return guest
        _refresh(record, time.time())
        if record['state'] != 'linked':
            if strict:
                raise AppError('AUTH_REQUIRED')
            return guest
        if args.get('account_revision', record['revision']) != record['revision']:
            raise AppError('CONFLICT')
        access = dict(access_mode='linked', account_revision=record['revision'])
        if record.get('owner_grant'):
            access['private_uploads'] = True
        return access

    @contextmanager
    def guard(self, args, instance_id, context, access):
        """Hold across final publication only. Recheck under the disconnect lock."""
        if access['access_mode'] == 'guest':
            yield None
            return
        profile = args.get('profile', 'default')
        with locked(self.store.home):
            current = _find(self.store.read()[0], profile)['profile_instance_id']
            if current != instance_id:
                raise AppError('CONFLICT')
            authorize('account_status', profile, instance_id, context)
            record = self.vault.read().get(instance_id)
            if profile == 'default' or not record or record['profile'] != profile:
                raise AppError('POLICY_DENIED')
            _refresh(record, time.time())
            check_scope(record, context, access)
            yield record

    def session(self, args, instance_id, context, access):
        with self.guard(args, instance_id, context, access) as record:
            return io.StringIO(record['session']) if record and record.get('session') else None
