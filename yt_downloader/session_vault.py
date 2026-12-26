"""A user-only Windows DPAPI vault. No unprotected fallback."""
from __future__ import annotations

import ctypes as ct
import json
import uuid
from . import app_paths
import os
import re
import stat
import time
from pathlib import Path

from .contracts import AppError
from .profile_store import atomic

LIMIT = 1024 * 1024
YOUTUBE_SCOPE_V1 = {'.youtube.com': 'TRUE', 'www.youtube.com': 'FALSE', 'youtube.com': 'FALSE'}


def _local(path):
    if (os.name != 'nt' or not path.is_absolute() or len(path.drive) != 2 or
            ':' in str(path)[2:] or '..' in path.parts or
            ct.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3)):
        raise ValueError
    for part in (*reversed(path.parents), path):
        if part.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError
    return path.stat()


def read_source(path):
    """Only invoked after local interactive consent. Never persist the input path."""
    try:
        path = Path(path)
        info = _local(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size > LIMIT or info.st_nlink != 1:
            raise ValueError
        with path.open('rb') as handle:
            if not os.path.samestat(info, os.fstat(handle.fileno())):
                raise ValueError
            raw = handle.read(LIMIT + 1)
        return validate_session(raw)
    except (ValueError, OSError, TypeError):
        raise AppError('INVALID_REQUEST', 'Select a compatible, local YouTube session.') from None


def validate_session(raw):
    """Same YouTube scope, size and expiry checks for both local sign-in methods."""
    try:
        if len(raw) > LIMIT:
            raise ValueError
        raw = raw.removeprefix(b'\xef\xbb\xbf')
        if any(c not in range(32, 127) and c not in (9, 10, 13) for c in raw):
            raise ValueError
        lines = raw.decode('ascii').splitlines()
        if not lines or lines[0] not in ('# Netscape HTTP Cookie File', '# HTTP Cookie File'):
            raise ValueError
        seen = set()
        retained = [lines[0]]
        identity = []
        companions = []
        for line in lines[1:]:
            if not line or line.startswith('#') and not line.startswith('#HttpOnly_'):
                continue
            domain, include, scope, secure, expiry, key, value = line.removeprefix('#HttpOnly_').split('\t')
            if (YOUTUBE_SCOPE_V1.get(domain) != include or scope != '/' or secure not in ('TRUE', 'FALSE')
                    or not re.fullmatch('[0-9]{0,11}', expiry)
                    or not re.fullmatch('[A-Za-z0-9_.-]+', key)
                    or not re.fullmatch('[!-~]+', value) or ';' in value
                    or (domain, key) in seen):
                raise ValueError
            seen.add((domain, key))
            expires = int(expiry or 0)
            # Some exports also contain non-secure preferences. Never import these.
            if secure != 'TRUE' or expires and expires <= time.time():
                continue
            if key == 'LOGIN_INFO':
                identity.append(expires)
            elif key in ('SAPISID', '__Secure-1PAPISID', '__Secure-3PAPISID'):
                companions.append(expires)
            retained.append(line)
        if len(retained) == 1:
            raise ValueError
        # Both groups are required by the YouTube extractor. Alternatives within
        # a group may outlive one another. Zero means no known expiry.
        deadline = min((max(group) for group in (identity, companions) if group and all(group)), default=0)
        return '\n'.join(retained) + '\n', deadline
    except (ValueError, OSError, TypeError):
        raise AppError('INVALID_REQUEST', 'Select a compatible, local YouTube session.') from None


class _Blob(ct.Structure):
    _fields_ = [('size', ct.c_uint32), ('data', ct.c_void_p)]


def _protect(content, binding, decrypt=False):
    data = _Blob(len(content), ct.cast(ct.c_char_p(content), ct.c_void_p))
    salt = _Blob(len(binding), ct.cast(ct.c_char_p(binding), ct.c_void_p))
    output = _Blob()
    crypt = ct.windll.crypt32
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not function(ct.byref(data), None, ct.byref(salt), None, None, 1, ct.byref(output)):
        raise OSError
    try:
        return ct.string_at(output.data, output.size)
    finally:
        ct.memset(output.data, 0, output.size)
        ct.windll.kernel32.LocalFree(ct.c_void_p(output.data))


def _restrict(directory):
    # Protected DACL. OWNER RIGHTS applies to the creator of the directory and files.
    adv = ct.windll.advapi32
    ptr = ct.c_void_p()
    if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            'D:P(A;OICI;FA;;;OW)', 1, ct.byref(ptr), None):
        raise OSError
    try:
        if not adv.SetFileSecurityW(str(directory), 0x80000004, ptr):
            raise OSError
    finally:
        ct.windll.kernel32.LocalFree(ptr)


class SessionVault:
    def __init__(self, home):
        self.home = Path(home).absolute()
        self.directory = self.home / 'vault'
        self.path = self.directory / 'bindings.dat'

    @property
    def binding(self):
        # The one-file extraction directory changes at each launch.
        install = Path(app_paths.APP_DIR).resolve()
        marker = install / '.installation-id'
        identity = 'portable'
        if os.path.lexists(marker):
            info = _local(marker)
            if info.st_nlink != 1 or not stat.S_ISREG(info.st_mode) or info.st_size > 64:
                raise ValueError
            guid = uuid.UUID(marker.read_text('utf-8-sig').strip())
            if guid.version != 4:
                raise ValueError
            identity = str(guid)
        return '|'.join((str(self.home).casefold(), str(install).casefold(), identity)).encode()

    def read(self):
        try:
            _local(self.home)
            if not os.path.lexists(self.directory):
                return {}
            _local(self.directory)
            _restrict(self.directory)
            if not os.path.lexists(self.path):
                return {}
            info = _local(self.path)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError
            data = json.loads(_protect(self.path.read_bytes(), self.binding, True))
            if not isinstance(data, dict):
                raise ValueError
            return data
        except (OSError, ValueError, AttributeError, RecursionError):
            raise AppError('CONFIG_ERROR', 'Check the protected local store.') from None

    def write(self, records, *, cancellation=None):
        try:
            _local(self.home)
            self.directory.mkdir(exist_ok=True)
            directory = _local(self.directory)
            _restrict(self.directory)
            if os.path.lexists(self.path) and _local(self.path).st_nlink != 1:
                raise ValueError
            encrypted = _protect(json.dumps(records).encode(), self.binding)
            if not os.path.samestat(directory, _local(self.directory)):
                raise ValueError
            if cancellation is None:
                atomic(self.path, encrypted)
            else:
                atomic(self.path, encrypted, replace=cancellation.replace)
        except (OSError, ValueError, AttributeError):
            raise AppError('OUTPUT_ERROR', 'Cannot save protected account state.') from None
