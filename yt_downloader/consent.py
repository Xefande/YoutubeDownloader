"""Linearize local cancellation against the final encrypted file replacement."""
from __future__ import annotations

import os
import threading
import time

from .contracts import AppError


class Consent:
    def __init__(self, timeout):
        self._lock = threading.Lock()
        self._cancelled = threading.Event()
        self._deadline = None if timeout is None else time.monotonic() + timeout
        self.committed = False

    def is_set(self):
        return self._cancelled.is_set() or (
            self._deadline is not None and time.monotonic() >= self._deadline)

    def check(self):
        if self.is_set():
            raise AppError("CONFLICT")

    def cancel(self):
        with self._lock:
            self._cancelled.set()
            return self.committed

    def replace(self, temp, destination):
        # No network, encryption, retry sleep or profile lock acquisition here.
        with self._lock:
            self.check()
            os.replace(temp, destination)
            self.committed = True
