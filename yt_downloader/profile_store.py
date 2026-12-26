"""Versioned local profiles. Readers use atomic snapshots, writers share a lock."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
import uuid
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from datetime import date
from pathlib import Path

from . import app_paths
from .config import AppConfig
from .contracts import AppError, TOOLS, resource, validate_schema, loads
from .presets import QUALITY_PRESETS

BUILT_IN = ['en', 'de', 'hu', 'it', 'fr', 'es', 'sk', 'cs', 'pl']
VIDEO = {'quality', 'fallback', 'bitrate_kbps', 'container', 'video_codec', 'max_fps', 'dynamic_range', 'video_track_id'}
ENCODING = {'audio_bitrate_kbps', 'channels', 'sample_rate_hz'}
AUDIO = {'audio_lang', 'audio_languages', 'all_audio', 'audio_track_ids'}
SUBS = {'subtitles', 'all_subtitles', 'subtitle_track_ids'}
FACTORY = dict(mode='video', quality='1080p', container='auto', audio_lang='default', subtitles=[])


def language(value):
    if (not isinstance(value, str) or len(value) > 40 or
            not re.fullmatch('[a-zA-Z]{2,8}(-[a-zA-Z0-9]{1,8})*', value)
            or value.lower() in ('cz', 'default', 'original', 'all')):
        raise AppError('INVALID_REQUEST', 'Invalid language code.')
    first, *parts = value.lower().split('-')
    return '-'.join([first, *(p.upper() if len(p) == 2 else p.title()
                              if len(p) == 4 and p.isalpha() else p for p in parts)])


def _codes(values):
    result = [language(v) for v in values]
    if len(set(result)) != len(result):
        raise AppError('INVALID_REQUEST', 'Duplicate language.')
    return result


def _normalize(options):
    for key in ('audio_languages', 'subtitles'):
        if key in options:
            options[key] = _codes(options[key])
    if 'audio_lang' in options and options['audio_lang'] not in ('default', 'original'):
        options['audio_lang'] = language(options['audio_lang'])
    if 'after' in options:
        try:
            date.fromisoformat(options['after'])
        except ValueError:
            raise AppError('INVALID_REQUEST', 'Invalid calendar date.') from None
    return options


def merge_options(*layers):
    result = {}
    for layer in layers:
        drop = set()
        for selectors in (AUDIO, SUBS):
            if selectors.intersection(layer):
                drop.update(selectors)
        if 'all_audio' in layer:
            drop.update(('strict_language', 'audio_kind'))
        if layer.get('subtitles') == []:
            drop.update(('subtitle_source', 'subtitle_layout', 'subtitle_format', 'strict_subtitles'))
        if 'quality' in layer:
            drop.add('fallback')
        mode = layer.get('mode')
        if mode and mode not in ('video', 'video_only'):
            drop.update(VIDEO | {'audio_layout', 'subtitle_layout'})
        if mode in ('video_only', 'subtitles'):
            drop.update(AUDIO | {'strict_language', 'audio_kind', 'audio_layout'})
        if mode in ('video_only', 'subtitles', 'video', 'audio_original'):
            drop.update(ENCODING)
        if mode in ('flac', 'wav'):
            drop.add('audio_bitrate_kbps')
        for field in drop:
            result.pop(field, None)
        result.update(layer)
    return result


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _profile(display_name):
    return dict(display_name=display_name, settings={}, extra_languages=[],
                remembered_subtitles=[], profile_instance_id=str(uuid.uuid4()))


def _gui_defaults(profile):
    # Video, the default audio track and unlimited bitrate already come from FACTORY.
    profile['settings'].update(quality='2160p', subtitles=['en'])
    profile['remembered_subtitles'] = ['en']


def migration_report():
    """Return only migration metadata. Exclude custom template values and unknown keys."""
    path = Path(app_paths.DEFAULT_CONFIG_PATH)
    if not path.exists():
        return dict(source_sha256=None, unknown_count=0, manual_fields=[])
    try:
        content = path.read_bytes()
        raw = loads(content.decode('utf-8-sig'))
        if not isinstance(raw, dict):
            raise ValueError
        factory = AppConfig()
        manual = [field for field in ('folder_template', 'file_template')
                  if field in raw and raw[field] != getattr(factory, field)]
        return dict(source_sha256=hashlib.sha256(content).hexdigest(),
                    unknown_count=len(set(raw).difference(vars(factory))), manual_fields=manual)
    except (ValueError, OSError, TypeError, RecursionError, AppError):
        raise AppError('CONFIG_ERROR', 'Check the previous settings file.') from None


def _initial():
    profile = _profile('default')
    profile['profile_instance_id'] = '00000000-0000-4000-8000-000000000001'
    data = dict(schema_version=1, revision='initial', profiles={'default': profile}, settings={})
    path = Path(app_paths.DEFAULT_CONFIG_PATH)
    if not path.exists():
        return data, True
    content = path.read_bytes()
    raw = loads(content.decode('utf-8-sig'))
    if not isinstance(raw, dict):
        raise ValueError
    data['revision'] = hashlib.sha256(content).hexdigest()
    if raw.get('out_dir'):
        data['settings']['output'] = str((path.parent / raw['out_dir']).resolve())
    options = profile['settings']
    for key in ('after', 'concurrent_fragments', 'retries', 'fragment_retries'):
        if raw.get(key) is not None:
            options[key] = raw[key]
    if 'open_folder_after' in raw:
        data['settings']['open_folder_after'] = raw['open_folder_after']
    if raw.get('audio_only'):
        options['mode'] = 'mp3' if 'mp3' in raw.get('audio_label', '') else 'm4a'
    else:
        height = QUALITY_PRESETS[raw.get('quality_label', '1080p max')]
        options['quality'] = f'{height}p' if height else 'best'
        if height:
            options['fallback'] = 'lower'
        if raw.get('max_video_bitrate_kbps'):
            options['bitrate_kbps'] = raw['max_video_bitrate_kbps']
        if raw.get('merge_output_format'):
            options['container'] = raw['merge_output_format']
    for key, old, new in [('folder_template', '%(upload_date>%Y-%m-%d)s+%(title).120B', '{date}+{title}'),
                          ('file_template', '%(id)s.%(ext)s', '{id}.{ext}')]:
        if raw.get(key) == old:
            options[key] = new

    def migrate(code):
        return 'cs' if code.lower() == 'cz' else language(code)

    codes = list(dict.fromkeys(migrate(c) for c in raw.get('subs_langs', [])))
    profile['remembered_subtitles'] = codes
    options['subtitles'] = codes if raw.get('subs') else []
    if raw.get('audio_track_lang', 'default') not in ('default', 'original'):
        options['audio_lang'] = migrate(raw['audio_track_lang'])
        codes = codes + [options['audio_lang']]
    profile['extra_languages'] = list(dict.fromkeys(c for c in codes if c not in BUILT_IN))
    # An unmarked 1.5.0 file can contain deliberately disabled subtitles. Even
    # with a marker, any user edit makes the legacy settings authoritative.
    return data, raw.get('gui_first_run') is True and raw == vars(AppConfig())


@contextmanager
def locked(home, *, timeout=5):
    try:
        home.mkdir(parents=True, exist_ok=True)
        handle = (home / 'profiles.lock').open('a+b')
    except OSError:
        raise AppError('OUTPUT_ERROR') from None
    with handle:
        deadline = time.monotonic() + timeout
        while True:
            try:
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise AppError('TIMEOUT') from None
                time.sleep(.025)
        _recover_deletion(home)
        yield


def _recover_deletion(home):
    """Finish an interrupted two-file deletion under the shared writer lock."""
    marker = home / 'profiles.delete-pending'
    if not os.path.lexists(marker):
        return
    try:
        if marker.is_symlink() or marker.stat().st_size != 36:
            raise ValueError
        instance = str(uuid.UUID(marker.read_text(encoding="ascii")))
        if not (home / "profiles.json").is_file():
            raise ValueError
        data, _ = ProfileStore(home).read()
        # A crash before publishing profiles.json leaves the original profile
        # intact. Never remove its account or its desktop lock in that case.
        if all(row["profile_instance_id"] != instance for row in data["profiles"].values()):
            from .session_vault import SessionVault
            vault = SessionVault(home)
            records = vault.read()
            if instance in records:
                del records[instance]
                vault.write(records)
        marker.unlink()
    except (OSError, ValueError):
        raise AppError("OUTPUT_ERROR", "Could not finish a pending profile deletion.") from None


def atomic(path, content, *, replace=None):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
            handle.close()
            if temp.read_bytes() != content:
                raise OSError
            # A Windows reader can briefly prevent replacement even when it
            # opened the previous snapshot read-only. Keep the writer lock.
            for delay in (.01, .025, .05, .1, None):
                try:
                    (replace or os.replace)(temp, path)
                    break
                except OSError as exc:
                    if delay is None or getattr(exc, 'winerror', None) not in (5, 32, 33):
                        raise
                    time.sleep(delay)
        finally:
            handle.close()
            temp.unlink(missing_ok=True)


def _validate(data):
    validate_schema(resource('profiles.schema.json'), data)
    data['profiles']['default']['display_name'] = 'default'
    ids = set()
    for profile in data['profiles'].values():
        ident = profile['profile_instance_id']
        if ident in ids:
            raise AppError('INVALID_REQUEST')
        ids.add(ident)
        profile['extra_languages'] = _codes(profile['extra_languages'])
        if set(profile['extra_languages']).intersection(BUILT_IN):
            raise AppError('INVALID_REQUEST')
        profile['remembered_subtitles'] = _codes(profile['remembered_subtitles'])
        _normalize(profile['settings'])
    _normalize(data['settings'])


def _find(data, name):
    if name not in data['profiles']:
        raise AppError('CONFIG_ERROR', 'Unknown local profile.')
    return data['profiles'][name]


def _summary(name, record):
    return dict(name=name, display_name=record['display_name'], extra_count=len(record['extra_languages']))


class DraftId(str):
    """Same read-only draft, same guest job scope. Never an account binding."""


class ProfileStore:
    def __init__(self, home, context=None):
        self.home = Path(home)
        self.path = self.home / 'profiles.json'
        self.context = context or {}

    def read(self, *, gui_defaults=False):
        try:
            fresh = False
            if self.path.exists():
                content = self.path.read_bytes()
                data = loads(content.decode('utf-8-sig'))
            else:
                content = None
                data, fresh = _initial()
            rev = hashlib.sha256(content).hexdigest() if content is not None else _digest(data)
            for name, profile in data['profiles'].items():
                # Ignore the retired preview flag. Keep the revision and the on-disk
                # file intact until the next ordinary profile save.
                if isinstance(profile.get('adult_declared'), bool):
                    del profile['adult_declared']
                if 'profile_instance_id' not in profile:
                    bits = _digest([rev, name, 'guest draft'])[:32]
                    profile['profile_instance_id'] = DraftId(str(uuid.UUID(bits, version=4)))
            _validate(data)
            # Keep the revision identical across windows and automation clients.
            if fresh and gui_defaults:
                _gui_defaults(data['profiles']['default'])
            return data, rev
        except (ValueError, KeyError, TypeError, AttributeError, OSError, AppError, RecursionError):
            raise AppError('CONFIG_ERROR', 'Check local profiles or restore a verified backup.') from None

    def resolve_gui(self, name):
        return self.resolve({'profile': name}, gui_defaults=True)

    def resolve(self, args, *, gui_defaults=False):
        data, _ = self.read(gui_defaults=gui_defaults)
        record = _find(data, args.get('profile', 'default'))
        options = merge_options(FACTORY, data['settings'], record['settings'], args)
        if 'quality' in options and options['quality'] != 'best':
            options.setdefault('fallback', 'auto')
        return _normalize(options), record['profile_instance_id']

    def _save(self, data, *, deleting=False):
        for record in data['profiles'].values():
            if isinstance(record.get('profile_instance_id'), DraftId):
                record['profile_instance_id'] = str(uuid.uuid4())
        data['revision'] = uuid.uuid4().hex
        _validate(data)
        try:
            encoded = json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8')
            if self.path.exists():
                # Restoring a backup must not resurrect a deleted profile.
                atomic(self.path.with_suffix('.json.bak'), encoded if deleting else self.path.read_bytes())
            atomic(self.path, encoded)
        except OSError:
            raise AppError('OUTPUT_ERROR') from None
        return hashlib.sha256(encoded).hexdigest()

    def _page(self, items, op, args, rev):
        binding = _digest([op, args.get('profile'), self.context, rev])
        start = 0
        if 'cursor' in args:
            index, _, signature = args['cursor'].partition('-')
            if not index.isdecimal() or len(index) > 12 or _digest([binding, index]) != signature:
                raise AppError('CONFLICT', 'Restart pagination.')
            start = int(index)
        end = start + args.get('limit', 20)
        cursor = f'{end}-{_digest([binding, str(end)])}' if end < len(items) else None
        return items[start:end], cursor

    def execute(self, operation, args, *, confirmed_gui=None):
        validate_schema(TOOLS[operation]['inputSchema'], args)
        with locked(self.home) if 'revision' in args else nullcontext():
            gui = self.context.get('channel') == 'gui'
            data, revision = self.read(gui_defaults=gui)
            if args.get('revision', revision) != revision:
                raise AppError('CONFLICT', 'Reload settings before saving.')
            profiles = data['profiles']
            if operation in ('settings', 'save_settings'):
                if operation == 'save_settings':
                    changes = dict(args['changes'])
                    for field in changes.pop('reset', []):
                        data['settings'].pop(field, None)
                    data['settings'] = merge_options(data['settings'], changes)
                    revision = self._save(data)
                return dict(revision=revision, values=data['settings'])
            if operation == 'profiles':
                names = sorted(profiles, key=lambda n: (n != 'default', n))
                page, cursor = self._page(names, operation, args, revision)
                return dict(revision=revision, profiles=[_summary(n, profiles[n]) for n in page],
                            next_cursor=cursor)
            name = args.get('name', args.get('profile'))
            if operation == 'create_profile':
                if name in profiles:
                    raise AppError('CONFLICT')
                record = _profile(args.get('display_name', name))
                if 'copy_from' in args:
                    source = _find(data, args['copy_from'])
                    for key in ('settings', 'extra_languages', 'remembered_subtitles'):
                        record[key] = deepcopy(source[key])
                elif gui and not (data['settings'].keys() - {'output', 'open_folder_after'}):
                    # Preserve inherited media choices if the user set global defaults.
                    _gui_defaults(record)
                profiles[name] = record
                revision = self._save(data)
            record = _find(data, name)
            extra = record['extra_languages']
            if operation == 'delete_profile':
                from .account_service import AccountService
                if name == 'default' or (confirmed_gui is not None and not gui):
                    raise AppError('INVALID_REQUEST')
                service = AccountService(self.home)
                pending = service.prepare_delete(name, record['profile_instance_id'], confirmed_gui)
                previous = self.path.read_bytes()
                marker = self.home / "profiles.delete-pending"
                if pending is not None:
                    try:
                        atomic(marker, record["profile_instance_id"].encode("ascii"))
                    except OSError:
                        raise AppError("OUTPUT_ERROR") from None
                del profiles[name]
                revision = self._save(data, deleting=True)
                if pending is not None:
                    try:
                        service.vault.write(pending)
                    except (AppError, OSError):
                        # The vault still holds the old record. Restore its
                        # original profile and lock identity before releasing the lock.
                        atomic(self.path, previous)
                        atomic(self.path.with_suffix('.json.bak'), previous)
                        raise
                    try:
                        marker.unlink()
                    except OSError:
                        # Idempotent cleanup runs on the next lock acquisition.
                        pass
                return dict(name=name, revision=revision, deleted=True)
            if operation == 'languages':
                page, cursor = self._page(extra, operation, args, revision)
                return dict(profile=name, revision=revision, built_in=BUILT_IN.copy(),
                            extra_languages=page, next_cursor=cursor)
            if operation in ('add_language', 'remove_language'):
                code = language(args['language'])
                if code in BUILT_IN:
                    raise AppError('INVALID_REQUEST')
                changed = (code in extra) != (operation == 'add_language')
                if changed:
                    if operation == 'add_language':
                        extra.append(code)
                    else:
                        active = merge_options(data['settings'], record['settings'])
                        for field in ('audio_lang', 'audio_languages', 'subtitles'):
                            value = active.get(field, [])
                            if code in ([value] if isinstance(value, str) else value):
                                raise AppError('CONFLICT', f'Language used by {field}.')
                        if code in record['remembered_subtitles']:
                            if not args.get('forget_remembered'):
                                raise AppError('CONFLICT', 'Language used by remembered_subtitles.')
                            record['remembered_subtitles'].remove(code)
                        extra.remove(code)
                    revision = self._save(data)
                return dict(profile=name, language=code, changed=changed, revision=revision)
            if operation == 'save_profile':
                record['settings'] = deepcopy(args['settings'])
                if 'display_name' in args:
                    if name == 'default':
                        raise AppError('INVALID_REQUEST')
                    record['display_name'] = args['display_name']
                if record['settings'].get('subtitles'):
                    record['remembered_subtitles'] = record['settings']['subtitles']
                revision = self._save(data)
            return dict(**_summary(name, record), revision=revision, settings=record['settings'],
                        remembered_subtitles=record['remembered_subtitles'])

    def save_gui(self, name, revision, settings, extra_languages, remembered_subtitles, display_name=None):
        with locked(self.home):
            data, current = self.read()
            if revision != current:
                raise AppError('CONFLICT')
            record = _find(data, name)
            if display_name is not None and display_name != record['display_name']:
                if name == 'default':
                    raise AppError('INVALID_REQUEST')
                record['display_name'] = display_name
            removed = set(record['extra_languages']) - set(extra_languages)
            settings = deepcopy(settings)
            for key in ('output', 'open_folder_after'):
                if key in settings:
                    data['settings'][key] = settings.pop(key)
            record.update(settings=settings, extra_languages=extra_languages,
                          remembered_subtitles=settings.get('subtitles') or remembered_subtitles)
            active = merge_options(data['settings'], settings)
            for field in ('audio_lang', 'audio_languages', 'subtitles', 'remembered_subtitles'):
                value = record.get(field, active.get(field, []))
                if removed.intersection([value] if isinstance(value, str) else value):
                    raise AppError('CONFLICT', f'Language used by {field}.')
            new = self._save(data)
            return dict(name=name, display_name=record['display_name'], revision=new,
                        extra_count=len(extra_languages), settings=record['settings'],
                        remembered_subtitles=record['remembered_subtitles'])
