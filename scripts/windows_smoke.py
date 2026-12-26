"""Offline release checks. Every installer and application runs under a disposable profile."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import queue
import stat
import subprocess
import tempfile
import threading
import zipfile

PREVIOUS_SHA256 = '288ba172d22a306fbdccff62c33af33d8c087019b6c1eae24af1c88989761df2'
PREVIOUS_NAME = 'YouTube-Downloader-v1.5.11-win64.zip'
PREVIOUS = Path(__file__).resolve().parents[1] / '_release' / 'v1.5.11' / PREVIOUS_NAME


def _digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def _unpack(archive, root, version, expected=None):
    if archive.name != PREVIOUS_NAME.replace('1.5.11',version) or archive.is_symlink():
        raise ValueError('Wrong release archive.')
    with archive.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if expected and digest != expected:
            raise ValueError('Unknown predecessor binary.')
        stream.seek(0)
        with zipfile.ZipFile(stream) as z:
            seen = set()
            for item in z.infolist():
                parts = item.filename.rstrip('/').split('/')
                if (parts[0] != archive.stem or any(not part or part.endswith((' ', '.')) for part in parts)
                        or '\\' in item.filename or ':' in item.filename or item.filename.casefold() in seen
                        or stat.S_ISLNK(item.external_attr >> 16)
                        or any(name in {'profiles.json', 'vault', 'sessions', 'profiles.json.bak'}
                               for name in item.filename.casefold().split('/'))):
                    raise ValueError('Unexpected archive member.')
                seen.add(item.filename.casefold())
            manifest = json.loads(z.read(archive.stem + '/release.json'))
            if manifest['version'] != version or manifest['source_dirty'] is not False:
                raise ValueError('Invalid release identity.')
            z.extractall(root)
    return root / archive.stem, digest, manifest['source_commit']


def _cli(exe, env, root, *args, expected=0):
    p = subprocess.run([str(exe), *args, '--json'], cwd=root, env=env, input=b'',
                       timeout=60, capture_output=True)
    if p.returncode != expected or len(p.stdout.splitlines()) != 1 or p.stderr:
        raise ValueError('Unexpected CLI exit code or diagnostics.')
    result = json.loads(p.stdout.decode('utf-8'))
    if args != ('--version',) and result['exit_code'] != expected:
        raise ValueError('Inconsistent CLI JSON and process exit code.')
    return result


def _client(exe, env, root, modern):
    from yt_downloader.contracts import PROTOCOLS, COMMANDS

    version, previous = PROTOCOLS
    meta = {'_meta': {'io.modelcontextprotocol/protocolVersion': version,
                      'io.modelcontextprotocol/clientCapabilities': {}}} if modern else {}
    output = queue.Queue()
    with subprocess.Popen([str(exe), 'mcp', '--stdio'], cwd=root, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        def collect():
            for line in proc.stdout:
                output.put(line)

        reader = threading.Thread(target=collect, daemon=True)
        reader.start()
        try:
            def send(method, params=None, rid=None):
                obj = dict(jsonrpc='2.0', method=method, params=dict(meta, **(params or {})))
                if rid is not None:
                    obj['id'] = rid
                proc.stdin.write(json.dumps(obj).encode() + b'\n')
                proc.stdin.flush()
                if rid is None:
                    return None
                response = json.loads(output.get(timeout=45).decode('utf-8'))
                if response.get('id') != rid or response.get('jsonrpc') != '2.0' or 'error' in response:
                    raise ValueError('Malformed MCP reply.')
                return response['result']

            if modern:
                discovery = send('server/discover', rid=1)
                if version not in discovery['supportedVersions']:
                    raise ValueError('Missing stateless protocol.')
            else:
                hello = send('initialize', dict(protocolVersion=previous, capabilities={},
                                                   clientInfo=dict(name='offline-release', version='1')), 1)
                if hello.get('protocolVersion') != previous:
                    raise ValueError('Protocol mismatch.')
                send('notifications/initialized')
            names = [entry['name'] for entry in send('tools/list', rid=2)['tools']]
            expected = {'ytd_' + key for key, command in COMMANDS.items() if command['access'] == 'basic'}
            if len(names) != 5 or set(names) != expected:
                raise ValueError('Unexpected default MCP permissions.')
            # A syntactically valid, non-existent local job exercises the real application
            # while staying offline. A transport-level error is a test failure.
            command = COMMANDS['job_status']
            call = send('tools/call', dict(name=command['tool'],
                                           arguments=dict(job_id=command['arguments']['job_id'])), 3)
            payload = call['structuredContent']
            if not call['isError'] or payload['exit_code'] != 16 or payload['error']['code'] != 'JOB_NOT_FOUND':
                raise ValueError('Installed MCP operation failed.')
            if json.loads(call['content'][0]['text']) != payload:
                raise ValueError('MCP result differs between content types.')
            proc.stdin.close()
            if proc.wait(timeout=30):
                raise ValueError('Non-zero MCP exit on EOF.')
            reader.join(10)
            if reader.is_alive() or not output.empty() or proc.stderr.read():
                raise ValueError('MCP emitted additional traffic.')
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=15)


def _environment(root, local):
    # Avoid carrying through account state, proxy secrets or an existing app-home override.
    system = Path(os.environ['SystemRoot'])
    system32 = system / 'System32'
    temp = root / 'temp'
    temp.mkdir(exist_ok=True)
    return dict(SystemRoot=str(system), WINDIR=str(system), PATH=str(system32),
                ComSpec=str(system32 / 'cmd.exe'), USERPROFILE=str(root), HOME=str(root),
                LOCALAPPDATA=str(local), APPDATA=str(root / 'roaming'), TMP=str(temp), TEMP=str(temp),
                DENO_NO_UPDATE_CHECK='1', DENO_DIR=str(root / 'deno'), PYTHONUTF8='1',
                NO_PROXY='127.0.0.1,localhost', HTTP_PROXY='http://127.0.0.1:1',
                HTTPS_PROXY='http://127.0.0.1:1')


def smoke_archived_install(archive: Path, version: str) -> dict:
    if version != '1.5.12':
        raise ValueError('Use the 1.5.12 candidate.')
    with tempfile.TemporaryDirectory(prefix='yt-release-smoke-') as tmp:
        root = Path(tmp)
        previous, old_hash, old_commit = _unpack(PREVIOUS, root, '1.5.11', PREVIOUS_SHA256)
        package, digest, commit = _unpack(archive, root, version)
        if old_hash == digest or commit == old_commit:
            raise ValueError('The upgrade must use two distinct releases.')
        system32 = Path(os.environ['SystemRoot']) / 'System32'
        shell = system32 / 'WindowsPowerShell/v1.0/powershell.exe'
        local = root / 'profile'
        local.mkdir()
        env = _environment(root, local)
        target = local / 'YTDownloader'
        exe = target / 'YTDownloader.exe'
        marker = target / '.installation-id'

        def installer(mode, source=package):
            subprocess.run([str(shell), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                            '-File', str(source / 'install.ps1'), '-Mode', mode, '-SkipShortcuts'],
                           check=True, env=env, cwd=root, timeout=160)
            if mode == 'Install' and _digest(source / 'app' / exe.name) != _digest(exe):
                raise ValueError('The installed executable differs from the payload.')

        def version_check(expected=version):
            if _cli(exe, env, root, '--version')['version'] != expected:
                raise ValueError('Wrong installed version.')

        # Clean install and removal before a separate, real 1.5.11 upgrade.
        installer('Install')
        version_check()
        installer('Uninstall')
        if exe.exists() or marker.exists():
            raise ValueError('Incomplete clean uninstall.')
        local = root / 'upgrade'
        local.mkdir()
        env = _environment(root, local)
        target = local / 'YTDownloader'
        exe = target / exe.name
        settings = target / 'vod_downloader.config.json'
        marker = target / marker.name
        installer('Install', previous)
        version_check('1.5.11')
        old_exe_hash = _digest(exe)
        config = json.loads(settings.read_text(encoding='utf-8-sig'))
        config.update(out_dir='my media', retries=0)
        settings.write_text(json.dumps(config), encoding='utf-8')
        media = target / config['out_dir'] / 'saved.txt'
        media.parent.mkdir()
        media.write_bytes(b'existing media')
        history = media.parent / '.ytdlp_archive.txt'
        history.write_bytes(b'youtube testid12345\n')
        protected = {p:p.read_bytes() for p in (history, settings, media)}

        def preserved():
            if any(path.read_bytes() != content for path, content in protected.items()):
                raise ValueError('Existing application data changed.')

        # Exercise the previous release's DPAPI data, without an actual account.
        initial_id = marker.read_bytes()
        listing = _cli(exe, env, root, 'profiles', 'list')['data']
        if listing['profiles'][0]['name'] != 'default':
            raise ValueError('Missing protected profile.')
        _cli(exe, env, root, 'profiles', 'create', 'editor', '--display-name', 'Vágás',
             '--revision', listing['revision'])
        _cli(exe, env, root, 'profiles', 'show', 'missing', expected=15)
        profiles = target / 'profiles.json'
        protected[profiles] = profiles.read_bytes()
        def account(*extra):
            return _cli(exe, env, root, 'account', 'status', '--profile', 'editor', *extra)['data']

        revision = account()['account_revision']
        pending = _cli(exe, env, root, 'account', 'connect', '--profile', 'editor',
                       '--account-revision', revision, '--idempotency-key', 'smoke-upgrade')['data']
        bindings = target / 'vault' / 'bindings.dat'
        if pending['request_state'] != 'pending' or not bindings.is_file():
            raise ValueError('Previous release did not save its pending request.')

        def account_preserved():
            state = account('--request-id', pending['request_id'])
            if (state['account_revision'] != revision or state['request_state'] != 'pending'
                    or state['can_use'] or marker.read_bytes() != initial_id):
                raise ValueError('Upgrade or repair changed account identity or permissions.')

        installer('Install')
        version_check()
        preserved()
        account_preserved()
        exe_hash = _digest(exe)
        if old_exe_hash == exe_hash:
            raise ValueError('Binary upgrade was skipped.')
        installer('Install')
        preserved()
        account_preserved()
        _client(exe, env, root, False)
        _client(exe, env, root, True)
        report_path = root / 'smoke.json'
        smoke = subprocess.run([str(exe), '--smoke-test', str(report_path)], cwd=root, env=env,
                               timeout=300, capture_output=True)
        report = json.loads(report_path.read_text('utf-8'))
        if smoke.returncode or report.get('ok') is not True or report.get('version') != version:
            raise ValueError('Installed application smoke failed. ' + report.get('error', '')[-1500:])
        del protected[profiles]
        removed = (exe, marker, profiles, profiles.with_suffix('.json.bak'), target / 'profiles.lock', bindings)
        installer('Uninstall')
        preserved()
        if any(path.exists() for path in removed) or list(bindings.parent.glob('bindings.revoked-*.dat')):
            raise ValueError('Executable, activation or personal data survived uninstall.')
        installer('Install')
        if marker.read_bytes() == initial_id:
            raise ValueError('A new installation inherited the previous activation.')
        listing = _cli(exe, env, root, 'profiles', 'list')['data']
        if [item['name'] for item in listing['profiles']] != ['default']:
            raise ValueError('Reinstallation inherited old profiles.')
        _cli(exe, env, root, 'profiles', 'show', 'editor', expected=15)
        _cli(exe, env, root, 'profiles', 'create', 'editor', '--revision', listing['revision'])
        fresh = account()
        if (fresh['state'] != 'unlinked' or fresh['can_use'] or fresh['request_id']
                or fresh['account_revision'] == revision):
            raise ValueError('Reinstallation inherited old account state.')
        installer('Uninstall')
        preserved()
        if any(path.exists() for path in removed):
            raise ValueError('Reinstallation cleanup failed.')
        report['checks'].extend(['install_from_zip', 'upgrade_preserves_settings', 'uninstall_preserves_media',
                                 'upgrade_from_1511', 'repair_preserves_profiles', 'reinstall_resets_profiles',
                                 'upgrade_preserves_account', 'reinstall_revokes_account',
                                 'archive_preserved', 'cli_json', 'mcp_legacy_stdio', 'mcp_stateless_stdio', 'mcp_eof'])
        report.update(previous_version='1.5.11', previous_archive_sha256=old_hash,
                      previous_exe_sha256=old_exe_hash, installed_exe_sha256=exe_hash,
                      source_commit=commit, archive_sha256=digest)
        return report
