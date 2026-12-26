"""Offline release harness tests. Never run the installer in a developer test."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts import windows_smoke as smoke
from yt_downloader import app_paths
from yt_downloader.package_smoke import check_exports


class Smoke151(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_isolation(self):
        with patch.dict(os.environ, {'YTDOWNLOADER_HOME': 'other', 'PROXY_SECRET': 'dummy',
                                     'SystemRoot': os.environ.get('SystemRoot', r'C:\Windows')}):
            env = smoke._environment(self.root, self.root / 'profile')
        for key in ('APPDATA', 'LOCALAPPDATA', 'USERPROFILE', 'HOME', 'TEMP', 'TMP'):
            self.assertTrue(Path(env[key]).is_relative_to(self.root))
        self.assertNotIn('YTDOWNLOADER_HOME', env)
        self.assertNotIn('PROXY_SECRET', env)

    def test_pinned_previous_and_cross_version_guards(self):
        path = self.root / smoke.PREVIOUS_NAME
        path.write_bytes(b'wrong')
        with self.assertRaisesRegex(ValueError, 'predecessor'):
            smoke._unpack(path, self.root, '1.5.11', smoke.PREVIOUS_SHA256)
        with self.assertRaisesRegex(ValueError, 'archive'):
            smoke._unpack(path, self.root, '1.5.12')
        for member in ('../escape', 'app/Vault/profile', 'app/profiles.json', 'app/../install.ps1'):
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr(path.stem + '/release.json', json.dumps(dict(
                    version='1.5.11', source_dirty=False, source_commit='a' * 40)))
                archive.writestr(path.stem + '/' + member, 'junk')
            with self.assertRaises(ValueError):
                smoke._unpack(path, self.root, '1.5.11')
            self.assertFalse((self.root / path.stem).exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows subprocess check')
    def test_source_clients_and_eof(self):
        local = self.root / 'local'
        local.mkdir()
        env = smoke._environment(self.root, local)
        exe = Path(sys.executable)
        script = Path(__file__).resolve().parents[1] / 'vod_downloader.py'
        original = subprocess.Popen

        def launch(argv, *args, **kwargs):
            return original([str(exe), '-B', str(script), *argv[1:]], *args, **kwargs)

        with patch.object(smoke.subprocess, 'Popen', side_effect=launch):
            self.assertTrue(smoke._cli(exe, env, self.root, '--version')['version'])
            rev = smoke._cli(exe, env, self.root, 'profiles', 'list')['data']['revision']
            smoke._cli(exe, env, self.root, 'profiles', 'create', 'editor',
                       '--display-name', 'Vágás', '--revision', rev)
            smoke._cli(exe, env, self.root, 'profiles', 'show', 'missing', expected=15)
            smoke._client(exe, env, self.root, False)
            smoke._client(exe, env, self.root, True)

    @unittest.skipUnless(app_paths.FFMPEG_EXE.is_file() and app_paths.FFPROBE_EXE.is_file(),
                         'Packaged FFmpeg fixtures require local verified tools')
    def test_stream_layouts(self):
        source = self.root / 'fixture.mp4'
        subprocess.run([str(app_paths.FFMPEG_EXE), '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'color=c=black:s=64x64:r=5', '-f', 'lavfi', '-i',
                        'anullsrc=r=8000:cl=mono', '-t', '0.4', '-c:v', 'mpeg4',
                        '-c:a', 'aac', str(source)], check=True, capture_output=True, timeout=45)
        check_exports(source, self.root)
