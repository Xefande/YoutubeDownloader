"""Decisions depend on trusted caller context, never on a model-provided identity."""
from .contracts import AppError


def owner(context):
    channel = context.get('channel')
    if channel in ('cli', 'gui'):
        return channel
    if channel == 'mcp' and context.get('client_id'):
        return 'mcp:' + context['client_id']
    raise AppError('POLICY_DENIED')


def allowed(profile, instance, context):
    channel = context.get('channel')
    return channel in ('cli', 'gui') or (
        channel == 'mcp' and context.get('client_id') and
        context.get('account_profiles', {}).get(profile) == instance)


def authorize(operation, profile, instance, context):
    if not allowed(profile, instance, context):
        raise AppError('POLICY_DENIED')
    if context['channel'] == 'mcp':
        if operation == 'account_disconnect':
            if not context.get('account_disconnect'):
                raise AppError('POLICY_DENIED')
        elif operation != 'account_status' and not context.get('account_management'):
            raise AppError('POLICY_DENIED')


def check_scope(record, context, access):
    if access.get('access_mode') != 'linked' or not access.get('account_revision'):
        raise AppError('POLICY_DENIED')
    if access['account_revision'] != record['revision']:
        raise AppError('CONFLICT')
    if context['channel'] != 'gui' and not record.get(context['channel']):
        raise AppError('POLICY_DENIED')
    if record['state'] != 'linked':
        raise AppError('AUTH_REQUIRED')
