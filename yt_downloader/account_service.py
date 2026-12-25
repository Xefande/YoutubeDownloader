"""Local session lifecycle. Only the interactive owner methods accept approval."""
from __future__ import annotations

import io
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


def _pending(record):
    return next((r for r in record['requests'] if r['state'] == 'pending'), None)


def _refresh(record, now):
    if record.get('deadline') and record['deadline'] <= now:
        record['state'] = 'expired'
    live = []
    for req in record['requests']:
        if req['state'] == 'pending' and not req['start'] <= now < req['expiry']:
            req.update(state='expired', closed=req['expiry'])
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

    @contextmanager
    def _transaction(self, profile, context, operation='account_status', instance=None):
        from .profile_store import DraftId
        with locked(self.store.home):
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
                self.vault.write(records)

    def check_delete(self, name, instance):
        # Caller holds the same profile lock.
        records = self.vault.read()
        if instance in records:
            record = records[instance]
            _refresh(record, time.time())
            if record.get('session') or _pending(record):
                raise AppError('CONFLICT', 'Cancel the request and disconnect first.')
            del records[instance]
            self.vault.write(records)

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
                req.update(state='cancelled', closed=time.time())
            elif operation == 'account_disconnect':
                if context['channel'] != 'gui' and not record.get(context['channel'] + '_disconnect'):
                    raise AppError('POLICY_DENIED')
                if record['revision'] != args['account_revision'] or not record.get('session'):
                    raise AppError('CONFLICT')
                self._invalidate(record)
                record.pop('session')
                record.pop('deadline', None)
                record.update(state='revoked', **dict.fromkeys(PERMISSIONS, False))
            elif operation in ('account_connect', 'account_renew'):
                req = self._start(record, operation.removeprefix('account_'), args, context)
            return _summary(profile, record, context, req)

    @staticmethod
    def _start(record, kind, args, context):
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
            req.update(state='superseded', closed=time.time())

    def details(self, profile, request_id=None):
        if profile == 'default':
            return dict(self.execute('account_status', dict(profile=profile), GUI),
                        channel=None, **dict.fromkeys(PERMISSIONS, False))
        with self._transaction(profile, GUI) as record:
            req = _lookup(record, request_id, GUI) if request_id else _pending(record)
            return dict(_summary(profile, record, GUI, req),
                        channel=req['owner'].partition(':')[0] if req else None,
                        **{k: record.get(k, False) for k in PERMISSIONS})

    def _decide(self, profile, request_id, session=None, deadline=0, **permissions):
        if profile == 'default':
            raise AppError('INVALID_REQUEST')
        with self._transaction(profile, GUI) as record:
            req = _lookup(record, request_id, GUI)
            if req['state'] != 'pending' or req['revision'] != record['revision']:
                raise AppError('CONFLICT')
            req.update(state='approved' if session else 'denied', closed=time.time())
            if session:
                record.update(session=session, deadline=deadline, state='linked',
                              revision=_revision(), **permissions)
            return _summary(profile, record, GUI, req)

    def deny(self, profile, request_id):
        return self._decide(profile, request_id)

    def approve(self, profile, request_id, path, *, cli=False, mcp=False,
                cli_disconnect=False, mcp_disconnect=False):
        if self.details(profile, request_id)['request_state'] != 'pending':
            raise AppError('CONFLICT')
        session, deadline = read_source(path)
        return self._decide(profile, request_id, session, deadline, cli=cli, mcp=mcp,
                            cli_disconnect=cli_disconnect, mcp_disconnect=mcp_disconnect)

    def permissions(self, profile, account_revision, *, cli=False, mcp=False,
                    cli_disconnect=False, mcp_disconnect=False):
        if profile == 'default':
            raise AppError('INVALID_REQUEST')
        with self._transaction(profile, GUI) as record:
            if record['revision'] != account_revision or not record.get('session'):
                raise AppError('CONFLICT')
            self._invalidate(record)
            record.update(cli=cli, mcp=mcp, cli_disconnect=cli_disconnect, mcp_disconnect=mcp_disconnect)
            return _summary(profile, record, GUI)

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
        if not record or record['profile'] != name or not record.get('session'):
            if strict:
                raise AppError('AUTH_REQUIRED')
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
        return dict(access_mode='linked', account_revision=record['revision'])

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
            return io.StringIO(record['session']) if record else None
