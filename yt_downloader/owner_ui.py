"""Local authorization of the private upload export, independent of channel sign-in."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import ttk

from . import google_channel, login_runtime
from .contracts import AppError
from .ui_theme import COLORS


def _approve(service, identity, token, windows, replies):
    try:
        revision = service.approve_originals(
            *identity, token, lambda url: login_runtime.open_google(url, "Chrome", windows))
        replies.put((revision, None))
    except AppError as exc:
        replies.put((None, exc.message))
    except Exception:
        replies.put((None, "Could not connect to Google. Check your connection and try again."))


def authorize(parent, service, profile, instance, lock, data, *, resume=False, batch_count=None):
    """Only return the saved account revision. No URLs, codes or grants enter Tk."""
    from .automation_ui import window

    identity = profile, instance, lock, data["google_revision"], data["account_revision"]
    windows = getattr(parent._root(), "browser_windows", None)
    owner = parent.winfo_toplevel()
    previous = owner.grab_current()
    top = window(owner, "Private uploads", "520x350")
    panel = ttk.Frame(top, padding=20, style="CardBody.TFrame")
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text="Enable private originals", style="SectionTitle.TLabel").pack(anchor="w")
    intro = f"Your list includes {batch_count} private upload{'s' if batch_count != 1 else ''}. " if batch_count else ""
    message = (intro + "“" + data["google_channel"]["title"] + "” is already linked. "
               "Use the same account in Chrome to let Google send your private originals to this PC. "
               "This keeps your existing profile.")
    explanation = ("Google prepares all private uploads on its servers. This PC reads the archive "
                   "index and saves only originals matching your links. If Google supplies "
                   "only a converted copy or cannot identify the original, the transfer stops.")
    for text in (message, explanation, "While permission is valid, downloads run in this app. "
                 "Allow CLI or MCP separately in Settings."):
        ttk.Label(panel, text=text, style="Muted.TLabel", wraplength=460).pack(fill="x", pady=(8, 0))
    row = ttk.Frame(panel, style="CardBody.TFrame")
    row.pack(side="bottom", fill="x", pady=(8, 0))
    status = ttk.Label(panel, style="Muted.TLabel", foreground=COLORS["primary"], wraplength=460,
                       text=("Your whole list will start automatically after approval." if batch_count else
                             "Your download will resume automatically after approval." if resume else ""))
    status.pack(fill="x", pady=(10, 0))
    token = timer = saved = None

    def close(event=None):
        nonlocal timer
        if token and token.cancel():
            # The atomic write won the race. Let poll report its committed revision.
            return
        if timer is not None:
            top.after_cancel(timer)
            timer = None
        top.destroy()

    def poll():
        nonlocal token, timer, saved
        timer = None
        try:
            saved, error = replies.get_nowait()
        except queue.Empty:
            timer = top.after(100, poll)
            return
        token = None
        if saved:
            top.destroy()
        else:
            status.configure(foreground=COLORS["danger_text"], text=error)
            start.configure(state="normal")

    replies = queue.SimpleQueue()

    def connect():
        nonlocal token
        if token is not None:
            return
        token = google_channel.SignInConsent()
        start.configure(state="disabled")
        status.configure(foreground=COLORS["primary"], text="Waiting for your approval in Chrome…")
        threading.Thread(target=_approve, args=(service, identity, token, windows, replies),
                         daemon=True).start()
        poll()

    ttk.Button(row, text="Cancel", style="Secondary.TButton", command=close).pack(side="left")
    start = ttk.Button(row, text="Allow export with Google", style="Primary.TButton", command=connect)
    start.pack(side="right")
    top.protocol("WM_DELETE_WINDOW", close)
    top.bind("<Escape>", close)
    top.bind("<Destroy>", lambda event: token.cancel() if event.widget is top and token else None)
    top.update_idletasks()
    top.minsize(max(520, panel.winfo_reqwidth()), max(350, panel.winfo_reqheight() + 32))
    try:
        top.grab_set()
        owner.wait_window(top)
    finally:
        if previous is not None and previous.winfo_exists():
            previous.grab_set()
    return saved
