"""Local-only YouTube consent. No machine request may provide the file or permissions."""
from __future__ import annotations

import tkinter as tk
import uuid
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .ui_theme import COLORS, configure_styles, enable_dark_title_bar


class AccountPanel(ttk.Frame):
    def __init__(self, parent, service, profile, display_name, changed, request_id=None):
        super().__init__(parent, style="CardBody.TFrame", padding=4)
        self.service = service
        self.profile = profile
        self.changed = changed
        self.request_id = request_id
        self.display_name = display_name
        self.approved = False
        self.refresh()

    def refresh(self):
        for widget in self.winfo_children():
            widget.destroy()
        self.flags = {}
        if self.request_id:
            self.note(f"Profile   ·   {self.display_name} ({self.profile})")
        if self.profile == "default":
            self.note("Public videos are available without a YouTube account. "
                      "To link your own account, select an existing personal profile or choose + Add profile.")
            return
        try:
            self.data = self.service.details(self.profile, self.request_id)
        except Exception:
            self.note("Account details are unavailable. You can still download public videos.")
            self.button("Try again", self.refresh)
            return
        data = self.data
        pending = data.get("request_state") == "pending"
        if self.request_id and (not pending or data.get("request_id") != self.request_id):
            self.note("This request has expired or closed. Start a new one in the requesting app.")
            return
        if pending:
            channel = str(data.get("channel")).upper()
            operation = "Renew" if data["request_kind"] == "renew" else "Link"
            self.note(f"{operation} a YouTube account   ·   Requested by {channel}\n"
                      f"Expires {data['expires_at']}   ·   {data['request_id']}")
            self.note("Sign in to your own YouTube account in your browser. "
                      "Choose an existing YouTube-only Netscape session file to review the connection.")
            self.button("Open YouTube", lambda: webbrowser.open("https://www.youtube.com/"))
            self.note("Account identity is unverified. The session can expire and using it may restrict your account. "
                      "Protect the original file, which stays on disk.")
        elif data["state"] == "linked":
            self.note("Your YouTube account is linked. Use the checkbox in the main window to turn account "
                      "access on or off for downloads.")
        elif data["state"] == "expired":
            self.note("Your YouTube session has expired. Renew it to use this account again, or disconnect it.")
        else:
            self.note("No YouTube account linked. You can download public videos without one.")
            self.note("To link your account, you’ll need a YouTube-only Netscape session file "
                      "from your signed-in browser.")
            actions = ttk.Frame(self, style="CardBody.TFrame")
            actions.pack(fill="x", pady=6)
            self.button("Link account", lambda: self.request("account_connect"), actions)
            self.button("Open YouTube", lambda: webbrowser.open("https://www.youtube.com/"), actions)
            self.button("Refresh requests", self.refresh)
            return

        self.note("Optional access for the command line (CLI) and connected apps (MCP)")
        permissions = ttk.Frame(self, style="CardBody.TFrame")
        permissions.pack(fill="x")
        for index, (key, label) in enumerate((
                ("cli", "Allow CLI to use this session"), ("cli_disconnect", "Allow CLI to disconnect"),
                ("mcp", "Allow MCP to use this session"), ("mcp_disconnect", "Allow MCP to disconnect"))):
            var = self.flags[key] = tk.BooleanVar(self, value=False if pending else data.get(key, False))
            ttk.Checkbutton(permissions, variable=var, text=label).grid(row=index // 2, column=index % 2,
                                                                        sticky="w", padx=(0, 8))
        actions = ttk.Frame(self, style="CardBody.TFrame")
        actions.pack(fill="x", pady=6)
        if pending:
            self.button("Choose session & review", self.approve, actions)
            self.button("Reject", self.deny, actions)
        else:
            self.button("Save access", self.permissions, actions)
            self.button("Renew", lambda: self.request("account_renew"), actions)
            self.button("Disconnect", self.disconnect, actions)
        self.button("Refresh requests", self.refresh)

    def note(self, text):
        label = ttk.Label(self, text=text, wraplength=460, style="Muted.TLabel")
        label.pack(fill="x", pady=4)
        label.bind("<Configure>", lambda e: label.configure(wraplength=max(120, e.width - 6)))

    def button(self, text, callback, row=None):
        def run():
            try:
                callback()
            except Exception as exc:
                # The native file path and provider exceptions are never displayed or logged.
                code = getattr(exc, "code", "UNAVAILABLE")
                messagebox.showerror("YouTube", f"Could not complete the request ({code}). "
                                     "Refresh requests or check the session file format.", parent=self)
        ttk.Button(row or self, text=text, command=run, style="Secondary.TButton").pack(
            side="left" if row else "top", anchor="w", padx=(0, 5), pady=2)

    def permissions_dict(self):
        return {key: flag.get() for key, flag in self.flags.items()}

    def request(self, operation):
        self.service.execute(operation, {"profile": self.profile, "account_revision": self.data["account_revision"],
                                         "idempotency_key": uuid.uuid4().hex}, {"channel": "gui"})
        self.refresh()

    def approve(self):
        path = filedialog.askopenfilename(parent=self, title="Choose existing YouTube session")
        if not path:
            return
        flags = self.permissions_dict()
        enabled = ", ".join(k.upper().replace("_", " ") for k, v in flags.items() if v) or "Desktop app only"
        if not messagebox.askyesno("Confirm connection", f"Link or replace the session for "
                                   f"{self.display_name} ({self.profile})?\nIdentity unverified.\n"
                                   f"Access   ·   {enabled}", parent=self, default="no"):
            return
        self.service.approve(self.profile, self.data["request_id"], Path(path), **flags)
        self.approved = True
        self.changed()

    def deny(self):
        self.service.deny(self.profile, self.data["request_id"])
        self.changed()

    def disconnect(self):
        if messagebox.askyesno("Disconnect", f"Disconnect {self.display_name}? Active jobs may be affected.",
                               parent=self, default="no"):
            self.service.execute("account_disconnect", {"profile": self.profile,
                                 "account_revision": self.data["account_revision"]}, {"channel": "gui"})
            self.changed()

    def permissions(self):
        self.service.permissions(self.profile, self.data["account_revision"], **self.permissions_dict())
        self.changed()


def open_approval(profile: str, request_id: str) -> int:
    from .application import Application

    service = Application({"channel": "gui"})
    info = service.profiles.execute("profile", {"name": profile})
    root = tk.Tk()
    from .branding import APP_NAME
    root.title(f"{APP_NAME} · YouTube")
    root.configure(bg=COLORS["bg"])
    configure_styles(root)
    panel = AccountPanel(root, service.accounts, profile, info["display_name"], root.destroy, request_id)
    panel.pack(fill="both", expand=True, padx=12, pady=12)
    root.update_idletasks()
    enable_dark_title_bar(root)
    root.mainloop()
    return 0 if panel.approved else 1
