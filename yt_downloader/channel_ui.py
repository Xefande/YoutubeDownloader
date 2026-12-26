"""Interactive Chrome OAuth for a personal profile's YouTube channel."""
from __future__ import annotations

import queue
import threading
from datetime import datetime
from tkinter import ttk

from . import google_channel
from .consent import Consent
from .contracts import AppError
from .login_runtime import open_google
from .ui_theme import COLORS


def _connect(service, profile, instance, previous, revision, checking, token, results, windows=None):
    # No references to Tk widgets in worker threads. Never enqueue OAuth credentials.
    try:
        token.check()
        client = service.google_client()
        if client is None:
            raise AppError("CONFIG_ERROR", "Channel verification is unavailable in this build.")
        if checking:
            saved = service.saved_channel(profile, instance, revision)
            connection = google_channel.recheck(client, saved, token)
        else:
            connection = google_channel.connect(client, lambda url: open_google(url, "Chrome", windows), token)
        token.check()
        if not isinstance(connection, google_channel.Connection):
            raise AppError("AUTH_REQUIRED", "Please sign in again to link this channel.")
        revision = service.set_channel(profile, previous, connection, token, instance=instance, revision=revision)
        results.put((connection.channel, revision, None))
    except AppError as exc:
        results.put((None, None, (exc.code, exc.message)))
    except Exception:
        results.put((None, None, ("UNAVAILABLE", "Could not verify the channel. Try again.")))


