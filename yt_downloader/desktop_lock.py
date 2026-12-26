"""Windows owns the PIN / biometrics prompt. Only a verification outcome reaches Tk."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import ttk

from .contracts import AppError
from .ui_theme import COLORS, enable_dark_title_bar


def verify_desktop(parent):
    from .windows_hello import verify

    previous = parent.grab_current()
    dialog = tk.Toplevel(parent, bg=COLORS["surface"])
    dialog.title("Windows Hello")
    dialog.transient(parent)
    if float(parent.attributes("-alpha")) == 0:
        dialog.attributes("-alpha", 0)
    dialog.protocol("WM_DELETE_WINDOW", lambda: None)
    ttk.Label(dialog, text="Complete the Windows Hello prompt to continue.", padding=22).pack()
    dialog.update_idletasks()
    enable_dark_title_bar(dialog)
    dialog.grab_set()
    hwnd = int(dialog.wm_frame(), 0)
    results = queue.SimpleQueue()
    done = tk.BooleanVar(dialog, False)

    def run():
        try:
            verify(hwnd)
        except AppError as exc:
            results.put((exc.code, exc.message))
        except Exception:
            results.put(("UNAVAILABLE", "Windows Hello is unavailable. Check your Windows sign-in options."))
        else:
            results.put(None)

    def poll():
        if results.empty():
            dialog.after(60, poll)
        else:
            done.set(True)

    try:
        threading.Thread(target=run, daemon=True).start()
        dialog.after(50, poll)
        dialog.wait_variable(done)
        failure = results.get_nowait()
        if failure:
            raise AppError(*failure)
    finally:
        dialog.destroy()
        if previous is not None and previous.winfo_exists():
            previous.grab_set()
