"""Window-local profile draft. Profile revisions are compared only when saving."""
from __future__ import annotations

import re
import tkinter as tk
import unicodedata
from collections import Counter
from tkinter import messagebox, ttk

from .account_ui import AccountPanel
from .automation_ui import scroll_list, window
from .presets import SUB_LANGS_UI, SUB_LANG_SHORT_LABELS, AUDIO_TRACK_LANGS_UI
from .profile_store import language
from .contracts import AppError
from .desktop_lock import verify_desktop
from .ui_theme import COLORS


LANGUAGES = dict((code, label) for label, code in SUB_LANGS_UI)
LANGUAGES.update(ja="Japanese", ko="Korean", ru="Russian", uk="Ukrainian", ro="Romanian", nl="Dutch",
                 ar="Arabic", pt="Portuguese", **{"pt-BR": "Brazilian Portuguese", "zh-Hant": "Traditional Chinese",
                 "zh-Hans": "Simplified Chinese", "en-GB": "British English", "es-MX": "Mexican Spanish"})
ADD_PROFILE = "+ Add profile…"


def _name_key(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _checked_name(text, names, current=None):
    """Keep existing CLI names intact, even if they predate GUI validation."""
    if current is not None and names.get(current) == text:
        return text
    display = text.strip()
    if not display or not any(c.isprintable() and not c.isspace() for c in display):
        raise AppError("INVALID_REQUEST", "Enter a profile name.")
    if len(display) > 80 or any(unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") for c in text):
        raise AppError("INVALID_REQUEST", "Use up to 80 characters on one line.")
    key = _name_key(display)
    if key == _name_key(ADD_PROFILE):
        raise AppError("INVALID_REQUEST", "Choose a name different from the Add profile command.")
    if any(key == _name_key(label) for name, label in names.items() if name != current):
        raise AppError("INVALID_REQUEST", "A profile with this name already exists. Choose another name.")
    return display


def _profile_id(display, used):
    """Allocate the stable automation name once. Renaming never calls this."""
    plain = unicodedata.normalize("NFKD", display).encode("ascii", "ignore").decode()
    stem = re.sub("[^a-z0-9_]+", "-", plain.lower()).strip("-") or "profile"
    candidate = stem[:48].rstrip("-")
    number = 2
    while candidate in used or candidate in ("default", "desktop"):
        suffix = f"-{number}"
        candidate = stem[:48 - len(suffix)].rstrip("-") + suffix
        number += 1
    return candidate


def _profile_labels(names):
    """Only disambiguate profile names already duplicated by other clients."""
    counts = Counter(_name_key(label) for label in names.values())
    counts[_name_key(ADD_PROFILE)] += 1
    taken = set(counts)
    labels = []
    for name, display in names.items():
        if name != "default" and (not display.strip() or counts[_name_key(display)] > 1):
            display = f"{display}  ·  {name}"
            while _name_key(display) in taken:
                display += " ·"
            taken.add(_name_key(display))
        labels.append(display)
    return labels


def center_dialog(top, size=None):
    """Place a completed transient before its first visible frame, then let Tk manage its size."""
    top.withdraw()
    top.update_idletasks()
    owner = top.master
    width, height = size or (top.winfo_reqwidth(), top.winfo_reqheight())
    if owner.winfo_ismapped():
        x = owner.winfo_rootx() + (owner.winfo_width() - width) // 2
        y = owner.winfo_rooty() + (owner.winfo_height() - height) // 2
        x = max(top.winfo_vrootx(), min(x, top.winfo_vrootx() + top.winfo_vrootwidth() - width))
        y = max(top.winfo_vrooty(), min(y, top.winfo_vrooty() + top.winfo_vrootheight() - height - 48))
    else:
        x = max(0, (top.winfo_screenwidth() - width) // 2)
        y = max(0, (top.winfo_screenheight() - height) // 2)
    dimensions = f"{width}x{height}" if size else ""
    top.geometry(f"{dimensions}+{x}+{y}")
    top.deiconify()


def _settings_content(panel):
    """Keep the settings actions reachable even with large text or a pending account request."""
    viewport = tk.Canvas(panel, bg=COLORS["surface"], highlightthickness=0, width=1, height=1)
    viewport.pack(fill="both", expand=True)
    scroll = ttk.Scrollbar(panel, command=viewport.yview)
    content = ttk.Frame(viewport, style="CardBody.TFrame")
    page = viewport.create_window(0, 0, window=content, anchor="nw")

    def adjust(first, last):
        if float(first) <= 0 and float(last) >= 1:
            if scroll.winfo_manager():
                scroll.pack_forget()
        elif not scroll.winfo_manager():
            scroll.pack(side="right", fill="y", before=viewport)
        scroll.set(first, last)

    def focus(event):
        if not str(event.widget).startswith(str(content) + "."):
            return
        y = event.widget.winfo_rooty() - content.winfo_rooty()
        end = y + event.widget.winfo_height()
        if y < viewport.canvasy(0):
            viewport.yview_moveto(y / content.winfo_height())
        elif end > viewport.canvasy(viewport.winfo_height()):
            viewport.yview_moveto((end - viewport.winfo_height()) / content.winfo_height())

    def wheel(event):
        if str(event.widget).startswith(str(viewport)) and not isinstance(event.widget, tk.Listbox):
            viewport.yview_scroll(-int(event.delta / 120), "units")

    viewport.configure(yscrollcommand=adjust)
    viewport.bind("<Configure>", lambda e: viewport.itemconfigure(page, width=e.width))
    content.bind("<Configure>", lambda _: viewport.configure(scrollregion=viewport.bbox(page)))
    panel.winfo_toplevel().bind("<FocusIn>", focus, add="+")
    panel.winfo_toplevel().bind("<MouseWheel>", wheel, add="+")
    return content


class Profiles:
    def init_profiles(self):
        self.revision = None
        self.profile_ids = []
        self.profile_names = {}
        self.profile = "default"
        self.store = self.service.profiles
        self.display_name = tk.StringVar(self)
        self.extra_languages = []
        self._unlisted_languages = {}
        self._language_vars = dict(self.sub_lang_vars)
        self.saved = None
        self.profile_blocked = False
        self.account_revision = None
        self._profile_instance = None
        self._desktop_lock = None
        self.load_profile("default")

    def list_data(self, operation, field, **args):
        rows = []
        while True:
            data = self.store.execute(operation, args)
            rows.extend(data[field])
            if not data.get("next_cursor"):
                return rows
            args["cursor"] = data["next_cursor"]

    def load_profile(self, name):
        try:
            data = self.store.execute("profile", {"name": name})
            choices = self.list_data("profiles", "profiles")
            extra = self.list_data("languages", "extra_languages", profile=name)
            settings, instance = self.store.resolve_gui(name)
            lock = self.service.accounts.desktop_lock(name, instance)
            if lock and (self._profile_instance, self._desktop_lock) != (instance, lock):
                try:
                    verify_desktop(self.grab_current() or self)
                except AppError as exc:
                    self._set_status("warning", "Profile locked", exc.message)
                    return False
                if self.service.accounts.desktop_lock(name, instance) != lock:
                    raise AppError("CONFLICT", "The profile lock changed. Please select the profile again.")
            if self.store.read()[1] != data["revision"]:
                raise AppError("CONFLICT", "Profile changed during loading.")
        except Exception as exc:
            self.profile_blocked = True
            self.forget_private()
            self._set_status("error", "Profile unavailable", str(exc))
            self._log("Profile unavailable. Reload in Settings. " + str(exc))
            return False
        self.profile_blocked = False
        self.profile_names = {p["name"]: p["display_name"] for p in choices}
        self.profile_choices = _profile_labels(self.profile_names)
        self.profile_ids = list(self.profile_names)
        self.profile_box.configure(values=[*self.profile_choices, ADD_PROFILE])
        self.profile_box.current(self.profile_ids.index(name))
        self.forget_private()
        profile_changed = self.profile != name
        if self._desktop_lock and self._profile_instance != instance:
            self.txt_urls.delete("1.0", "end")
            self.txt_urls.edit_reset()
        self.profile = name
        self._profile_instance = instance
        self._desktop_lock = lock
        self.revision = data["revision"]
        self.display_name.set("default" if name == "default" else data["display_name"])
        self.extra_languages = list(extra)
        # CLI/MCP selectors may use languages without saving a shortcut. Keep
        # those selections editable without modifying the profile's shortcut list.
        subtitles = settings.get("subtitles") or data["remembered_subtitles"]
        audio = settings.get("audio_languages") or [settings.get("audio_lang", "default")]
        listed = set(extra) | set(SUB_LANG_SHORT_LABELS) | {"default", "original"}
        self._unlisted_languages = dict.fromkeys(c for c in [*audio, *subtitles] if c not in listed)
        self.sync_languages(subtitles)
        self.load_media(settings, data["remembered_subtitles"])
        self.saved = self.snapshot()
        self.reload_identity(profile_changed=profile_changed)
        return True

    def sync_languages(self, subtitle_order=None):
        extra = [*self.extra_languages, *self._unlisted_languages]
        choices = dict(AUDIO_TRACK_LANGS_UI)
        choices["Original"] = "original"
        choices.update({f"{LANGUAGES.get(code, code)}  ·  {code}": code for code in extra})
        self.audio_choices = choices
        self.cmb_audio_track.configure(values=list(choices))
        available = dict.fromkeys([*SUB_LANG_SHORT_LABELS, *extra])
        order = self.sub_lang_vars if subtitle_order is None else subtitle_order
        codes = dict.fromkeys([*(c for c in order if c in available), *available])
        # A trace lives until the window closes. Reuse it across profile
        # switches, clearing a removed choice if the shortcut is added again.
        for code in codes:
            if code not in self._language_vars:
                var = self._language_vars[code] = tk.BooleanVar(self)
                self.watch_value(self, var, self.subtitles_changed)
            elif code not in self.sub_lang_vars and self._language_vars[code].get():
                self._language_vars[code].set(False)
        self.sub_lang_vars = {code: self._language_vars[code] for code in codes}

    def reload_identity(self, *, profile_changed=False):
        # Saving media preferences reloads the same profile. An explicit guest
        # choice stays in effect until switching profiles or toggling it back.
        keep_guest = not profile_changed and self.account_revision is not None and not self.use_account.get()
        self.account_revision = None
        self.youtube_browser = "Automatic"
        self.channel_revision = None
        self.private_originals = False
        if self.profile != "default":
            try:
                status = self.service.accounts.details(self.profile)
                self.youtube_browser = status.get("browser", "Automatic")
                if status.get("google_channel"):
                    self.channel_revision = status.get("google_revision")
                if status["can_use"]:
                    self.account_revision = status["account_revision"]
                    self.private_originals = status.get("session_method") == "original"
            except Exception:
                self._log("Protected storage unavailable · using guest access.")
        self.use_account.set(bool(self.account_revision) and not keep_guest)
        if self.account_revision:
            self.account_button.grid()
        else:
            self.account_button.grid_remove()
        self.account_button.configure(state="normal" if self.account_revision else "disabled",
                                      text="Private originals" if self.private_originals else "Use YouTube account")
        self.show_channel_access(self.channel_revision)
        self.toggle_account()

    def show_channel_access(self, revision):
        self.cancel_upload_check()
        self.channel_revision = revision
        if self.channel_revision and not self.account_revision:
            self.channel_hint.grid()
        else:
            self.channel_hint.grid_remove()
        self._show_draft()

    def toggle_account(self):
        self.forget_private()
        self.identity.set("Linked YouTube" if self.use_account.get() else "Guest")

    def snapshot(self):
        return (self.display_name.get(), tuple(self.extra_languages), self.var_out.get(),
                self.var_after.get(), self.var_mode.get(), self.var_bitrate.get(), self.var_quality.get(),
                self.var_audio_track.get(), self.var_audio_label.get(), self.var_subs.get(), self.var_open_folder.get(),
                tuple(code for code, checked in self.sub_lang_vars.items() if checked.get()),
                tuple(self.media_options.items()))

    def confirm_edits(self, parent=None, on_error=None):
        if self.saved is None or self.snapshot() == self.saved:
            return True
        action = messagebox.askyesnocancel("Unsaved settings", f"Save changes to “{self.profile_names[self.profile]}”?\n"
                                            "No discards edits. Cancel returns to editing.", parent=parent or self)
        if action is None:
            return False
        return self._save_config_from_ui(on_error=on_error) if action else True

    def profile_busy(self):
        return bool(self.upload_check) or self.updating or (self.downloading and self.own_job and not self.job)

    def pick_profile(self, event=None):
        index = self.profile_box.current()
        if not self.profile_ids:
            self.profile_box.set("")
            return
        self.profile_box.current(self.profile_ids.index(self.profile))
        if index == len(self.profile_ids):
            self.add_profile_dialog()
        elif 0 <= index < len(self.profile_ids) and not self.profile_busy() and self.confirm_edits():
            self.load_profile(self.profile_ids[index])

    def add_profile_dialog(self, *, parent=None, copy=False, on_error=None):
        if self.profile_busy():
            return
        if self.profile_blocked:
            self._set_status("error", "Profile unavailable", "Reload the default profile in Settings.")
            return
        if not self.confirm_edits(parent, on_error):
            return
        source = self.profile
        names = self.profile_names

        def create(text, revision):
            display = _checked_name(text, names)
            name = _profile_id(display, names)
            args = {"name": name, "display_name": display, "revision": revision}
            if copy:
                args["copy_from"] = source
            self.store.execute("create_profile", args)
            return name

        if copy:
            return self._profile_prompt(parent, "Copy profile",
                                        f"Copy the media settings and languages of “{names[source]}”. "
                                        "The copy starts without a YouTube account.",
                                        "Create copy", create, "Profile copied")
        return self._profile_prompt(parent, "Add profile",
                                    "Keep your media settings and languages together. "
                                    "You can link a YouTube account later in Settings.",
                                    "Create profile", create, "Profile created")

    def _delete_profile_dialog(self, parent):
        name = self.profile
        if name == "default" or self.profile_busy() or self.profile_blocked:
            return
        display = self.profile_choices[self.profile_ids.index(name)]
        selected = self._profile_instance, self._desktop_lock

        def delete(_, revision):
            if selected != (self._profile_instance, self._desktop_lock):
                raise AppError("CONFLICT")
            self.store.execute("delete_profile", {"name": name, "revision": revision}, confirmed_gui=selected)
            return "default"

        return self._profile_prompt(parent, "Delete profile",
                                    f"Delete “{display}” from this PC?\n\n"
                                    "This removes its settings, saved connections and permissions. "
                                    "Your downloads and YouTube account are kept.",
                                    "Delete profile", delete, "Profile deleted", confirm_only=True)

    def _profile_prompt(self, parent, heading, hint, action, commit, success, *, confirm_only=False):
        owner = parent or self
        revision, source = self.revision, self.profile
        top = window(owner, heading, "")
        body = ttk.Frame(top, style="CardBody.TFrame", padding=20)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=heading, style="SectionTitle.TLabel").pack(anchor="w")
        value = tk.StringVar(top)
        entry = None if confirm_only else ttk.Entry(body, width=60, textvariable=value)
        wrap = round(390 * max(1, top.winfo_fpixels("1i") / 96)) if confirm_only else entry.winfo_reqwidth() - 6
        ttk.Label(body, text=hint, style="Muted.TLabel", wraplength=wrap).pack(anchor="w", pady=(5, 16))
        if entry is not None:
            ttk.Label(body, text="Profile name").pack(anchor="w", pady=(0, 5))
            entry.pack(fill="x")
        error = ttk.Label(body, foreground=COLORS["danger_text"], wraplength=wrap)
        error.pack(anchor="w", pady=(4, 8))
        self.watch_value(top, value, lambda *_: error.configure(text=""))
        actions = ttk.Frame(body, style="CardBody.TFrame")
        actions.pack(fill="x")

        def close(event=None):
            top.destroy()
            if parent is not None and parent.winfo_exists():
                parent.grab_set()
                parent.focus_set()
            else:
                self.profile_box.focus_set()
            return "break"

        def submit(event=None):
            try:
                if self.profile_busy():
                    raise AppError("TOOLS_BUSY", "Wait until the app is ready, then try again.")
                if self.profile_blocked or (revision, source) != (self.revision, self.profile):
                    raise AppError("CONFLICT")
                name = commit(value.get(), revision)
            except (AppError, OSError) as exc:
                if isinstance(exc, OSError) or exc.code == "OUTPUT_ERROR":
                    message = "Could not save your changes. Check the folder permissions."
                elif exc.code == "CONFLICT":
                    message = "Profiles changed. Close this dialog and reload in Settings."
                else:
                    message = str(exc)
                error.configure(text=message)
                if entry is not None:
                    entry.focus_set()
                    entry.selection_range(0, "end")
                else:
                    cancel.focus_set()
                return "break"
            next_tab = getattr(parent, "settings_tab", "Profiles")
            top.destroy()
            if parent is not None:
                parent.destroy()
            if self.load_profile(name):
                self._set_status("success", success, self.display_name.get())
                if parent is not None:
                    self.settings_window(next_tab)
            return "break"

        primary = ttk.Button(actions, text=action, command=submit, style="Primary.TButton")
        primary.pack(side="right")
        cancel = ttk.Button(actions, text="Cancel", command=close, style="Secondary.TButton")
        cancel.pack(side="right", padx=(0, 8))
        for widget in ((primary,) if confirm_only else (entry, primary)):
            widget.bind("<Return>", submit)
            widget.bind("<KP_Enter>", submit)
        cancel.bind("<Return>", close)
        cancel.bind("<KP_Enter>", close)
        top.protocol("WM_DELETE_WINDOW", close)
        top.bind("<Escape>", close)
        top.resizable(False, False)
        center_dialog(top)
        top.grab_set()
        (cancel if confirm_only else entry).focus_set()
        return top

    def _save_config_from_ui(self, *, on_error=None):
        try:
            display = _checked_name(self.display_name.get(), self.profile_names, self.profile)
            values = self.media_values()
            # resolve() also includes the operation's profile and transient controls.
            from .contracts import resource
            schema = resource("profiles.schema.json")
            fields = schema["properties"]["settings"]["properties"]
            values = {k: v for k, v in values.items() if k in fields}
            values["open_folder_after"] = self.var_open_folder.get()
            if "all_subtitles" in values:
                values.pop("subtitles", None)
            remembered = [code for code, value in self.sub_lang_vars.items() if value.get()]
            self.store.save_gui(self.profile, self.revision, values, self.extra_languages, remembered,
                                None if self.profile == "default" else display)
        except Exception as exc:
            message = str(exc)
            if isinstance(exc, AppError) and exc.code == "CONFLICT":
                message = "Settings changed elsewhere. Reload before saving."
            self._set_status("error", "Not saved", message)
            self._log(f"Could not save settings. Your edits are still available. {message}")
            if on_error:
                on_error(message)
            return False
        if not self.load_profile(self.profile):
            return False
        self._set_status("success", "Saved", self.display_name.get())
        return True

    def settings_window(self, tab="Profiles", *, download_access=False):
        if self.upload_check:
            self._log("Finish or cancel the Chrome action before switching profiles.")
            return
        if self.updating:
            self._set_status("running", "Updating", "Wait for the update before changing settings.")
            return
        if self.downloading and self.own_job and not self.job:
            self._set_status("running", "Submitting", "Wait for the job ID before switching profiles.")
            return
        scale = max(1, self.winfo_fpixels("1i") / 96)
        width = min(round(840 * scale), self.winfo_screenwidth() - 48)
        height = min(round(610 * scale), self.winfo_screenheight() - 90)
        top = window(self, "Settings", f"{width}x{height}")
        top.minsize(min(width, round(740 * scale)), min(height, 510))
        if self.profile_blocked:
            ttk.Button(top, text="Reload default profile",
                       command=lambda: self.load_profile("default") and top.destroy()).pack(pady=25)
            center_dialog(top, (width, height))
            top.grab_set()
            return top
        body = ttk.Frame(top, style="CardBody.TFrame", padding=14)
        body.pack(fill="both", expand=True, padx=10, pady=10)
        left = ttk.Frame(body, style="CardBody.TFrame")
        left.pack(side="left", fill="y", padx=(0, 18))
        ttk.Label(left, text="Search profiles", style="SectionTitle.TLabel").pack(anchor="w", pady=6)
        query = tk.StringVar(top)
        ttk.Entry(left, textvariable=query, width=23).pack(fill="x")
        box = scroll_list(left)
        box.configure(width=22)
        panel = ttk.Frame(body, style="CardBody.TFrame")
        panel.pack(fill="both", expand=True)
        account = None

        def explain(message):
            error.configure(text=message)

        def save_access():
            if account is None or not account.has_edits():
                return True
            try:
                pending = account.data.get("request_state") == "pending"
                if not account.save_edits():
                    return False
            except Exception:
                message = "YouTube choices were not saved. Check the request and reload before trying again."
                explain(message)
                self._set_status("error", "Access not saved", message)
                return False
            if pending and account.data.get("request_state") == "pending":
                self._set_status("success", "Choices saved", "Return to YouTube to finish linking this profile.")
            else:
                self._set_status("success", "YouTube settings saved", self.profile_names[self.profile])
            return True

        def confirm_access():
            if account is None or not account.has_edits():
                return True
            decision = messagebox.askyesnocancel("YouTube access", "Save changes to YouTube access?",
                                                 parent=top, default="cancel")
            return decision is not None and (not decision or save_access())

        def close():
            if self.profile_blocked or (confirm_access() and self.confirm_edits(top, explain)):
                if not self.profile_blocked and self.snapshot() != self.saved:
                    self.load_profile(self.profile)
                top.destroy()

        def guarded(action):
            def run():
                try:
                    action()
                except Exception as exc:
                    messagebox.showerror("Settings", str(exc), parent=top)
            return run

        def switch(name, page=None):
            page = page or top.settings_tab
            if self.load_profile(name):
                top.destroy()
                self.settings_window(page)
            else:
                filter_list()
                explain("Profile unavailable or locked. Complete Windows Hello and try again.")

        def toggle_lock():
            try:
                verify_desktop(top)
                self._desktop_lock = self.service.accounts.set_desktop_lock(
                    self.profile, self._profile_instance, self._desktop_lock)
            except AppError as exc:
                explain(exc.message)
                return
            explain("")
            show("Profiles")

        visible = []

        def select(event=None):
            if not box.curselection():
                return
            name = visible[box.curselection()[0]]
            if name != self.profile and confirm_access() and self.confirm_edits(top, explain):
                switch(name)
            else:
                filter_list()

        def filter_list(*_):
            visible.clear()
            box.delete(0, "end")
            for idx, label in enumerate(self.profile_choices):
                if query.get().casefold() in label.casefold():
                    visible.append(self.profile_ids[idx])
                    box.insert("end", label)
                    if self.profile_ids[idx] == self.profile:
                        box.selection_set("end")
                        box.see("end")

        self.watch_value(top, query, filter_list)
        box.bind("<ButtonRelease-1>", select)
        box.bind("<Return>", select)

        def create(copy=False):
            if not confirm_access():
                return
            self.add_profile_dialog(parent=top, copy=copy, on_error=explain)
            heading.configure(text=self.profile_box.get())
            filter_list()

        ttk.Button(left, text="+ Add profile", command=guarded(create),
                   style="Secondary.TButton").pack(fill="x")
        ttk.Button(left, text="Copy profile", command=guarded(lambda: create(True))).pack(fill="x", pady=5)
        heading = ttk.Label(panel, text=self.profile_box.get(), wraplength=round(465 * scale),
                            style="SectionTitle.TLabel")
        heading.pack(anchor="w")
        nav = ttk.Frame(panel, style="CardBody.TFrame")
        nav.pack(fill="x", pady=10)
        actions = ttk.Frame(panel, style="CardBody.TFrame")
        actions.pack(fill="x", side="bottom", pady=6)
        error = ttk.Label(panel, foreground=COLORS["danger_text"], wraplength=460)
        error.pack(fill="x", side="bottom")
        self.watch_value(top, self.display_name, lambda *_: explain(""))
        content = _settings_content(panel)

        def save():
            if account is not None and account.connecting():
                explain("Wait for the channel check or choose Cancel first.")
                return
            # A change in the YouTube tab does not require rewriting unrelated
            # media preferences. Preserve drafts when either operation fails.
            only_access = account is not None and account.has_edits() and self.snapshot() == self.saved
            if (only_access or self._save_config_from_ui(on_error=explain)) and save_access():
                top.destroy()

        ttk.Button(actions, text="Reload", width=0, command=lambda: confirm_access() and self.confirm_edits(top, explain)
                   and switch(self.profile)).pack(side="left")
        ttk.Button(actions, text="Delete profile", width=0, state="disabled" if self.profile == "default" else "normal",
                   command=guarded(lambda: self._delete_profile_dialog(top))).pack(side="left", padx=6)
        ttk.Button(actions, text="Save", width=0, style="Primary.TButton", command=save).pack(side="right")
        ttk.Button(actions, text="Discard", width=0, command=lambda: switch(self.profile)).pack(side="right", padx=6)

        def show(name):
            nonlocal account
            if account is not None and account.connecting() and name != "YouTube":
                account.channel_panel.cancel()
            top.settings_tab = name
            content.master.yview_moveto(0)
            for widget in content.winfo_children():
                if widget is account:
                    widget.pack_forget()
                else:
                    widget.destroy()
            for item in nav.winfo_children():
                item.configure(style="Primary.TButton" if item.cget("text") == name else "Secondary.TButton")
            if name == "Profiles":
                ttk.Label(content, text="Profile name").pack(anchor="w")
                ttk.Entry(content, textvariable=self.display_name,
                          state="readonly" if self.profile == "default" else "normal").pack(fill="x", pady=8)
                hint = ("New windows open with this profile. Add a profile to give it your own name "
                        "or link a YouTube account." if self.profile == "default" else
                        "This profile remembers your media settings and languages. "
                        "Linking an account in the YouTube tab is optional.")
                ttk.Label(content, text=hint, wraplength=round(420 * scale),
                          style="Muted.TLabel").pack(anchor="w", pady=(2, 14))
                ttk.Button(content, text="Edit media settings", command=lambda: confirm_access() and top.destroy(),
                           style="Secondary.TButton").pack(anchor="w")
                if self.profile != "default":
                    from .windows_hello import supported_os
                    hello_available = supported_os()
                    ttk.Label(content, text="Windows Hello", style="SectionTitle.TLabel").pack(
                        anchor="w", pady=(16, 2))
                    hint = ("Require Windows verification when opening this desktop profile. "
                            "CLI and MCP access is managed separately on the YouTube tab. "
                            "Leaving a locked profile clears its pasted links." if hello_available else
                            "Profile locking requires Windows 11 or later. You can still link a YouTube "
                            "account on the YouTube tab.")
                    ttk.Label(content, text=hint,
                              wraplength=round(420 * scale), style="Muted.TLabel").pack(anchor="w", pady=4)
                    row = ttk.Frame(content, style="CardBody.TFrame")
                    row.pack(anchor="w")
                    ttk.Button(row, text="Turn off Windows Hello" if self._desktop_lock else "Enable Windows Hello",
                               state="normal" if hello_available else "disabled",
                               command=toggle_lock, style="Secondary.TButton").pack(side="left")
                    if self._desktop_lock:
                        ttk.Button(row, text="Lock now", command=lambda: confirm_access() and
                                   self.confirm_edits(top, explain) and switch("default"),
                                   style="Secondary.TButton").pack(side="left", padx=6)
                ttk.Label(content, text=f"Automation ID (CLI and MCP)   ·   {self.profile}",
                          wraplength=round(420 * scale), style="Muted.TLabel").pack(anchor="w", pady=(18, 0))
            elif name == "Languages":
                self.languages_panel(content)
            elif name == "YouTube":
                def changed():
                    self.reload_identity()
                    account.refresh()
                if account is None:
                    account = AccountPanel(content, self.service.accounts, self.profile,
                                           self.profile_names[self.profile], changed)
                    if download_access and self.profile != "default" and hasattr(account, "advanced_button"):
                        account.show_advanced()
                elif not account.has_edits():
                    account.refresh()
                account.pack(fill="both", expand=True)
            else:
                ttk.Label(content, textvariable=self.var_tool_status, style="Muted.TLabel").pack(anchor="w")
                ttk.Button(content, text="Check versions & review changes", command=lambda: confirm_access() and (
                    top.destroy(), self._start_update_tools())).pack(anchor="w", pady=16)
                ttk.Label(content, text="Verified updates need exclusive access. Busy tools stay in place. "
                          "The activity log shows component and rollback results.", style="Muted.TLabel",
                          wraplength=410).pack(anchor="w")

        for name in ("Profiles", "Languages", "YouTube", "Tools"):
            ttk.Button(nav, text=name, width=0,
                       command=guarded(lambda name=name: show(name))).pack(side="left", padx=(0, 4))
        filter_list()
        show(tab)
        top.protocol("WM_DELETE_WINDOW", close)
        top.bind("<Escape>", lambda _: close())
        top.bind("<Control-s>", lambda _: save())
        center_dialog(top, (width, height))
        top.grab_set()
        return top

    def languages_panel(self, parent):

        ttk.Label(parent, text="Pinned  ·  " + "   ".join(SUB_LANG_SHORT_LABELS[c] for _, c in SUB_LANGS_UI),
                  style="SectionTitle.TLabel").pack(anchor="w")
        ttk.Label(parent, text="Search by name or enter a language tag. Adding a shortcut selects no tracks.",
                  style="Muted.TLabel").pack(anchor="w", pady=6)
        query = tk.StringVar(parent)
        entry = ttk.Entry(parent, textvariable=query)
        entry.pack(fill="x")
        box = scroll_list(parent)
        keys = []

        def refresh(*_):
            keys.clear()
            box.delete(0, "end")
            for key in dict.fromkeys([*self.extra_languages, *LANGUAGES]):
                text = f"{key}   ·   {LANGUAGES.get(key, 'Custom')}"
                if query.get().casefold() in text.casefold():
                    keys.append(key)
                    status = "Pinned" if key in SUB_LANG_SHORT_LABELS else "Saved" if key in self.extra_languages else "+"
                    box.insert("end", f" {status}   {text}")

        def edit(remove=False):
            code = keys[box.curselection()[0]] if box.curselection() else query.get().strip()
            if code in SUB_LANG_SHORT_LABELS:
                messagebox.showinfo("Pinned", "Built-in languages stay available.", parent=parent)
                return
            if remove:
                if code not in self.extra_languages:
                    return
                if code in self.media_options.get("audio_languages", []) or code == self.audio_choices.get(self.var_audio_track.get()):
                    messagebox.showwarning("In use", "Remove this audio preference in Setup first.", parent=parent)
                    return
                if self.sub_lang_vars[code].get():
                    if self.var_subs.get():
                        messagebox.showwarning("In use", "Deselect the subtitle language first.", parent=parent)
                        return
                    if not messagebox.askyesno("Remembered subtitles", f"Forget the disabled selection for {code}?",
                                               parent=parent, default="no"):
                        return
                self.extra_languages.remove(code)
            else:
                try:
                    code = language(code)
                except AppError:
                    messagebox.showerror("Invalid code", "Enter a language tag such as ja or pt-BR.", parent=parent)
                    return
                if code in SUB_LANG_SHORT_LABELS or code in self.extra_languages:
                    messagebox.showinfo("Already available", code, parent=parent)
                    return
                self._unlisted_languages.pop(code, None)
                self.extra_languages.append(code)
            self.sync_languages()
            query.set("")

        self.watch_value(entry, query, refresh)
        entry.bind("<Return>", lambda _: edit())
        ttk.Button(parent, text="Add", command=edit).pack(side="left")
        ttk.Button(parent, text="Remove", command=lambda: edit(True)).pack(side="left", padx=8)
        refresh()
