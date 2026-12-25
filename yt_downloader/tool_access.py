"""Coordinate readers and tool replacements across processes in one installation."""
from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


class ToolsBusy(RuntimeError):
    """A running operation holds an incompatible tools handle."""


@contextmanager
def tool_access(app_dir: Path, *, exclusive: bool) -> Iterator[None]:
    app_dir.mkdir(parents=True, exist_ok=True)
    # Keep this stable pathname after release. The OS releases the handle on exit.
    path = app_dir / ".yt-tools.lock"
    busy = "Another download, tool update or installer is using these tools. Try again when it finishes."
    if os.name == "nt":
        import _winapi
        # Same share modes as File.Open in the Windows installer.
        file_share_read, open_always, normal = 1, 4, 0x80
        access = _winapi.GENERIC_READ
        if exclusive:
            access |= _winapi.GENERIC_WRITE
        try:
            handle = _winapi.CreateFile(str(path), access, 0 if exclusive else file_share_read,
                                        0, open_always, normal, 0)
        except OSError as exc:
            if exc.winerror == 32:
                raise ToolsBusy(busy) from exc
            raise
        try:
            yield
        finally:
            _winapi.CloseHandle(handle)
    else:
        import fcntl
        with path.open("a+b") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_NB | (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH))
            except BlockingIOError as exc:
                raise ToolsBusy(busy) from exc
            yield
