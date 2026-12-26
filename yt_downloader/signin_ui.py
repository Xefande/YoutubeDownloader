"""Cancellable, explicit download access review. No interaction with the user's browser profile."""
from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from contextlib import suppress
from datetime import datetime
from tkinter import ttk

from .automation_ui import window
from .consent import Consent
from .desktop_signin import SignInWindow
from .profile_ui import center_dialog
from .ui_theme import COLORS


def _retire(login):
    # No disk retries, browser waits or directory walks on the Tk event loop.
    with suppress(Exception):
        login.close()


def sign_in_dialog(owner, accounts, profile, name, request, flags, failure):
    prior = owner.grab_current()
    dialog = window(owner, "YouTube sign-in", "")
    body = ttk.Frame(dialog, style="CardBody.TFrame", padding=20)
    body.pack(fill="both", expand=True)
    request_id = request["request_id"]
    expiry = datetime.fromisoformat(request["expires_at"].replace("Z", "+00:00")).timestamp()
    token = Consent(max(0, min(600, expiry - time.time())))
    ttk.Label(body, text="Allow downloads with Firefox", style="SectionTitle.TLabel").pack(anchor="w")
    allowed = ", ".join(label for key, label in (
        ("cli", "CLI downloads"), ("mcp", "MCP downloads"), ("cli_disconnect", "CLI disconnect"),
        ("mcp_disconnect", "MCP disconnect")) if flags[key]) or "Desktop app only"
    text = (f"Profile   ·   {name} ({profile})\nRequested by   ·   {request['channel'].upper()}\n"
            f"Access   ·   {allowed}\n\n"
            "1. Sign in to YouTube in the separate Firefox window.\n"
            "2. Check the account, then close only that window.\n"
            "3. Confirm below to check and save download access on this PC.\n\n"
            "Only this temporary window is used. Your session can expire and using it may restrict your account.")
    ttk.Label(body, text=text, style="Muted.TLabel", wraplength=420, justify="left").pack(anchor="w", pady=10)
    status = ttk.Label(body, text="Opening Firefox…", wraplength=420, foreground=COLORS["primary"])
    status.pack(anchor="w", pady=8)
    row = ttk.Frame(body, style="CardBody.TFrame")
    row.pack(fill="x", pady=(8, 0))
    login = timer = None
    approved = busy = False
    results = queue.SimpleQueue()
    startup = queue.SimpleQueue()
    handoff = threading.Lock()
    deadline = time.monotonic() + 30

    def close(*_):
        nonlocal approved
        approved = token.cancel() or approved
        dialog.destroy()
        return "break"

    def prepare():
        try:
            token.check()
            candidate = SignInWindow(accounts, profile, request_id, cancellation=token)
        except Exception as exc:
            startup.put((None, getattr(exc, "code", None), failure(exc)))
            return
        with handoff:
            if not token.is_set():
                startup.put((candidate, None, None))
                return
        _retire(candidate)

    def complete(active):
        try:
            accounts.approve_sign_in(profile, request_id, active, cancellation=token,
                                     choice_revision=request.get("choice_revision"), **flags)
            results.put(None)
        except Exception as exc:
            results.put(failure(exc))
        finally:
            _retire(active)

    def failed(message):
        token.cancel()
        status.configure(text=message, foreground=COLORS["danger_text"])
        confirm.configure(state="disabled")
        cancel.configure(text="Close")

    def tick():
        nonlocal timer, approved, login
        timer = None
        if token.is_set() or time.time() >= expiry:
            close()
            return
        if busy:
            if not results.empty():
                error = results.get_nowait()
                if error:
                    failed(error)
                else:
                    approved = True
                    close()
                return
            if time.monotonic() >= deadline:
                if token.cancel():
                    close()
                else:
                    failed("The connection check timed out. Check your network and try again.")
                return
        elif login is None:
            if not startup.empty():
                login, code, error = startup.get_nowait()
                if login is None:
                    if code == "TOOL_MISSING":
                        failed("Firefox is unavailable. Close this window and choose another connection method.")
                    else:
                        failed(error)
                    return
            elif time.monotonic() >= deadline:
                failed("Firefox took too long to open. Close this dialog and try again.")
                return
        if login is not None and not busy:
            if login.running():
                status.configure(text="Waiting for the separate Firefox window to close. You can cancel at any time.")
            else:
                status.configure(text="Firefox closed. Confirm to check download access.")
                confirm.configure(state="normal")
        timer = dialog.after(100, tick)

    def submit():
        nonlocal busy, deadline
        if busy or token.is_set() or login is None or login.running() or time.time() >= expiry:
            return
        busy = True
        deadline = time.monotonic() + 45
        confirm.configure(state="disabled")
        status.configure(text="Checking your sign-in with YouTube…")
        threading.Thread(target=complete, args=(login,), daemon=True).start()

    cancel = ttk.Button(row, text="Cancel", command=close, style="Secondary.TButton")
    cancel.pack(side="left")
    confirm = ttk.Button(row, text="Confirm & link", command=submit, state="disabled", style="Primary.TButton")
    confirm.pack(side="right")
    dialog.protocol("WM_DELETE_WINDOW", close)
    dialog.bind("<Escape>", close)
    center_dialog(dialog)
    dialog.grab_set()
    try:
        threading.Thread(target=prepare, daemon=True).start()
        timer = dialog.after(50, tick)
        dialog.wait_window()
    finally:
        token.cancel()
        with handoff:
            if login is None and not startup.empty():
                login = startup.get_nowait()[0]
        if login is not None and not busy:
            threading.Thread(target=_retire, args=(login,), daemon=True).start()
        with suppress(tk.TclError):
            if timer is not None:
                owner.after_cancel(timer)
        with suppress(tk.TclError):
            if prior is not None and prior.winfo_exists():
                prior.grab_set()
    return approved
