from __future__ import annotations

import ctypes
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

from . import contracts


def _program_files(folder_id: int) -> Path | None:
    buffer = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, folder_id, None, 0, buffer) == 0:
        return Path(buffer.value)
    return None


def _local_file(path: Path) -> bool:
    if not path.is_absolute() or len(path.drive) != 2 or ".." in path.parts:
        return False
    if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) != 3:  # DRIVE_FIXED
        return False
    for component in (*reversed(path.parents), path):
        info = component.lstat()
        if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return False
    return stat.S_ISREG(info.st_mode)


_BROWSERS = {
    "Firefox": ("Mozilla Firefox/firefox.exe", "Mozilla Corporation"),
    "Chrome": ("Google/Chrome/Application/chrome.exe", "Google LLC"),
    "Edge": ("Microsoft/Edge/Application/msedge.exe", "Microsoft Corporation"),
}


def _publisher_signed(path: Path, publisher: str) -> bool:
    buffer = ctypes.create_unicode_buffer(32768)
    if not 0 < ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer)) < len(buffer):
        return False
    shell = Path(buffer.value) / "WindowsPowerShell/v1.0/powershell.exe"
    if not _local_file(shell):
        return False
    script = r"""
    $ErrorActionPreference = 'Stop'
    $env:PSModulePath = "$PSHOME\Modules"
    $sig = Get-AuthenticodeSignature -LiteralPath $env:YTD_BROWSER_TO_VERIFY
    if ($sig.Status -ne 'Valid') { exit 1 }
    $cert = $sig.SignerCertificate
    $publisher = $env:YTD_EXPECTED_PUBLISHER
    if ($cert.GetNameInfo('SimpleName', $false) -cne $publisher) { exit 1 }
    $pattern = '(^|, )O=' + [regex]::Escape($publisher) + '(, |$)'
    if ($cert.Subject -cnotmatch $pattern) { exit 1 }
    exit 0
    """
    result = subprocess.run(
        [str(shell), "-NoProfile", "-NonInteractive", "-Command", script],
        creationflags=subprocess.CREATE_NO_WINDOW,
        env=dict(os.environ, YTD_BROWSER_TO_VERIFY=str(path), YTD_EXPECTED_PUBLISHER=publisher),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        timeout=10,
    )
    return result.returncode == 0


def _find(name: str) -> Path | None:
    if sys.platform != "win32":
        return None
    relative, publisher = _BROWSERS[name]
    checked = set()
    # User-writable installs can load untrusted DLLs even with a signed executable.
    for folder_id in (0x26, 0x2A):  # Program Files, Program Files (x86)
        try:
            root = _program_files(folder_id)
            if not root:
                continue
            path = root / relative
            if path in checked:
                continue
            checked.add(path)
            if _local_file(path) and _publisher_signed(path, publisher):
                return path
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def _https_executable() -> Path | None:
    # Query the executable only. Never parse or run the registered command line.
    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.c_ulong(len(buffer))
    try:
        query = ctypes.windll.shlwapi.AssocQueryStringW
        if query(0x1000, 2, "https", "open", buffer, ctypes.byref(length)) == 0:
            return Path(buffer.value)
    except (AttributeError, OSError):
        pass
    return None


def _discover():
    default = _https_executable() if sys.platform == "win32" else None
    found = []
    preferred = None
    for name in _BROWSERS:
        path = _find(name)
        if path is not None:
            if path == default:
                preferred = name
                found.insert(0, (name, path))
            else:
                found.append((name, path))
    return preferred, tuple(found)


def detected_browsers() -> tuple[tuple[str, Path], ...]:
    return _discover()[1]


def default_browser_name() -> str | None:
    return _discover()[0]


def find_firefox() -> Path | None:
    return _find("Firefox")


def open_google(url: str, browser: str = "Default browser", windows=None) -> bool:
    """Use normal browser sign-in. Never open or copy any browser profile files."""
    if not url.startswith("https://accounts.google.com/o/oauth2/v2/auth?"):
        return False
    return _launch_browser(url, browser, windows)


def open_youtube(target: str, browser: str = "Automatic", windows=None) -> bool:
    if browser not in ("Automatic", "Default browser", "Chrome", "Edge") or not isinstance(target, str):
        return False
    if target == "home":
        url = "https://www.youtube.com/"
    elif target == "studio":
        url = "https://studio.youtube.com/"
    elif re.fullmatch(r"studio:[A-Za-z0-9_-]{11}", target):
        url = f"https://studio.youtube.com/video/{target[7:]}/edit"
    elif target == "age":
        url = contracts.AGE_CHECK_URL
    else:
        try:
            _, url = contracts.source(target)
        except contracts.AppError:
            return False
        if target != url:
            return False
    return _launch_browser(url, browser, windows)


def _launch_browser(url: str, browser: str, windows=None) -> bool:
    candidates = []
    if windows is not None and browser in ("Automatic", "Chrome", "Edge"):
        candidates = [(hwnd, name) for hwnd, name in windows.candidates()
                      if browser == "Automatic" or browser == name]
    if browser == "Automatic":
        browser = candidates[0][1] if candidates else "Default browser"
    if browser == "Default browser":
        if sys.platform == "win32":
            os.startfile(url)
            return True
        import webbrowser
        return webbrowser.open(url)
    if browser not in _BROWSERS:
        return False
    path = _find(browser)
    if not path:
        return False
    args = [str(path)]
    if candidates:
        from .browser_profile import window_profile
        from .browser_windows import browser_for_window
        hwnd = candidates[0][0]
        profile = window_profile(hwnd, browser, path)
        if not profile and sum(name == browser for _, name in candidates) > 1:
            return False
        if browser_for_window(hwnd, path) != browser:
            return False
        if profile:
            args.append("--profile-directory=" + profile)
    subprocess.Popen([*args, url], cwd=path.parent, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    return True
