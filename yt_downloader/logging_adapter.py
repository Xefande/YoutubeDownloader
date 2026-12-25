from __future__ import annotations

import hashlib
import threading
from typing import Protocol


class LogSink(Protocol):
    def put(self, message: str, /) -> None: ...


class QueueLogger:
    """Thread-safe yt-dlp logging with bounded warning deduplication and counts."""

    def __init__(self, q: LogSink):
        self.q = q
        self._seen: dict[bytes, None] = {}
        self._lock = threading.Lock()
        self.warning_count = 0
        self.error_count = 0

    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        # Engine text can include private titles, signed URLs and request headers.
        pass

    def warning(self, msg: str) -> None:
        key = hashlib.sha256(msg.strip().encode("utf-8", "replace")).digest()
        with self._lock:
            if key in self._seen:
                return
            if len(self._seen) >= 512:
                del self._seen[next(iter(self._seen))]
            self._seen[key] = None
            self.warning_count += 1
        self.q.put("WARNING: The download engine reported a warning.")

    def error(self, msg: str) -> None:
        with self._lock:
            self.error_count += 1
        self.q.put("ERROR: The download engine could not complete the request.")


# Retained for integrations that imported the original UI-named adapter.
TkLogger = QueueLogger