class ChannelPanel(ttk.Frame):
    """Keep the desktop responsive during both sign-in and connection checks."""

    def __init__(self, parent, service, profile, channel, *, revision=None, changed=None, instance=None):
        super().__init__(parent, style="CardBody.TFrame")
        self.service = service
        self.profile = profile
        self.instance = instance
        self.channel = channel
        self.revision = revision
        self.token = self.timer = None
        self.checking = self.reconnect = False
        self.bind("<Destroy>", self._destroyed)
        self.changed = changed
        ttk.Label(self, text="YouTube channel", style="SectionTitle.TLabel").pack(anchor="w", pady=4)
        if getattr(self._root(), "isolated_profiles", False):
            ttk.Label(self, text="This window uses separate profiles. Changes here do not affect the installed app.",
                      style="Muted.TLabel", wraplength=430).pack(anchor="w", pady=(0, 4))
        self.message = ttk.Label(self, text="", wraplength=430, justify="left", style="Muted.TLabel")
        self.message.pack(fill="x", pady=(2, 8))
        self.message.bind("<Configure>", lambda e: self.message.configure(wraplength=max(120, e.width - 6)))
        self.row = ttk.Frame(self, style="CardBody.TFrame")
        self.row.pack(fill="x")
        try:
            self.configured = self.service.google_client(timeout=0) is not None
            if self.configured and google_channel.publisher_audience() == "testing":
                # This is a build-time declaration. The publisher can change the
                # live audience without replacing an already installed client.
                ttk.Label(self, text="While Google sign-in is in testing, only invited accounts can connect.",
                          style="Muted.TLabel", wraplength=420).pack(before=self.message, anchor="w", pady=2)
        except Exception:
            self.configured = False
            self.render("Could not read the app's sign-in settings. Reopen Settings and try again.")
        else:
            self.render()

    def _progress_text(self):
        if self.checking:
            return "Checking your saved channel with YouTube…"
        if self.token.exchanging.is_set():
            return "Google responded. Checking your channel with YouTube…"
        return ("Waiting for your approval in Chrome. Keep this tab open.\n"
                "If you closed Chrome, click Cancel and start again.")

    def render(self, error=None, *, verified=False):
        for widget in self.row.winfo_children():
            widget.destroy()
        if self.token:
            text = self._progress_text()
            self.action("Cancel", self.cancel)
        elif self.channel:
            label = "Verified channel" if verified else "Saved channel"
            text = label + "  ·  " + self.channel["title"]
            if verified:
                text += "\nChecked at " + datetime.now().strftime("%H:%M:%S") + "  ·  Saved on this PC"
            if self.configured:
                if self.revision and not self.reconnect:
                    self.action("Check channel", lambda: self.start(checking=True), primary=True)
                else:
                    text += "\nReconnect in Chrome to verify this saved channel."
                    self.action("Reconnect", self.start, primary=True)
            else:
                text += "\nGoogle sign-in is unavailable in this copy."
            text += "\nUnlinking keeps you signed in to Chrome."
            self.action("Unlink channel", self.unlink)
            if error:
                error = self.channel["title"] + "\n" + error
        elif self.configured:
            text = "Choose your Google account in Chrome. This profile saves read-only channel access on this PC."
            self.action("Continue with Google", self.start, primary=True)
        elif getattr(self._root(), "isolated_profiles", False):
            text = "Google sign-in is not configured in this test window. Open the installed app to sign in."
        else:
            text = "Google sign-in is unavailable. This copy has no Google client configured by the publisher."
        self.message.configure(text=error or text, foreground=COLORS["danger_text" if error else "primary"])

    def action(self, label, command, primary=False):
        ttk.Button(self.row, text=label, command=command,
                   style="Primary.TButton" if primary else "Secondary.TButton").pack(side="left", padx=(0, 7))

    def start(self, *, checking=False):
        if self.token is not None or not self.configured:
            return
        try:
            current = self.service.store.resolve_gui(self.profile)[1]
            if self.instance is not None and current != self.instance:
                raise AppError("CONFLICT", "The profile changed. Reopen Settings and try again.")
            self.instance = current
        except AppError as exc:
            self.render(exc.message)
            return
        self.checking = checking
        self.token = Consent(30) if checking else google_channel.SignInConsent()
        self.results = results = queue.SimpleQueue()
        self.render()
        windows = getattr(self._root(), "browser_windows", None)
        threading.Thread(target=_connect, args=(self.service, self.profile, self.instance, self.channel,
                         self.revision, checking, self.token, results, windows), daemon=True).start()
        self.timer = self.after(80, self.poll, self.token, results)

    def _saved(self, channel, revision):
        self.channel, self.revision = channel, revision
        self.reconnect = False
        if self.changed:
            self.changed(channel, revision)

    def poll(self, token, results):
        if self.token is not token:
            return
        self.timer = None
        if not results.empty():
            channel, revision, error = results.get_nowait()
            self.token = None
            if error:
                if error[0] == "AUTH_REQUIRED":
                    self.reconnect = True
                self.render(self._timeout_message() if error[0] == "TIMEOUT" else error[1])
            else:
                self._saved(channel, revision)
                self.render(verified=True)
        elif token.is_set() and not token.committed:
            self.cancel(self._timeout_message())
        else:
            text = self._progress_text()
            if self.message.cget("text") != text:
                self.message.configure(text=text)
            self.timer = self.after(100, self.poll, token, results)

    def _timeout_message(self):
        if self.checking:
            return "The channel check timed out. Try Check channel again."
        action = "Reconnect" if self.channel else "Continue with Google"
        return f"Google did not respond. Check your connection and click {action} to try again."

    def cancel(self, message=None):
        if self.token is not None and self.token.cancel():
            # The worker already saved this exact profile instance. Consume its public
            # result without waiting for the vault or resolving a potentially reused name.
            if self.timer is not None:
                self.after_cancel(self.timer)
            self.poll(self.token, self.results)
            return
        self._stop()
        self.render(message)

    def _stop(self):
        if self.token is not None:
            self.token.cancel()
        self.token = None
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None

    def _destroyed(self, event):
        if event.widget is self:
            self._stop()

    def unlink(self):
        try:
            revision = self.service.set_channel(self.profile, self.channel, None,
                                                instance=self.instance, revision=self.revision)
        except AppError as exc:
            self.render("Settings are busy. Try again." if exc.code == "TIMEOUT" else exc.message)
            return
        self._saved(None, revision)
        self.render()
