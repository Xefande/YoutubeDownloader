"""Run signed-browser discovery and user-requested launches outside the Tk thread."""
from __future__ import annotations

import queue
import threading
import time

from . import login_runtime


def background(owner, action, done):
    """Only plain data crosses threads. A closed panel never receives a late callback."""
    result = queue.SimpleQueue()
    deadline = time.monotonic() + 15
    timer = None

    def run():
        try:
            result.put(bool(action()))
        except Exception:
            result.put(False)

    def closing(event):
        if event.widget is owner and timer is not None:
            owner.after_cancel(timer)

    def poll():
        nonlocal timer
        timer = None
        try:
            value = result.get_nowait()
        except queue.Empty:
            if time.monotonic() < deadline:
                timer = owner.after(80, poll)
                return
            value = False
        owner.unbind("<Destroy>", binding)
        done(value)

    binding = owner.bind("<Destroy>", closing, add="+")
    timer = owner.after(40, poll)
    threading.Thread(target=run, daemon=True).start()


def launch(owner, target, browser, done):
    windows = getattr(owner._root(), "browser_windows", None)
    background(owner, lambda: login_runtime.open_youtube(target, browser, windows), done)
