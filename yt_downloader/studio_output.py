"""Collect one newly completed Studio download, keeping Chrome's original."""
from __future__ import annotations

import ctypes
import os
import re
import stat
import tempfile
import time
import unicodedata
import uuid
from pathlib import Path

from . import media_export
from .application import default_home, safe_output
from .contracts import AppError

IDLE_SECONDS = 300
START_SECONDS = 45
STABLE_SECONDS = 2


def _downloads():
    if os.name == "nt":
        folder_id = uuid.UUID("374DE290-123F-4565-9164-39C4925E467B").bytes_le
        result = ctypes.c_wchar_p()
        try:
            if ctypes.windll.shell32.SHGetKnownFolderPath(folder_id, 0, None, ctypes.byref(result)) == 0:
                return Path(result.value)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(result)
    return Path.home() / "Downloads"


def _key(name):
    value = unicodedata.normalize("NFKC", name).casefold()
    return "".join(c for c in value if c.isalnum() or unicodedata.category(c).startswith(("M", "So")))


def _matches(stem, title):
    return bool(_key(title)) and any(_key(name) == _key(title) for name in
                                     (stem, re.sub(r"\s*\(\d+\)$", "", stem)))


def _snapshot(folders):
    files = {}
    for folder in folders:
        if folder.resolve() != folder or _reparse(folder.lstat()):
            raise AppError("POLICY_DENIED", "Use local folders without links.")
        for path in folder.iterdir():
            if path.suffix.lower() not in (".mp4", ".crdownload"):
                continue
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode) and not _reparse(info) and info.st_nlink == 1:
                files[path] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    return files


def _reparse(info):
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _open_finished(path):
    if os.name != "nt":
        return path.open("rb")
    import msvcrt
    from ctypes import wintypes

    # Allow readers only, pinning the file against writers and renames.
    create = ctypes.windll.kernel32.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    handle = create(str(path), 0x80000000, 1, None, 3, 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError()
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(handle))
        raise
    return os.fdopen(fd, "rb")


def _metadata(path, check):
    with path.open("rb") as media:
        if media.read(8)[4:] != b"ftyp":
            raise AppError("VERIFICATION_FAILED", "Expected a Studio MP4 file.")
    streams = media_export.inspect(path, check)
    try:
        video = next(s for s in streams if s["codec_type"] == "video"
                     and not s.get("disposition", {}).get("attached_pic")
                     and int(s["nb_read_packets"]) > 0)
        width, height = media_export.dimensions(video)
        if min(width, height) <= 0:
            raise ValueError
        audio = any(s["codec_type"] == "audio" and int(s["nb_read_packets"]) > 0 for s in streams)
        return dict(width=width, height=height, has_audio=audio)
    except (StopIteration, KeyError, TypeError, ValueError, AttributeError):
        raise AppError("VERIFICATION_FAILED", "Studio did not produce a readable video.") from None


class StudioOutput:
    def __init__(self, folder: str, video_id: str):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{11}", video_id):
            raise AppError("INVALID_REQUEST", "Invalid Studio video ID.")
        self.video_id = video_id
        try:
            self.folder = Path(safe_output(folder, {"channel": "gui"}, default_home()))
            self.folder.mkdir(parents=True, exist_ok=True)
        except (ValueError, OSError):
            raise AppError("OUTPUT_ERROR", "Cannot create the selected output folder.") from None

    def begin(self):
        try:
            downloads = Path(safe_output(_downloads(), {"channel": "gui"}, default_home()))
            self.folders = {self.folder, downloads} if downloads.exists() else {self.folder}
            self.before = _snapshot(self.folders)
            self.old_ids = {stamp[:2] for stamp in self.before.values()}
        except OSError:
            raise AppError("OUTPUT_ERROR", "Cannot check the local download folders.") from None

    def _candidate(self, files, title):
        new = [p for p, stamp in files.items() if p not in self.before and stamp[:2] not in self.old_ids]
        videos = [p for p in new if p.suffix.lower() == ".mp4"]
        if len(videos) > 1 or (videos and not _matches(videos[0].stem, title)):
            raise AppError("CONFLICT", "Cannot identify a unique new Studio video.",
                           "Finish other downloads and retry with the Studio title.")
        if videos and len(new) == 1:
            return videos[0]
        return None

    def wait(self, title, check, progress):
        progress("Waiting for Chrome. If asked, save to Downloads or the selected folder.")
        previous = self.before
        active = time.monotonic()
        started = False
        try:
            while True:
                check()
                files = _snapshot(self.folders)
                now = time.monotonic()
                if files != previous:
                    previous = files
                    active = now
                    if not started and files.keys() - self.before.keys():
                        started = True
                        progress("Chrome is saving the file…")
                path = self._candidate(files, title)
                if path and now - active >= STABLE_SECONDS:
                    try:
                        source = _open_finished(path)
                    except OSError:
                        source = None
                    if source:
                        with source:
                            return self._save(source, path, files[path], title, check, progress)
                if now - active >= (IDLE_SECONDS if started else min(START_SECONDS, IDLE_SECONDS)):
                    raise AppError("TIMEOUT", "No completed Studio MP4 found.",
                                   "Check Chrome and save in Downloads or the selected folder.")
                time.sleep(0.5)
        except OSError:
            raise AppError("OUTPUT_ERROR", "Cannot read or save the Studio video.",
                           "Check folder permissions and free space.") from None

    def _save(self, source, path, stamp, title, check, progress):
        info = os.fstat(source.fileno())
        if _reparse(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or (
                info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != stamp:
            raise AppError("CONFLICT", "The downloaded file changed.")
        if path.parent == self.folder:
            progress("Verifying the Studio video…")
            result = _metadata(path, check)
            check()
            if self._candidate(_snapshot(self.folders), title) != path:
                raise AppError("CONFLICT")
            return dict(result, file_path=str(path))
        progress("Copying the Studio download…")
        with tempfile.NamedTemporaryFile(dir=self.folder, suffix=".tmp", delete=False) as out:
            temp = Path(out.name)
            try:
                while data := source.read(1024 * 1024):
                    check()
                    out.write(data)
                out.close()
                if temp.stat().st_size != info.st_size:
                    raise AppError("VERIFICATION_FAILED")
                progress("Verifying the Studio video…")
                result = _metadata(temp, check)
                check()
                latest = _snapshot(self.folders)
                if self._candidate(latest, title) != path or latest[path] != stamp:
                    raise AppError("CONFLICT")
                for i in range(1000):
                    suffix = f" ({i})" if i else ""
                    # Keep the sanitized Chrome name within Windows component limits.
                    stem = path.stem[:100].rstrip(" .")
                    target = self.folder / f"{stem} [{self.video_id}]{suffix}.mp4"
                    try:
                        if os.name == "nt":
                            temp.rename(target)
                        else:
                            os.link(temp, target)
                        return dict(result, file_path=str(target))
                    except FileExistsError:
                        continue
                raise AppError("OUTPUT_ERROR")
            finally:
                out.close()
                temp.unlink(missing_ok=True)
