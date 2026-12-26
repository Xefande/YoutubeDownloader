"""A disposable, app-owned sign-in window. Never select an existing browser profile."""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import app_paths
from .contracts import AppError
from .login_runtime import find_firefox
from .media_probe import Quiet
from .session_vault import _local, _protect, _restrict, validate_session, YOUTUBE_SCOPE_V1
from .tool_access import tool_access


def _marker(folder, identity):
    return f"{folder.name}|{identity.st_dev}|{identity.st_ino}".encode("ascii")


def _retire_abandoned(vault):
    """Reclaim only expired, identifiable sign-in directories after an interrupted run."""
    for folder in vault.directory.glob("signin-*"):
        if not re.fullmatch("signin-[a-z0-9_]{8}", folder.name):
            continue
        try:
            identity = _local(folder)
            marker = folder / ".ytd-login"
            proof = _local(marker)
            if (not stat.S_ISREG(proof.st_mode) or proof.st_nlink != 1 or proof.st_size > 4096
                    or time.time() - proof.st_mtime < 900):
                continue
            if _protect(marker.read_bytes(), vault.binding, True) != _marker(folder, identity):
                continue
            # Firefox holds an exclusive parent.lock while the window is open.
            parent_lock = folder / "parent.lock"
            if os.path.lexists(parent_lock):
                _local(parent_lock)
                with parent_lock.open("rb"):
                    pass
            if os.path.samestat(identity, _local(folder)) and folder.parent == vault.directory:
                shutil.rmtree(folder)
        except (ValueError, OSError):
            continue


class SignInWindow:
    """One local user gesture, one new directory, one review, one pending request."""

    def __init__(self, accounts, profile, request_id, *, cancellation=None):
        if profile == "default" or accounts.details(profile, request_id)["request_state"] != "pending":
            raise AppError("CONFLICT")
        browser = find_firefox()
        if cancellation is not None:
            cancellation.check()
        if not browser:
            raise AppError("TOOL_MISSING", "Install Firefox from Mozilla or use an existing session file.")
        self._request = (profile, request_id)
        self._parent = accounts.vault.directory
        _local(self._parent)
        _restrict(self._parent)
        _retire_abandoned(accounts.vault)
        self._folder = Path(tempfile.mkdtemp(prefix="signin-", dir=self._parent))
        self._identity = _local(self._folder)
        self._process = None
        self._closed = False
        try:
            proof = _protect(_marker(self._folder, self._identity), accounts.vault.binding)
            (self._folder / ".ytd-login").write_bytes(proof)
            # Keep password saving, onboarding and account sync out of this window.
            (self._folder / "user.js").write_text(
                'user_pref("signon.rememberSignons", false);\n'
                'user_pref("identity.fxaccounts.enabled", false);\n'
                'user_pref("browser.aboutwelcome.enabled", false);\n'
                'user_pref("browser.shell.checkDefaultBrowser", false);\n'
                'user_pref("browser.startup.homepage_override.mstone", "ignore");\n',
                encoding="ascii")
            if cancellation is not None:
                cancellation.check()
            self._process = subprocess.Popen(
                [str(browser), "--no-remote", "--wait-for-browser", "--profile", str(self._folder),
                 "--new-window", "https://www.youtube.com/signin"],
                cwd=browser.parent, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, close_fds=True)
        except Exception:
            self.close()
            raise AppError("UNAVAILABLE") from None

    def _owned(self):
        return (self._folder.parent == self._parent and self._folder.name.startswith("signin-")
                and os.path.samestat(self._identity, _local(self._folder)))

    def running(self):
        return self._process is not None and self._process.poll() is None

    def finish(self, profile, request_id):
        """Only after account-owner confirmation and closure of this exact window."""
        if (self._closed or self._request != (profile, request_id) or self.running()
                or self._process.returncode != 0 or not self._owned()):
            raise AppError("CONFLICT")
        try:
            # The engine accepts pattern characters in profile paths. No expansion,
            # links, fallback to browser defaults or paths supplied by a caller.
            if any(c in str(self._folder) for c in "*?[]%$"):
                raise AppError("POLICY_DENIED")
            for entry in self._folder.rglob("*"):
                info = entry.lstat()
                if (info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                        or stat.S_ISREG(info.st_mode) and info.st_nlink != 1):
                    raise AppError("POLICY_DENIED")
            with tool_access(app_paths.APP_DIR, exclusive=False):
                module = app_paths.get_yt_dlp()
                options = dict(cookiesfrombrowser=("firefox", str(self._folder), None, "none"),
                               cachedir=False, logger=Quiet(), quiet=True, no_warnings=True)
                with module.YoutubeDL(options) as client:
                    # Restrict the dedicated app session before it can enter the vault.
                    rows = ["# Netscape HTTP Cookie File"]
                    for item in client.cookiejar:
                        if (item.domain in YOUTUBE_SCOPE_V1 and item.path == "/" and item.secure
                                and item.value and not item.is_expired()):
                            fields = (item.domain, YOUTUBE_SCOPE_V1[item.domain], "/", "TRUE",
                                      str(int(item.expires or 0)), item.name, item.value)
                            if any(not field.isprintable() for field in fields):
                                raise AppError("INVALID_REQUEST")
                            rows.append("\t".join(fields))
            if len(rows) == 1:
                raise AppError("AUTH_REQUIRED")
            return validate_session("\n".join(rows).encode("ascii"))
        except AppError:
            raise
        except Exception:
            raise AppError("AUTH_REQUIRED") from None
        finally:
            self.close()

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self.running():
            # A cancelled sign-in can never be approved. Leave window closure to its owner.
            threading.Thread(target=self._after_exit, daemon=True).start()
        else:
            self._remove()

    def _after_exit(self):
        try:
            self._process.wait(timeout=900)
            self._remove()
        except (subprocess.TimeoutExpired, OSError, AppError):
            # A later sign-in reclaims abandoned, identified directories.
            pass

    def _remove(self):
        for delay in (0, 0.1, 0.3, 0.5):
            time.sleep(delay)
            try:
                if self._owned():
                    shutil.rmtree(self._folder)
                return
            except FileNotFoundError:
                return
            except (OSError, ValueError):
                continue
        raise AppError("OUTPUT_ERROR", "Could not remove the temporary sign-in folder.")
