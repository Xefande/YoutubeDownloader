from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yt_downloader import profile_store as ps
from yt_downloader.contracts import AppError


class Profiles151(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.old = self.home / 'legacy.json'
        legacy = patch.object(ps.app_paths, 'DEFAULT_CONFIG_PATH', self.old)
        legacy.start()
        self.addCleanup(legacy.stop)
        self.store = ps.ProfileStore(self.home)

    def write(self, op, **args):
        rev = self.store.execute('profiles', {})['revision']
        return self.store.execute(op, dict(revision=rev, **args))

    def test_retired_age_flag_is_ignored_and_removed_only_on_save(self):
        self.write('create_profile', name='personal')
        self.write('save_profile', name='personal', settings={'quality': '720p'})
        original, _ = self.store.read()
        for value in (True, False):
            with self.subTest(value=value):
                data = json.loads(json.dumps(original))
                data['profiles']['personal']['adult_declared'] = value
                content = json.dumps(data).encode('utf-8')
                self.store.path.write_bytes(content)
                loaded, revision = self.store.read()
                self.assertEqual(loaded, original)
                opts, instance = self.store.resolve({'profile': 'personal'})
                self.assertNotIn('adult_declared', opts)
                self.assertEqual(opts['quality'], '720p')
                self.assertEqual(instance, original['profiles']['personal']['profile_instance_id'])
                self.assertEqual(self.store.path.read_bytes(), content)
                self.store.execute('create_profile', dict(name='copy', copy_from='personal', revision=revision))
                saved = json.loads(self.store.path.read_bytes())
                self.assertEqual(saved['profiles']['personal'], original['profiles']['personal'])
                self.assertNotIn('adult_declared', saved['profiles']['copy'])
                with self.assertRaises(AppError):
                    self.write('save_profile', name='personal', settings={'adult_declared': value})

    def test_virtual_migration_and_memory(self):
        self.old.write_text(json.dumps(dict(subs=False, subs_langs=['CZ', 'pt-br', 'hu'],
                                            out_dir='dl', retries=0, max_video_bitrate_kbps=5000)))
        self.assertEqual(self.store.execute('settings', {}), self.store.execute('settings', {}))
        self.assertFalse(self.store.path.exists())
        options, _ = self.store.resolve({})
        self.assertEqual(options['retries'], 0)
        self.assertEqual(options['bitrate_kbps'], 5000)
        self.assertEqual(options['subtitles'], [])
        self.assertEqual(options['output'], str(self.home / 'dl'))
        copied = self.write('create_profile', name='copy', copy_from='default')
        self.assertEqual(copied['remembered_subtitles'], ['cs', 'pt-BR', 'hu'])
        self.assertEqual(self.store.execute('languages', {'profile': 'copy'})['extra_languages'], ['pt-BR'])
        with self.assertRaises(AppError):
            self.write('remove_language', profile='copy', language='pt-BR')
        self.write('remove_language', profile='copy', language='pt-BR', forget_remembered=True)
        self.assertEqual(self.store.execute('profile', {'name': 'copy'})['remembered_subtitles'], ['cs', 'hu'])

    def test_duplicate_invalid_and_manual_change(self):
        self.write('create_profile', name='work')
        rev = self.store.execute('profiles', {})['revision']
        self.store.path.write_text(self.store.path.read_text('utf8').replace('work', 'edit'), 'utf8')
        with self.assertRaises(AppError) as err:
            self.store.execute('create_profile', dict(name='new', revision=rev))
        self.assertEqual(err.exception.code, 'CONFLICT')
        for raw in (b'{"x":0,"x":1}', b'{"revision":NaN}', b'\xff', b'{}'):
            self.store.path.write_bytes(raw)
            with self.assertRaises(AppError) as err:
                self.store.execute('settings', {})
            self.assertEqual(err.exception.code, 'CONFIG_ERROR')
            self.assertEqual(self.store.path.read_bytes(), raw)

    def test_pages_copy_and_selectors(self):
        self.write('create_profile', name='edit')
        self.write('save_profile', name='edit', settings={'audio_languages': ['hu', 'ja']})
        self.assertNotIn('audio_languages', self.store.resolve(dict(profile='edit', audio_lang='de'))[0])
        self.assertNotIn('audio_languages', self.store.resolve({})[0])
        self.write('create_profile', name='clone', copy_from='edit')
        self.assertNotEqual(self.store.resolve({'profile':'edit'})[1], self.store.resolve({'profile':'clone'})[1])
        page = self.store.execute('profiles', {'limit': 1})
        self.assertEqual(page['profiles'][0]['name'], 'default')
        self.write('add_language', profile='edit', language='ja')
        old = self.store.path.read_bytes()
        same = self.write('add_language', profile='edit', language='JA')
        self.assertFalse(same['changed'])
        self.assertEqual(self.store.path.read_bytes(), old)
        with self.assertRaises(AppError):
            self.write('remove_language', profile='edit', language='ja')
        with self.assertRaises(AppError):
            self.store.execute('profiles', dict(cursor=page['next_cursor']))

    def test_backup_and_disk_failure(self):
        self.write('create_profile', name='one')
        old = self.store.path.read_bytes()
        self.write('create_profile', name='two')
        self.assertEqual(self.store.path.with_suffix('.json.bak').read_bytes(), old)
        current = self.store.path.read_bytes()
        with patch.object(ps.os, 'replace', side_effect=OSError), self.assertRaises(AppError):
            self.write('create_profile', name='three')
        self.assertEqual(self.store.path.read_bytes(), current)

    def test_legacy_and_factory_quality_and_retry_budget(self):
        import hashlib
        self.assertEqual(self.store.resolve({})[0]['quality'], '1080p')
        self.assertIsNone(ps.migration_report()['source_sha256'])
        raw = dict(quality_label='2160p max (4K)', retries=0, fragment_retries=0,
                   subs_langs=['ja', 'pt-br', 'CZ'], subs=False, unknown='discard-this-value',
                   file_template='unmapped', max_video_bitrate_kbps=5000)
        self.old.write_text(json.dumps(raw), 'utf-8-sig')
        digest = hashlib.sha256(self.old.read_bytes()).hexdigest()
        report = ps.migration_report()
        self.assertEqual(report,dict(source_sha256=digest, unknown_count=1, manual_fields=['file_template']))
        options, _ = self.store.resolve({})
        self.assertEqual(options['quality'], '2160p')
        self.assertEqual(options['fallback'], 'lower')
        self.assertEqual(options['retries'], 0)
        self.assertEqual(options['fragment_retries'], 0)
        self.assertEqual(self.store.resolve(dict(quality='2160p'))[0]['fallback'], 'auto')
        self.assertEqual(self.store.resolve(dict(quality='2160p', fallback='exact'))[0]['fallback'], 'exact')
        self.write('create_profile', name='studio')
        self.assertEqual(hashlib.sha256(self.old.read_bytes()).hexdigest(), digest)
        self.assertNotIn(b'discard-this-value', self.store.path.read_bytes())

    def test_bad_legacy_never_writes(self):
        for raw in (b'{"retries":0,"retries":1}', b'{"concurrent_fragments":1000}', b'\\xff', b'[]'):
            self.old.write_bytes(raw)
            with self.assertRaises(AppError) as err:
                self.store.resolve({})
            self.assertEqual(err.exception.code, 'CONFIG_ERROR')
            self.assertEqual(self.old.read_bytes(), raw)
            self.assertFalse(self.store.path.exists())

    def test_gui_combines_global_and_profile_settings_atomically(self):
        rev = self.write('create_profile', name='suite')['revision']
        opts = dict(quality='2160p', output=r'D:\\DL', open_folder_after=False)
        updated = self.store.save_gui('suite', rev, opts, ['ja'], ['ja'])
        self.assertEqual(updated['settings'], {'quality':'2160p'})
        self.assertEqual(self.store.execute('settings', {})['values']['output'], opts['output'])
        self.assertFalse(self.store.execute('settings', {})['values']['open_folder_after'])
        self.assertIn('output', opts)
        with self.assertRaises(AppError):
            self.store.save_gui('suite', rev, dict(output=r'D:\\wrong'), [], [])
        self.assertEqual(self.store.execute('settings', {})['values']['output'], opts['output'])

    def test_protected_display_name(self):
        default = self.store.execute('profiles', {})['profiles'][0]
        self.assertEqual((default['name'], default['display_name']), ('default', 'default'))
        self.write('create_profile', name='studio')
        data = json.loads(self.store.path.read_bytes())
        data['profiles']['default']['display_name'] = 'Previous label'
        self.store.path.write_text(json.dumps(data), 'utf8')
        self.assertEqual(self.store.execute('profile', dict(name='default'))['display_name'], 'default')
