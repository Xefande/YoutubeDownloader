"""Local-only YouTube consent. No machine request may provide the file or permissions."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
import uuid
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .ui_theme import COLORS, configure_styles, enable_dark_title_bar
from .account_service import PERMISSIONS


def _failure(exc):
    # Avoid displaying native filenames, login data or provider exception strings.
    return {
        "CONFLICT": "The request or session changed or expired. Refresh and try again.",
        "AUTH_REQUIRED": "YouTube sign-in is missing or expired. Choose a new signed-in session.",
        "INVALID_REQUEST": "Choose an unexpired YouTube-only Netscape session on this PC.",
        "CONFIG_ERROR": "The protected account store is unavailable. Check your Windows profile.",
        "OUTPUT_ERROR": "Could not save your session. Check local storage and try again.",
        "TOOLS_BUSY": "A tool update is running. Please try again when it finishes.",
        "TOOL_MISSING": "Restart the app and check for tool updates.",
        "NETWORK": "Could not reach YouTube. Check your connection and try again.",
        "TIMEOUT": "The connection timed out. Please try again.",
    }.get(getattr(exc, "code", None), "Could not verify the connection. Please retry.")


class AccountPanel(ttk.Frame):
    """Channel identity and download permissions are independent per profile."""

    def __init__(self, parent, service, profile, display_name, changed, request_id=None):
        super().__init__(parent, style="CardBody.TFrame", padding=4)
        self.service = service
        self.profile = profile
        self.changed = changed
        self.request_id = request_id
        self.display_name = display_name
        self.approved = False
        self.flags = {}
        self.saved_flags = {}
        self.browser = tk.StringVar(self, "Automatic")
        self.saved_browser = None
        self.channel_panel = None
        self._advanced = False
        self._poll = None
        self.bind("<Destroy>", self._stop_poll)
        self.refresh()

    def _stop_poll(self, event=None):
        if self._poll is not None:
            self.after_cancel(self._poll)
            self._poll = None

    def connecting(self):
        return self.channel_panel is not None and self.channel_panel.token is not None

    def refresh(self):
        if self.connecting():
            self.feedback("Wait for the channel check or choose Cancel first.")
            return
        if self.has_edits():
            self.feedback("Save or discard your changes before refreshing.")
            return
        self._stop_poll()
        for widget in self.winfo_children():
            widget.destroy()
        self.channel_panel = None
        self.flags = {}
        self.saved_flags = {}
        self.saved_browser = None
        if self.request_id:
            self.note(f"Profile   ·   {self.display_name} ({self.profile})")
        if self.profile == "default":
            self.note("Public videos are available without a YouTube account. "
                      "Choose a personal profile on the left or click + Add profile to sign in.")
            return
        try:
            self.data = data = self.service.details(self.profile, self.request_id, lock_timeout=0)
        except Exception:
            self.note("Account details are unavailable. You can still download public videos.")
            self.button("Try again", self.refresh)
            return
        self.pending = data.get("request_state") == "pending"
        self.linked = data["state"] in ("linked", "expired")
        if self.request_id and (not self.pending or data.get("request_id") != self.request_id):
            self.note("This request has expired or closed. Start a new one in the requesting app.")
            return
        self.saved_browser = data.get("browser", "Automatic")
        self.browser.set(self.saved_browser)
        if self.linked or self.pending:
            values = (data.get("pending_permissions") or {}) if self.pending else data
            self.saved_flags = {k: values.get(k, False) for k in PERMISSIONS}
            self.flags = {k: tk.BooleanVar(self, v) for k, v in self.saved_flags.items()}

        if not self.request_id:
            from .channel_ui import ChannelPanel
            self.channel_panel = ChannelPanel(self, self.service, self.profile, data.get("google_channel"),
                                              revision=data.get("google_revision"),
                                              instance=getattr(self._root(), "_profile_instance", None),
                                              changed=self._channel_changed)
            self.channel_panel.pack(fill="x")
            ttk.Separator(self, orient="horizontal").pack(fill="x", pady=(14, 8))
            self.originals = ttk.Frame(self, style="CardBody.TFrame")
            self.originals.pack(fill="x")
            self._original_controls()
            if not self.pending and not self.linked:
                self.advanced_button = ttk.Button(self, text="Advanced", command=self.toggle_advanced,
                                                  style="Secondary.TButton")
                self.advanced_button.pack(anchor="w", pady=4)

        self.more = ttk.Frame(self, style="CardBody.TFrame")
        self.message = self.note("")
        self.message.configure(foreground=COLORS["primary"])
        if self.linked or self.pending or self._advanced:
            self.show_advanced()

    def _channel_changed(self, value, revision):
        # set_channel already committed. Keep pending permission edits and
        # optimistic concurrency checks intact for the independent Save action.
        self.data["google_channel"] = value
        self.data["google_revision"] = revision
        root = self._root()
        if getattr(root, "profile", None) == self.profile and hasattr(root, "show_channel_access"):
            root.show_channel_access(revision if value else None)
        if not value and self.data.get("session_method") == "original":
            self.after_idle(self.committed)
        else:
            self._original_controls()

    def _original_controls(self):
        for w in self.originals.winfo_children():
            w.destroy()
        if self.pending or self.linked:
            return
        if self.data.get("google_channel") and self.data.get("google_revision") and self.channel_panel.configured:
            self.note("Your channel is linked. Google needs separate permission to transfer your "
                      "private uploads. Once enabled, paste a link and choose Download video.", self.originals)
            row = ttk.Frame(self.originals, style="CardBody.TFrame")
            row.pack(fill="x")
            self.button("Enable private originals", self._enable_originals, row, primary=True)
        else:
            self.note("Public videos work without sign-in. Link your channel to enable private originals.",
                      self.originals)

    def _enable_originals(self):
        from .owner_ui import authorize
        if self.has_edits():
            self.feedback("Save or discard your changes first.")
            return
        root = self._root()
        if authorize(self, self.service, self.profile, root._profile_instance, root._desktop_lock, self.data):
            self.committed()

    def toggle_advanced(self):
        if self.more.winfo_manager():
            self.more.pack_forget()
            self._advanced = False
            self.advanced_button.configure(text="Advanced")
        else:
            self.show_advanced()

    def show_advanced(self):
        self._advanced = True
        self.more.pack(fill="x", before=self.message)
        if not self.pending and not self.linked:
            self.advanced_button.configure(text="Hide advanced")
        if self.more.winfo_children():
            return
        parent = self.more
        data = self.data
        ttk.Label(parent, text="Download access", style="SectionTitle.TLabel").pack(anchor="w", pady=4)
        if self.pending:
            if data.get("channel") != "gui":
                channel = str(data.get("channel")).upper()
                self.note(f"Request from {channel}   ·   {data['request_id']}\nExpires {data['expires_at']}", parent)
            self.note("Optional import for advanced users. Import an existing YouTube-only Netscape session (.txt). The account identity is "
                      "unverified. Only approve a file and request you trust.", parent)
        elif data.get("session_method") == "original":
            self.note("Google permission expired. Renew to download private uploads." if data["state"] == "expired"
                      else "Private originals enabled. Paste one of your own links and choose Download video. "
                           "Your quality setting limits the saved resolution.", parent)
        elif self.linked:
            self.note("Session expired. Renew to restore access." if data["state"] == "expired" else
                      "A download session is saved on this PC. Its account can differ from the channel above.", parent)
        else:
            self.note("Optional import for advanced users who already have a YouTube-only Netscape session file (.txt). "
                      "Skip this if you do not have one. Keep the file private.", parent)
            actions = ttk.Frame(parent, style="CardBody.TFrame")
            actions.pack(fill="x", pady=6)
            self.button("Set up download access", lambda: self.request("account_connect"), actions)
            self.button("Refresh requests", self.refresh, actions)

        if self.linked or self.pending:
            self.note("Optional permissions for the command line (CLI) and connected apps (MCP)", parent)
            if self.pending:
                self.note("Save remembers your choices. Access starts only after you confirm.", parent)
            permissions = ttk.Frame(parent, style="CardBody.TFrame")
            permissions.pack(fill="x")
            for index, (key, label) in enumerate((
                    ("cli", "Allow CLI to use this session"), ("cli_disconnect", "Allow CLI to disconnect"),
                    ("mcp", "Allow MCP to use this session"), ("mcp_disconnect", "Allow MCP to disconnect"))):
                ttk.Checkbutton(permissions, variable=self.flags[key], text=label).grid(
                    row=index // 2, column=index % 2, sticky="w", padx=(0, 8))
            actions = ttk.Frame(parent, style="CardBody.TFrame")
            actions.pack(fill="x", pady=6)
            if self.pending:
                self.button("Choose session file (.txt)", self.approve, actions)
                self.button("Reject", self.deny, actions)
            else:
                self.button("Save access", self.save_edits, actions)
                if data.get("session_method") == "original":
                    self.button("Renew", self._enable_originals, actions)
                else:
                    self.button("Renew", lambda: self.request("account_renew"), actions)
                self.button("Disconnect", self.disconnect, actions)
            row = ttk.Frame(parent, style="CardBody.TFrame")
            row.pack(fill="x")
            if not self.pending and data["state"] == "linked" and data.get("session_method") != "original":
                self.button("Test connection", self.test_connection, row)
            self.button("Refresh requests", self.refresh, row)

        if not self.request_id:
            row = ttk.Frame(parent, style="CardBody.TFrame")
            row.pack(fill="x", pady=(12, 4))
            ttk.Label(row, text="Open video links in", style="Muted.TLabel").pack(side="left", padx=(0, 8))
            ttk.Combobox(row, state="readonly", textvariable=self.browser,
                         values=("Automatic", "Default browser", "Chrome", "Edge")).pack(side="left")

            self.note("This choice applies only to links. Google sign-in always opens in Chrome.", parent)
            if self.pending or not self.linked:
                self.button("Save choices", self.save_edits, row)

    def feedback(self, text):
        self.message.configure(text=text)

    def note(self, text, parent=None):
        label = ttk.Label(parent or self, text=text, wraplength=460, style="Muted.TLabel")
        label.pack(fill="x", pady=4)
        label.bind("<Configure>", lambda e: label.configure(wraplength=max(120, e.width - 6)))
        return label

    def button(self, text, callback, row=None, *, primary=False):
        def run():
            if self.connecting():
                self.feedback("Wait for the channel check or choose Cancel first.")
                return
            try:
                callback()
            except Exception as exc:
                message = _failure(exc)
                if self.flags:
                    self.feedback(message)
                else:
                    self.note(message)
        ttk.Button(row or self, text=text, command=run, style="Primary.TButton" if primary else "Secondary.TButton").pack(
            side="left" if row else "top", anchor="w", padx=(0, 5), pady=2)

    def permissions_dict(self):
        return {key: flag.get() for key, flag in self.flags.items()}

    def test_connection(self):
        if self._poll is not None:
            return
        self.feedback("Checking sign-in with YouTube…")
        results = queue.SimpleQueue()
        service, profile, revision = self.service, self.profile, self.data["account_revision"]

        def verify():
            try:
                service.test_connection(profile, revision)
                results.put("YouTube recognizes this session. Access to individual videos may vary.")
            except Exception as exc:
                results.put(_failure(exc))

        def poll():
            try:
                message = results.get_nowait()
            except queue.Empty:
                self._poll = self.after(100, poll)
            else:
                self._poll = None
                self.feedback(message)

        threading.Thread(target=verify, daemon=True).start()
        poll()

    def has_edits(self):
        return self.saved_browser is not None and (
            self.browser.get() != self.saved_browser or self.permissions_dict() != self.saved_flags)

    def committed(self, *, preserve_browser=False):
        draft = self.browser.get() if preserve_browser and self.saved_browser != self.browser.get() else None
        self.saved_browser = None
        self.changed()
        if draft and self.saved_browser is not None and draft != self.saved_browser:
            self.browser.set(draft)
            self.feedback("Browser choice still pending. Click Save to keep it.")

    def save_edits(self):
        if self.connecting():
            self.feedback("Wait for the channel check or choose Cancel first.")
            return False
        if not self.has_edits():
            self.feedback("These choices are already saved.")
            return True
        # Avoid the legacy 'off' / 'browser' transitions that revoke grants.
        if self.pending:
            mode = "file"
        elif self.linked:
            mode = self.data.get("session_method") or "saved"
        else:
            mode = "browser" if self.data.get("google_channel") else self.data.get("method", "off")
        self.service.save_connection(self.profile, self.data, mode, self.browser.get(), self.permissions_dict())
        pending = self.pending
        linked = self.linked
        self.committed()
        if pending:
            self.feedback("Choices saved. Confirm the session file to grant access.")
        elif linked:
            self.feedback("Browser and permissions saved for this profile.")
        else:
            self.feedback("Link browser saved for this profile.")
        return True

    def request(self, operation):
        if self.has_edits():
            self.feedback("Save or discard changes before starting a new request.")
            return
        self.service.execute(operation, {"profile": self.profile, "account_revision": self.data["account_revision"],
                                         "idempotency_key": uuid.uuid4().hex}, {"channel": "gui"})
        self.refresh()

    def sign_in(self):
        from .signin_ui import sign_in_dialog
        flags = self.permissions_dict()
        linked = sign_in_dialog(self.winfo_toplevel(), self.service, self.profile, self.display_name,
                                self.data, flags, _failure)
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        if linked:
            self.approved = True
            self.saved_flags = flags
            self.committed(preserve_browser=True)
        else:
            self.feedback("No access granted. Close the temporary Firefox window if it is still open.")

    def approve(self):
        path = filedialog.askopenfilename(parent=self, title="Choose a YouTube session file",
                                          filetypes=[("Netscape session files", "*.txt")])
        if not path:
            return
        flags = self.permissions_dict()
        enabled = ", ".join(k.upper().replace("_", " ") for k, v in flags.items() if v) or "Desktop app only"
        if not messagebox.askyesno("Confirm connection", f"Link or replace the session for "
                                   f"{self.display_name} ({self.profile})?\nIdentity unverified.\n"
                                   f"Access   ·   {enabled}", parent=self, default="no"):
            return
        self.service.approve(self.profile, self.data["request_id"], Path(path),
                             choice_revision=self.data.get("choice_revision"), **flags)
        self.approved = True
        self.saved_flags = flags
        self.committed(preserve_browser=True)

    def deny(self):
        self.service.deny(self.profile, self.data["request_id"])
        self.saved_flags = self.permissions_dict()
        self.committed()

    def disconnect(self):
        if messagebox.askyesno("Disconnect", f"Remove download access for {self.display_name}? "
                               "This keeps your channel link. Active jobs may be affected.",
                               parent=self, default="no"):
            self.service.execute("account_disconnect", {"profile": self.profile,
                                 "account_revision": self.data["account_revision"]}, {"channel": "gui"})
            self.saved_flags = self.permissions_dict()
            self.committed()


def open_approval(profile: str, request_id: str) -> int:
    from .application import Application
    from .desktop_lock import verify_desktop

    service = Application({"channel": "gui"})
    info = service.profiles.execute("profile", {"name": profile})
    root = tk.Tk()
    from .branding import APP_NAME
    root.title(f"{APP_NAME} · YouTube")
    root.configure(bg=COLORS["bg"])
    configure_styles(root)
    instance = service.profiles.resolve_gui(profile)[1]
    lock = service.accounts.desktop_lock(profile, instance)
    if lock:
        try:
            verify_desktop(root)
            if service.accounts.desktop_lock(profile, instance) != lock:
                root.destroy()
                return 1
        except Exception:
            root.destroy()
            return 1
    panel = AccountPanel(root, service.accounts, profile, info["display_name"], root.destroy, request_id)
    panel.pack(fill="both", expand=True, padx=12, pady=12)
    root.update_idletasks()
    enable_dark_title_bar(root)
    root.mainloop()
    return 0 if panel.approved else 1
