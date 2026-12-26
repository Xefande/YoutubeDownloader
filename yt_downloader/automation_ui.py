"""Job control and non-blocking application calls for the desktop."""
from __future__ import annotations

import json
import queue
import sys
import threading
import time
import tkinter as tk
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from tkinter import messagebox, ttk

from .platforms import open_folder
from .contracts import (AGE_CHECK_URL, CONTENT_CONFIRMATION_MESSAGE, AppError, needs_age_check,
                        private_denial, source)
from .ui_theme import COLORS, enable_dark_title_bar


def powershell(argv):
    """Quote every argument as a literal, including executable names with spaces."""
    return "& " + " ".join("'" + str(value).replace("'", "''") + "'" for value in argv)


def describe(result):
    error = result.get("error") or {}
    if error:
        return " · ".join(str(error[k]) for k in ("code", "message", "action") if error.get(k))
    summary = result.get("summary") or {}
    return "  ·  ".join(f"{key}: {value}" for key, value in summary.items() if value) or result["status"]


def _subtitle_notice(item):
    missing = item.get("missing_outputs") or []
    if (item["status"] != "partial" or not item.get("file_path") or not item.get("has_video")
            or (item.get("error") or {}).get("code") != "PARTIAL" or not missing
            or any(output.get("kind") != "subtitle" or output.get("reason") != "FORMAT_UNAVAILABLE"
                   for output in missing)):
        return ""
    languages = list(dict.fromkeys(output.get("language") for output in missing))
    if languages == ["en"]:
        return "English subtitles unavailable"
    if not all(languages):
        return "Subtitles unavailable"
    return "Missing subtitles: " + ", ".join(languages)


def plan_lines(item):
    """Render the checked result. Do not infer formats or sizes from the requested settings."""
    plan = item.get("plan") or {}
    title = f"Link {item.get('input_index', item.get('index', 0)) + 1}"
    if item.get("status") != "planned":
        error = item.get("error") or {}
        reason = " ".join(error[k] for k in ("message", "action") if error.get(k))
        if not reason and item.get("status") == "skipped":
            reason = "Skipped by the upload date filter."
        yield f"{title}  ·  {reason or item.get('status', 'Unavailable')}", "attention"
        return
    requested, selected = item.get("requested_quality"), item.get("selected_quality")
    parts = [title]
    if selected:
        parts.append(f"{requested} requested → {selected} available" if requested not in (None, "best", selected)
                     else f"{selected} available")
    if plan.get("estimated_bytes"):
        parts.append(f"Approx. {plan['estimated_bytes'] / 1048576:.1f} MiB of source data")
    yield "  ·  ".join(parts), "plan"
    for output in plan.get("outputs", []):
        labels = []
        for prefix, label in (("v_", "video"), ("a_", "audio"), ("s_", "subtitle")):
            count = sum(ref.startswith(prefix) for ref in output["track_ids"])
            if count:
                labels.append(label if count == 1 else f"{count} {label} tracks")
        kind = " + ".join(labels) if labels else output["kind"]
        yield f"       {output['extension'].upper()}   ·   {kind}", ""
    for warning in dict.fromkeys([*item.get("warnings", []), *plan.get("missing", [])]):
        if warning.startswith("Multiple audio candidates. Selected "):
            yield "       Audio selected automatically. Use Scan tracks to choose another.", ""
            continue
        yield f"       {warning}", "attention"


def progress_detail(progress, total_items):
    phase = progress.get("phase", "")
    descriptions = {"validating": "Checking settings…", "probing": "Finding available tracks…",
                    "planning": "Choosing formats…", "fetching": "Connecting to media…",
                    "converting": "Preparing media…", "verifying": "Checking the file…",
                    "publishing": "Writing the final file…"}
    parts = []
    index = progress.get("index")
    if index is not None and total_items and total_items > 1:
        parts.append(f"Item {index+1} of {total_items}")
    done, total = progress.get("downloaded_bytes"), progress.get("total_bytes")
    percent = None
    if done is None:
        if phase in descriptions:
            parts.append(descriptions[phase])
    else:
        if total and total > 0:
            percent = min(100.0, 100.0 * done / total)
            parts.append(f"{int(percent)}%")

        def size(n):
            return f"{n / 1048576:.1f} MiB" if n >= 1048576 else f"{n:,} bytes"

        parts.append(f"{size(done)} / {size(total)}" if total else size(done))
    return " · ".join(parts), percent


def run_operation(service, operation, args, mailbox, callback):
    try:
        result = service.execute(operation, args)
    except Exception:
        result = {"status": "failed", "error": {"message": "Service unavailable. Check your local settings."}}
    mailbox.put((callback, result))


def window(owner, title, size):
    top = tk.Toplevel(owner, bg=COLORS["bg"])
    if float(owner.attributes("-alpha")) == 0:
        top.attributes("-alpha", 0)
    top.title(title)
    top.transient(owner)
    top.geometry(size)
    top.bind("<Escape>", lambda _: top.destroy())
    enable_dark_title_bar(top)
    top.bind("<Map>", lambda e: enable_dark_title_bar(top) if e.widget is top else None, add="+")
    return top


def scroll_list(parent, height=8):
    frame = ttk.Frame(parent, style="CardBody.TFrame")
    frame.pack(fill="both", expand=True, pady=6)
    box = tk.Listbox(frame, bg=COLORS["bg"], fg=COLORS["text"], selectbackground=COLORS["selection"],
                     selectforeground=COLORS["text"], relief="flat", height=height, exportselection=False,
                     highlightbackground=COLORS["border"], highlightcolor=COLORS["primary"],
                     activestyle="underline", font=("Segoe UI", 10))
    scroll = ttk.Scrollbar(frame, command=box.yview)
    box.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    box.pack(fill="both", expand=True)
    return box


@dataclass(frozen=True, repr=False)
class _AgeRequest:
    """Local identity of one desktop submission. Contains no proof of age."""
    epoch: int
    profile: str
    instance: str
    lock: str | None
    revision: str | None
    urls: tuple[str, ...]

    def all_denied(self, items, error):
        if not items:
            return len(self.urls) == 1 and needs_age_check(error)
        return (len(items) == len(self.urls)
                and {item.get("index") for item in items} == set(range(len(self.urls)))
                and all(item.get("status") == "failed" and needs_age_check(item.get("error"))
                        and not item.get("file_path") for item in items))


class Automation:
    channel_revision = None
    upload_check = None
    _requested_video = None
    _studio_offer = None
    _viewer_offer = None
    _age_request = None
    _age_retry = False
    _original_request = None
    private_originals = False

    def clear_retry_choices(self):
        self._original_request = None
        self._viewer_offer = self._studio_offer = self._requested_video = None
        self._age_request = None
        self._age_retry = False

    def age_request_current(self, request):
        return bool(request and self._age_request is request and not self._is_destroying
                    and not self.downloading and not self.updating and not self.profile_blocked
                    and request.epoch == self.view_epoch
                    and request.profile == self.profile and request.instance == self._profile_instance
                    and request.lock == self._desktop_lock and request.revision == self.account_revision
                    and request.urls == tuple(self._get_urls()))

    def prepare_age_retry(self):
        """Check the current approval on Retry, including one saved in another window."""
        request = self._age_request
        if not self.age_request_current(request):
            self._set_status("warning", "Request changed", "Check the profile and links before retrying.")
            return False
        try:
            revision = self.service.accounts.viewer_revision(
                request.profile, request.instance, request.lock, previous=request.revision)
        except AppError as exc:
            if exc.code == "AUTH_REQUIRED":
                self._set_status("warning", "Download access needed",
                                 "Google sign-in alone cannot save videos. Check Settings → YouTube → Download access.")
                self._log("No approved download session for this profile. No guest request was sent.")
            elif exc.code == "TIMEOUT":
                self._set_status("warning", "Settings busy", "Wait a moment and retry.")
            else:
                self._set_status("warning", "Access changed", "Reopen the profile and check download access.")
            return False
        # A local approval may have completed while Chrome was open. Bind
        # the worker to that exact revision. It still checks YouTube's answer.
        if not self.use_account.get():
            self.account_revision = revision
            self.use_account.set(True)
            self.account_button.configure(state="normal")
            self.account_button.grid()
            self.channel_hint.grid_remove()
            self.toggle_account()
        return True

    def viewer_choice(self):
        """Bind the whole denied request to the same personal profile and its approval."""
        offer = self._viewer_offer
        return bool(offer and self.age_request_current(offer) and offer.revision
                    and not self.var_dry.get() and not self.use_account.get())

    def download_as_viewer(self):
        if not self.viewer_choice():
            return
        # This is the user's explicit choice to enable the same account checkbox.
        # The worker requires this revision and cannot silently fall back to guest.
        self.use_account.set(True)
        self.toggle_account()
        self._start_download()

    def open_download_access(self):
        if self.btn_verify_age.winfo_manager() and self.profile != "default":
            self.settings_window("YouTube", download_access=True)
        else:
            self.settings_window("YouTube")

    def studio_choice(self):
        """Only offer the browser action for the exact link the user just tried."""
        video = self._studio_offer
        return bool(video and not self.downloading and not self.updating
                    and not self.profile_blocked and self.profile != "default"
                    and self.var_mode.get() == "video" and not self.var_dry.get()
                    and video == self.watch_target(self._get_urls()))

    def save_own_video(self):
        if self.studio_choice():
            self.open_studio()

    @staticmethod
    def watch_target(urls):
        if len(urls) != 1:
            return None
        try:
            return source(urls[0])[1]
        except AppError:
            return None

    def watch_video(self):
        target = self.watch_target(self._get_urls())
        if not target:
            return
        from .browser_ui import launch

        def done(success):
            self.btn_watch.state(["!disabled"])
            if not success:
                self._log("Could not confirm the browser or profile. Activate a regular browser window and retry.")

        self.btn_watch.state(["disabled"])
        launch(self, target, getattr(self, "youtube_browser", "Automatic"), done)

    def open_studio(self):
        from .browser_ui import launch
        if self.profile_blocked or self.upload_check or self.downloading or self.updating:
            return
        urls = self._get_urls()
        video = self.watch_target(urls)
        if urls and not video:
            self._log("Paste one video link to download your upload.")
            return
        if not video or self.profile == "default":
            # Never operate a signed-in browser for the guest profile.
            target = "studio:" + source(video)[0] if video else "studio"
            launch(self, target, self.youtube_browser, lambda ok: self._log(
                "Select a personal profile to download your own upload with Chrome." if ok else
                "Could not open YouTube Studio."))
            return
        self.browser_download(video)

    def open_offline(self):
        video = self.watch_target(self._get_urls())
        if video and not (self.profile_blocked or self.upload_check or self.downloading or self.updating):
            self.browser_download(video, offline=True)

    def browser_download(self, video, *, offline=False):
        from .consent import Consent
        from . import studio_download, youtube_offline
        epoch = self.view_epoch
        self.clear_retry_choices()
        revision = self.channel_revision
        token = self.upload_check = Consent(None)
        folder, dry_run = self.var_out.get().strip(), self.var_dry.get()
        show_folder = self.var_open_folder.get()
        accounts, mailbox, windows = self.service.accounts, self.mailbox, self.browser_windows
        profile, instance, lock = self.profile, self._profile_instance, self._desktop_lock
        self.cancel_event.clear()
        self.downloading, self.own_job, self.job = True, False, None
        self.checking_download = False
        self.results.clear()
        self.has_current_plan = False
        self._set_busy(True, refresh_status=False)
        self.btn_studio.pack_forget()
        self.btn_offline.pack_forget()
        self.btn_verify_age.pack_forget()
        self.btn_access.pack_forget()
        self.progress.show_transfer(None)
        name = "YouTube offline" if offline else "Studio"
        self.activity_heading.configure(text=name)
        self._log("Chrome · Offline viewing in YouTube only. No MP4 will be created." if offline else
                  "Chrome · Your own upload · Studio MP4 quality and original audio, no extra tracks.")

        def current():
            return not self._is_destroying and self.upload_check is token and self.view_epoch == epoch

        def update(text):
            if current() and not token.is_set():
                self._log(text)
                self._set_status("running", name, text)

        def finish(result):
            if not current():
                return
            data, error, updated = result
            self.upload_check = None
            if updated != revision and self.channel_revision == revision:
                self.channel_revision = updated
            if error:
                cancelled = token.is_set()
                text = "Stopped tracking. A browser download may still finish." if cancelled else error
                self._log(text)
                self._download_finished("cancelled" if cancelled else "error",
                                        "Cancelled" if cancelled else "Unavailable", text)
            elif offline and data.get("offline"):
                text = "Available in YouTube Downloads in Chrome. No separate MP4."
                self._log(text)
                self._download_finished("success", "Offline in YouTube", text)
            elif data.get("dry_run"):
                text = f"{name} offers Download. No file was requested."
                self._log(text)
                self._download_finished("success", "Checked", text)
            else:
                path = Path(data["file_path"])
                size = f"{data['width']} × {data['height']}"
                audio = "with audio" if data["has_audio"] else "no audio"
                self._log(f"Saved · {size} · {audio} · {path}")
                self._download_finished("success", "Video saved", f"{size} · {audio} · {path.name}")
                if show_folder:
                    try:
                        open_folder(path.parent)
                    except OSError:
                        self._log("Could not open the output folder.")

        def check():
            if token.is_set():
                raise AppError("CANCELLED")

        def worker():
            updated = revision
            try:
                if revision and not offline:
                    updated = accounts.check_upload(profile, instance, lock, revision, video, token)
                if accounts.desktop_lock(profile, instance) != lock:
                    raise AppError("CONFLICT", "The current profile changed.")
                check()
                def progress(text):
                    mailbox.put((update, text))
                if offline:
                    data = youtube_offline.download(video, windows, check, progress, dry_run=dry_run)
                else:
                    data = studio_download.download(video, folder, windows, check, progress, dry_run=dry_run)
                result = data, None, updated
            except AppError as exc:
                result = None, (exc.message + " " + exc.action if exc.code in ("TIMEOUT", "OUTPUT_ERROR")
                                else exc.message), updated
            except Exception:
                result = None, "Could not complete the browser download. Check the selected profile.", updated
            mailbox.put((finish, result))

        update("Checking your saved channel…" if revision and not offline else "Checking Chrome availability…")
        threading.Thread(target=worker, daemon=True, name="gui-upload-check").start()

    def cancel_upload_check(self):
        if self.upload_check:
            self.upload_check.cancel()
            self.upload_check = None

    def open_age_check(self):
        # Always open Google's fixed destination, never an address from an error or video.
        from .browser_ui import launch
        request, epoch = self._age_request, self.view_epoch

        def done(success):
            if (epoch != self.view_epoch or not self.btn_verify_age.winfo_manager()
                    or request is not None and (not self.age_request_current(request) or self.var_dry.get())):
                return
            if not success:
                self._log(f"Open {AGE_CHECK_URL} in your browser and choose the same account.")
                return
            if request is None:
                self._set_status("ready", "Finish on Google", self.access_hint())
                return
            self._age_retry = True
            self._viewer_offer = self._studio_offer = None
            self._show_draft()
            self._set_status("ready", "Finish on Google",
                             "Use the same account in Chrome. Then choose Retry with account.")
            self._log("Google handles age verification. Retry requires this profile’s approved download access.")

        launch(self, "age", "Chrome" if request else self.youtube_browser, done)

    def access_hint(self):
        if self.use_account.get():
            return "Check access with the linked account, then retry."
        if self.account_revision:
            return "Turn on Use YouTube account to leave guest mode."
        if self.channel_revision:
            return "For your own private uploads, choose Settings → YouTube → Enable private originals."
        if self.profile == "default":
            return "Choose a personal profile in YouTube access."
        return "Open YouTube access → Advanced for download access."

    has_current_plan = False

    def invalidate_plan(self, *_):
        if not self.has_current_plan:
            return
        self.has_current_plan = False
        self.activity_heading.configure(text="Previous download plan")
        if not (self.downloading or self.updating):
            self.progress.configure(value=0)
            self._set_status("ready", "Changed", "Check again to refresh the plan.")

    def init_automation(self):
        self._activity_key = None
        self._activity_since = 0.0
        self.mailbox = queue.SimpleQueue()
        self.view_epoch = 0
        self.checking_identity = False
        self.identity_timer = None
        self.job_timer = None
        self.job = None
        self.job_scope = {}
        self.cancel_sent = False
        self.own_job = False
        self.private_windows = set()
        self.probe_tracks = {}
        self.probe_urls = ()
        self.results = []
        self.checking_download = False

    def forget_private(self):
        self.clear_retry_choices()
        self.cancel_upload_check()
        self.cancel_job_timer()
        self.view_epoch += 1
        self._clear_log()
        for top in self.private_windows:
            if top.winfo_exists():
                top.destroy()
        self.private_windows.clear()
        self.probe_tracks.clear()
        self.probe_urls = ()
        self.scanned_audio_summary = ""
        self.refresh_audio_summary()
        self.results.clear()
        self.checking_download = False
        self.job = None
        self.job_scope = {}
        self.own_job = False
        self._close_when_idle = False
        if self.downloading:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0)
            self.downloading = False
            self._set_busy(False)
        self._refresh_ready_state()

    def check_identity(self):
        if self._is_destroying:
            return
        if not self.updating and self.use_account.get() and not self.checking_identity:
            self.checking_identity = True
            epoch = self.view_epoch

            def check(result):
                self.checking_identity = False
                if epoch != self.view_epoch:
                    return
                data = result.get("data") or {}
                if not data.get("can_use") or data.get("account_revision") != self.account_revision:
                    self.forget_private()
                    self.account_revision = None
                    self.account_button.configure(state="disabled")
                    self.account_button.grid_remove()
                    self.use_account.set(False)
                    self.identity.set("Guest")
                    self._set_status("warning", "Access changed", "Check the linked account in Settings.")

            threading.Thread(target=run_operation, args=(self.service, "account_status",
                             {"profile": self.profile}, self.mailbox, check), name="gui-account-check",
                             daemon=False).start()
        self.identity_timer = self.after(2000, self.check_identity)

    def call(self, operation, args, callback):
        epoch = self.view_epoch

        def deliver(result):
            if self._is_destroying or (epoch != self.view_epoch and operation not in {"tools_status", "update_tools"}):
                return
            # A video can require more access than a valid account has. Deliver
            # that error to the view. check_identity separately watches revocation.
            if (operation != "tools_status" and self.use_account.get()
                    and (result.get("error") or {}).get("code") in
                    ("POLICY_DENIED", "JOB_NOT_FOUND", "CONFIG_ERROR")):
                self.forget_private()
                self.use_account.set(False)
                self.identity.set("Guest")
                self._set_status("warning", "Account changed", "Check the connection in Settings before trying again.")
                return
            callback(result)

        threading.Thread(target=run_operation, args=(self.service, operation, args, self.mailbox, deliver),
                         name=f"gui-{operation}", daemon=False).start()

    def poll_application(self):
        while not self.mailbox.empty() and not self._is_destroying:
            deliver, result = self.mailbox.get_nowait()
            deliver(result)

    def access(self):
        if self.profile_blocked:
            raise ValueError("Choose a valid profile.")
        if self.use_account.get():
            return {"profile": self.profile, "require_account": True,
                    "account_revision": self.account_revision}
        return {"profile": self.profile, "guest": True}

    def request(self):
        urls = self._get_urls()
        if not urls:
            raise ValueError("Paste at least one YouTube link.")
        exact = self.probe_urls == tuple(urls) and bool(self.probe_tracks.get("subtitle_track_ids"))
        args = self.media_values(exact_subtitles=True) if exact else self.media_values()
        args.update(self.access())
        args["wait_seconds"] = 0
        if self.var_dry.get():
            args["dry_run"] = True
        if len(urls) > 1:
            return "download_batch", dict(args, urls=urls)
        if self.probe_urls == tuple(urls):
            for key, ids in self.probe_tracks.items():
                if ids:
                    if key == "audio_track_ids":
                        for name in ("audio_lang", "audio_languages", "audio_kind", "all_audio", "strict_language"):
                            args.pop(name, None)
                    elif key == "subtitle_track_ids":
                        for name in ("subtitles", "all_subtitles", "subtitle_source", "strict_subtitles"):
                            args.pop(name, None)
                    args[key] = ids
        return "download", dict(args, url=urls[0])

    def commands_panel(self):
        top = window(self, "AI & commands", "522x380")
        top.minsize(488, 362)
        body = ttk.Frame(top, padding=18, style="CardBody.TFrame")
        body.pack(fill="both", expand=True, padx=10, pady=10)

        def guide(page):
            top.destroy()
            self.show_guides(page)

        ttk.Label(body, text="Connect an assistant", style="SectionTitle.TLabel").pack(anchor="w")
        ttk.Label(body, text="Share AI_COMMAND.md with an assistant or set up a local MCP client.",
                  style="Muted.TLabel", wraplength=415).pack(anchor="w", pady=(5, 12))
        row = ttk.Frame(body, style="CardBody.TFrame")
        row.pack(fill="x")
        for label, page in (("AI command", "ai"), ("MCP config", "mcp"), ("Technical guide", "technical")):
            ttk.Button(row, text=label, command=lambda p=page: guide(p),
                       style="Secondary.TButton").pack(side="left", padx=(0, 8))
        ttk.Label(body, text="Use the current download settings",
                  style="SectionTitle.TLabel").pack(anchor="w", pady=(18, 0))
        ttk.Label(body, text="Add a link first. These actions copy your links and output folder, "
                  "without starting a download.", wraplength=415, style="Muted.TLabel").pack(anchor="w", pady=(5, 10))
        row = ttk.Frame(body, style="CardBody.TFrame")
        row.pack(fill="x")
        notice = ttk.Label(body, style="Muted.TLabel", wraplength=420)
        notice.pack(anchor="w", pady=(9, 0))
        def copy(mcp):
            notice.configure(text=self.copy_request(mcp) or "Nothing copied.")
        for label, mcp in (("Copy PowerShell command", False), ("Copy MCP request", True)):
            ttk.Button(row, text=label, command=lambda is_mcp=mcp: copy(is_mcp),
                       style="Secondary.TButton").pack(side="left", padx=(0, 8))
        ttk.Button(body, text="Command list", command=lambda: guide("commands"),
                   style="Secondary.TButton").pack(anchor="w", side="bottom")
        return top

    def copy_request(self, mcp=False):
        from .cli import to_argv
        from .contracts import AppError, validate_request
        try:
            if self._age_retry and not self.use_account.get():
                raise ValueError("Enable approved download access before copying an account retry.")
            op, args = self.request()
            validate_request(op, args)
            if "account_revision" in args and not messagebox.askyesno(
                    "Private request", "Copy this URL and profile for use by a separately authorized client?",
                    parent=self, default="no"):
                return
            if mcp:
                value = json.dumps({"name": "ytd_" + op, "arguments": args}, ensure_ascii=False, indent=2)
            else:
                import sys
                argv = to_argv(op, args)
                if getattr(sys, "frozen", False):
                    argv[0] = sys.executable
                value = powershell(argv)
            self.clipboard_clear()
            self.clipboard_append(value)
            self._set_status("success", "Copied", "MCP request" if mcp else "PowerShell command")
            return "MCP request copied." if mcp else "PowerShell command copied."
        except (ValueError, AppError, tk.TclError) as exc:
            self._set_status("error", "Check settings", str(exc))
            return str(exc)

    def submit(self, op, args, *, batch_checked=False):
        if self.downloading or self.updating:
            return
        self.clear_retry_choices()
        if (sys.platform == "win32" and op in ("download", "download_batch")
                and not args.get("dry_run") and self.profile != "default"
                and args.get("profile") == self.profile and args.get("scope") != "playlist"):
            urls = (args["url"],) if op == "download" else tuple(args["urls"])
            self._requested_video = self.watch_target(urls)
            self._age_request = _AgeRequest(self.view_epoch, self.profile, self._profile_instance,
                                            self._desktop_lock, self.account_revision, urls)
        if (op in ("download", "download_batch") and self.channel_revision and self.profile != "default"
                and args.get("profile") == self.profile and args.get("scope") != "playlist"
                and not self.account_revision and args.get("guest")
                and self.var_mode.get() in ("video", "video_only")):
            urls = (args["url"],) if op == "download" else tuple(args["urls"])
            request = _AgeRequest(self.view_epoch, self.profile, self._profile_instance,
                                  self._desktop_lock, None, urls)
            pending = request, self.channel_revision, deepcopy(args)
            if op == "download":
                self._original_request = pending
            elif not batch_checked and not args.get("dry_run"):
                # Check once before any file is written. Never replay a public
                # download, even with on_exists=rename or a partial result.
                from .contracts import validate_request
                try:
                    validate_request(op, args)
                except AppError as exc:
                    self._set_status("error", "Check settings", exc.message)
                    return
                self._age_request = None
                self.results.clear()
                self.own_job = True
                self.downloading = True
                self.cancel_event.clear()
                self.progress.show_transfer(None)
                self._inspect_upload(pending)
                return
        self.has_current_plan = False
        self.downloading = True
        self.cancel_event.clear()
        self.cancel_sent = False
        self.own_job = True
        self.job = None
        self.results.clear()
        self.job_scope = self.access()
        if self.use_account.get() and self.private_originals:
            self._log("Checking the linked channel. Private originals use your selected quality limit.")
        elif self.use_account.get() and args.get("require_account"):
            self._log("Using this profile’s approved download session. YouTube checks access to each video.")
        elif self.channel_revision and not self.use_account.get():
            self._log("Checking public access. Private originals need separate Google permission.")
        self.checking_download = bool(args.get("dry_run"))
        self.btn_offline.pack_forget()
        self.btn_verify_age.pack_forget()
        self.btn_access.pack_forget()
        self.btn_studio.pack_forget()
        self._activity_key = None
        self.open_after = self.var_open_folder.get() and not args.get("dry_run")
        self._set_busy(True, refresh_status=False)
        self.progress.show_transfer(None)
        self.activity_heading.configure(text="Download plan" if self.checking_download else "Activity")
        if self.checking_download:
            self._set_status("running", "Checking", "Looking up formats and tracks…")
            self._log("Checking YouTube for available formats and tracks. No media will be saved.")
        else:
            self._set_status("running", "Starting", "Preparing your download…")
            count = len(args.get("urls") or [])
            self._log(f"Starting download  ·  {count} links" if count else "Starting download…", "plan")
        self.call(op, args, self.observe)

    def cancel_job_timer(self):
        if self.job_timer is not None:
            self.after_cancel(self.job_timer)
            self.job_timer = None

    def schedule_follow(self):
        epoch, job = self.view_epoch, self.job

        def poll():
            self.job_timer = None
            if epoch == self.view_epoch:
                self.follow(job)

        self.job_timer = self.after(350, poll)

    def _show_progress(self, result):
        progress = result.get("progress") or {}
        phase = progress.get("phase")
        index = progress.get("index")
        summary = result.get("summary") or {}
        detail, percent = progress_detail(progress, summary.get("total"))
        if phase == "probing" and self.private_originals and self.use_account.get():
            prefix = f"Item {index+1} of {summary['total']} · " if index is not None and summary.get("total", 0) > 1 else ""
            detail = prefix + "Checking the link and preparing any private original…"
        if self.cancel_event.is_set() or result["status"] == "cancel_requested":
            self.progress.show_transfer(None)
            self._set_status("warning", "Stopping", "Waiting for a safe stopping point…")
            return
        self.progress.show_transfer(percent)
        if self.checking_download:
            self._set_status("running", "Checking", detail or "Looking up formats and tracks…")
            return

        label = {"validating": "Preparing", "probing": "Checking", "planning": "Selecting",
                 "fetching": "Downloading", "converting": "Processing",
                 "verifying": "Verifying", "publishing": "Saving"}.get(phase, "Starting")
        if not detail:
            detail = "Connecting to the download service…" if result["status"] == "queued" else "Preparing your download…"
        # Labels in the narrow destination card stay short. Activity keeps
        # one live line per phase even when the transfer has no known size.
        key = (self.job, index, phase or result["status"])
        now = time.monotonic()
        if self._activity_key != key:
            self._activity_since = now
        elapsed = int(now - self._activity_since)
        self._set_status("running", label, detail)
        line = f"{label}  ·  {detail}"
        if elapsed:
            line += f"  ·  {elapsed // 60}:{elapsed % 60:02d} elapsed"
        self._live_activity(key, line)

    def _live_activity(self, key, line):
        log = self.txt_log
        # Replace only our own last line. An intervening warning, a cleared
        # log or a new phase must never be overwritten by a progress tick.
        if self._activity_key == key and log.tag_ranges("live"):
            start, end = log.tag_ranges("live")[-2:]
            if log.compare(end, "==", "end-1c"):
                if log.get(start, end) == line + "\n":
                    return
                follow = log.yview()[1] >= .99
                log.configure(state="normal")
                log.replace(start, end, line + "\n", ("live",))
                if follow:
                    log.see("end")
                log.configure(state="disabled")
                return
        log.tag_remove("live", "1.0", "end")
        self._activity_key = key
        self._log(line, "live")

    def _inspect_upload(self, pending):
        """Check the exact URL against the saved channel without launching a browser."""
        from .consent import Consent
        from .owner_download import inspect_batch, inspect_link
        request, revision, args = pending
        batch = "urls" in args
        token = self.upload_check = Consent(None)
        accounts, mailbox = self.service.accounts, self.mailbox
        self.job = None
        self._set_busy(True, refresh_status=False)
        message = ("Checking the list for your private uploads…" if batch
                   else "Checking the upload on your linked channel…")
        self._set_status("running", "Checking", message)
        self._log(message)

        def finish(result):
            if self.upload_check is not token or self._is_destroying or self.view_epoch != request.epoch:
                return
            self.upload_check = None
            self.checking_download = False
            video, error = result
            self.results.clear()
            if token.is_set() or self.cancel_event.is_set():
                self._download_finished("cancelled", "Cancelled", "No files saved.")
                return
            if batch:
                self._download_finished("ready", "Checked", "Finished checking the links.")
                if not self._upload_current(pending):
                    return
                if error:
                    self._log(error + " Continuing with public access.", "attention")
                if not video:
                    self.submit("download_batch", args, batch_checked=True)
                    return
                self._log(f"Private uploads on your channel: {video}.", "plan")
                self._authorize_upload(pending, count=video)
                return
            if error or self.channel_revision != revision:
                self._download_finished("error", "Check channel", error or "The channel changed.")
                self._log(error or "The channel changed.")
                return
            width, height = video["width"], video["height"]
            original = f"{width} × {height}" if width and height else "Resolution unknown"
            self._log(f"Own private upload · Original {original}.", "plan")
            self.btn_access.configure(text="YouTube access")
            self.btn_access.pack(side="right", padx=(0, 8))
            if args.get("dry_run"):
                self.has_current_plan = True
                self._download_finished("success", "Verified", f"Original {original}. No files saved.")
                self._log("Enable private originals to save the video. No export was started.")
                return
            self._download_finished("warning", "Private video", f"Original {original}. Allow export to continue.")
            self._authorize_upload(pending)

        def run():
            try:
                inspect = inspect_batch if batch else inspect_link
                video = inspect(accounts, request.profile, request.instance, request.lock,
                                revision, request.urls if batch else args["url"], token)
                reply = video, None
            except AppError as exc:
                if exc.code in ("CONFLICT", "CANCELLED"):
                    token.cancel()
                reply = None, exc.message
            except Exception:
                reply = None, "Could not check the upload. Check the linked channel in Settings."
            mailbox.put((finish, reply))

        threading.Thread(target=run, daemon=True).start()

    def _upload_current(self, pending):
        request, channel, args = pending
        try:
            return (not self._is_destroying and not self.profile_blocked and not self._close_when_idle
                    and not self.downloading and not self.updating and not self.cancel_event.is_set()
                    and (self.view_epoch, self.profile, self._profile_instance, self._desktop_lock)
                    == (request.epoch, request.profile, request.instance, request.lock)
                    and channel == self.channel_revision and not self.account_revision
                    and self.request() == ("download_batch" if "urls" in args else "download", args))
        except (ValueError, AppError, tk.TclError):
            return False

    def _authorize_upload(self, pending, *, count=None):
        """Only continue the unchanged desktop submission, with its original order and options."""
        from .owner_ui import authorize
        request, channel, args = pending

        try:
            if not self._upload_current(pending):
                return
            service = self.service.accounts
            data = service.details(request.profile, lock_timeout=0)
            if (data.get("google_revision") != channel or not data.get("google_channel")
                    or data.get("request_state") == "pending" or data.get("session_method") not in (None, "original")):
                self._set_status("warning", "Check access", "Open Settings → YouTube to review permissions.")
                return
            if data.get("session_method") == "original" and data.get("can_use"):
                approved = data["account_revision"]
            else:
                approved = authorize(self, service, request.profile, request.instance, request.lock, data,
                                     resume=True, batch_count=count)
            if not approved:
                if not self._is_destroying:
                    self._set_status("cancelled", "Cancelled", "Your channel is still linked. No file was saved.")
                return
            if not self._upload_current(pending):
                return
            self.reload_identity()
            if (self.channel_revision != channel or not self.private_originals
                    or not self.use_account.get() or self.account_revision != approved):
                raise AppError("CONFLICT")
            args.pop("guest")
            self.submit("download_batch" if "urls" in args else "download",
                        dict(args, require_account=True, account_revision=approved))
        except (ValueError, AppError, tk.TclError):
            if not self._is_destroying:
                self._set_status("warning", "Check access", "Review the profile and link before retrying.")

    def observe(self, result):
        self.cancel_job_timer()
        status = result["status"]
        if result.get("job_id"):
            self.job = result["job_id"]
        if result.get("next") and self.job:
            follow = result["next"]["arguments"]
            self.job_scope = {k: v for k, v in follow.items()
                              if k in ("profile", "guest", "require_account", "account_revision")}
            self._show_progress(result)
            if self.cancel_event.is_set() and self.own_job and not self.cancel_sent:
                self.send_cancel()
            self.schedule_follow()
            return
        if status in ("queued", "running", "cancelling") and self.job:
            self.schedule_follow()
            return
        self._activity_key = None
        self.txt_log.tag_remove("live", "1.0", "end")
        self.results.extend(result.get("items") or [])
        cursor = (result.get("page") or {}).get("next_cursor")
        if cursor:
            self.call("job_status", dict(self.job_scope, job_id=self.job, cursor=cursor), self.observe)
            return
        errors = [result.get("error"), *(item.get("error") for item in self.results)]
        attempted, self._requested_video = self._requested_video, None
        self._viewer_offer = self._studio_offer = None
        age_denied = any(map(needs_age_check, errors))
        private = any(map(private_denial, errors))
        pending, self._original_request = self._original_request, None
        if (pending and private and not age_denied and self.own_job and status == "failed"
                and result.get("access_mode") == "guest" and self.job_scope.get("guest")
                and not self.cancel_event.is_set() and not self._close_when_idle
                and bool(pending[2].get("dry_run")) == bool(self.checking_download)
                and bool(pending[2].get("dry_run")) == bool(result.get("dry_run"))
                and len(self.results) == 1 and self.results[0].get("index") == 0
                and self.results[0].get("status") == "failed" and not self.results[0].get("file_path")
                and private_denial(self.results[0].get("error"))):
            self._age_request = None
            self._inspect_upload(pending)
            return
        # Never replay successes, unrelated failures, checks or an observed job.
        if (not self.own_job or status != "failed" or not age_denied or private
                or self.cancel_event.is_set() or self._close_when_idle or self.checking_download
                or result.get("dry_run") or not self._age_request
                or not self._age_request.all_denied(self.results, result.get("error"))):
            self._age_request = None
        if (self._age_request and not self.use_account.get() and self.job_scope.get("guest")
                and result.get("access_mode") == "guest"):
            if self.account_revision and not self.private_originals:
                self._viewer_offer = self._age_request
            elif self.private_originals:
                self._age_request = None
            else:
                # Chrome may already have verified this viewer. No reason to
                # launch it again or send the exact same guest request on Retry.
                self._age_retry = True
        # A viewer can be old enough to access a video without managing its channel.
        # Only the existing single private-upload workflow can offer Studio here.
        if (private and not self.channel_revision and not age_denied and attempted and status == "failed" and self.own_job
                and not self.cancel_event.is_set() and not self._close_when_idle
                and attempted == self.watch_target(self._get_urls()) and self.var_mode.get() == "video"):
            self._studio_offer = attempted
        needs_access = any(err and err.get("code") == "AUTH_REQUIRED" for err in errors)
        # A Google export is for the user's own uploads. Re-authorizing it
        # cannot give this profile viewer access to a restricted public video.
        viewer_only = age_denied and self.private_originals is True and not any(
            err and err.get("code") == "AUTH_REQUIRED" and not needs_age_check(err) for err in errors)
        if needs_access and not viewer_only:
            self.btn_access.configure(text="Download access" if age_denied else "YouTube access")
            if age_denied:
                self.btn_verify_age.pack(side="right", padx=(0, 8))
                if sys.platform == "win32" and self.watch_target(self._get_urls()):
                    self.btn_offline.pack(side="right", padx=(0, 8))
            if (not self.channel_revision and any(map(private_denial, errors)) and self.watch_target(self._get_urls())
                    and not self.btn_upload.winfo_manager()):
                self.btn_studio.pack(side="right", padx=(0, 8))
            self.btn_access.pack(side="right", padx=(0, 8))
        if self.checking_download or result.get("dry_run"):
            self.checking_download = False
            self._finish_check(result)
            return
        notices = []
        saved_videos = status == "partial" and (result.get("error") or {}).get("code") == "PARTIAL"
        for item in self.results:
            error = item.get("error") or {}
            notice = _subtitle_notice(item)
            if notice:
                notices.append(notice)
            elif (item["status"] not in ("completed", "reused") or not item.get("has_video")
                  or not item.get("file_path") or error or item.get("missing_outputs")):
                saved_videos = False
            if item.get("file_path"):
                self._log(f"    {item['file_path']}")
                if self.private_originals:
                    for warning in item.get("warnings") or []:
                        if not warning.startswith("Multiple audio candidates. Selected "):
                            self._log(warning, "attention")
            label = "Video saved" if notice else item["status"].capitalize()
            parts = [f"Item {item['index']+1}", label, item.get('resolution')]
            if item.get("fallback_reason"):
                parts.append(f"{item.get('requested_quality')} → {item.get('selected_quality')}")
            if notice:
                parts.append(notice)
            elif needs_age_check(error) and self.private_originals is True:
                parts.append("Age-restricted video. Private originals only cover your own private uploads.")
            else:
                parts.extend([error.get('message'), error.get('action')])
            self._log("  ·  ".join(part for part in parts if part))
            for artifact in item.get("artifacts", []):
                self._log(f"    {artifact.get('kind')}  {artifact.get('file_path')}")
            if not notice:
                for missing in item.get("missing_outputs", []):
                    self._log(f"    Missing {missing.get('kind') or 'track'}  ·  {missing.get('language') or 'unknown'}"
                              f"  ·  {missing.get('reason') or 'unavailable'}")
        detail = describe(result)
        title = status.title()
        if status == "completed" and self.results:
            saved = sum(bool(i.get("file_path")) for i in self.results)
            detail = f"{saved} of {len(self.results)} ready. See Jobs & files."
        elif saved_videos and notices:
            title = "Video saved" if len(self.results) == 1 else f"{len(self.results)} videos saved"
            detail = notices[0] if len(set(notices)) == 1 else "Some subtitles unavailable. See Activity."
        elif status == "partial" and len(self.results) > 1 and needs_access:
            saved = sum(bool(i.get("file_path")) for i in self.results)
            title = f"{saved} of {len(self.results)} saved"
            failed = next((row for row in self.results if row.get("status") == "failed"), None)
            if failed:
                problem = failed.get("error") or {}
                reason = "Age restricted by YouTube." if needs_age_check(problem) else problem.get("message", "Unavailable.")
                detail = f"Item {failed['index']+1} · {reason} See Activity."
            else:
                detail = "Some requested tracks are unavailable. See Activity."
            self._log(title + " · " + detail)
        elif status != "completed" and not viewer_only:
            self._log(detail)
        if needs_access and status == "failed":
            title, detail = "Access needed", self.access_hint()
            if any(map(private_denial, errors)) and self.watch_target(self._get_urls()):
                title = "Private video"
                detail = ("Choose a personal profile to use Download my upload." if self.profile == "default"
                          else "Your own video? Choose Download my upload next to the link.")
                if self.channel_revision:
                    detail = self.access_hint()
                if sys.platform != "win32":
                    detail = "For your own upload, use Open in Studio."
            elif any(error and error.get("message") == CONTENT_CONFIRMATION_MESSAGE for error in errors):
                title = "Confirmation needed"
                detail = "Review the video notice on YouTube. Your download session needs access to this video."
            elif age_denied:
                title = "Age check required"
                if viewer_only:
                    title = "Age restricted"
                    detail = "Your private uploads are connected. This video requires separate viewer access."
            if self._viewer_offer:
                title = "Age restricted"
                detail = "Use this profile’s saved session to retry as a viewer."
            elif self._studio_offer:
                title = "Private video"
                detail = "Your upload? Save the Studio MP4 from Chrome."
                self._log("If you uploaded this video, choose Download my upload. "
                          "Keep the uploader’s Studio tab active until the transfer starts.", "plan")
            elif age_denied and self._age_request and not self.account_revision:
                title = "Download access needed"
                detail = "This was a guest request. Choose Download access to use a signed-in viewer session."
        kind = {"completed": "success", "partial": "warning", "cancelled": "cancelled",
                "planned": "success"}.get(status, "error")
        self._download_finished(kind, title, detail[:128])
        if "TRACK" in str((result.get("error") or {}).get("code", "")):
            self.reset_tracks()
            self._log("Run Scan tracks again before choosing a replacement.")
        if self.own_job and not self._close_when_idle and self.open_after:
            path = next((item["file_path"] for item in self.results if item.get("file_path")), None)
            if path:
                try:
                    open_folder(Path(path).parent)
                except OSError:
                    self._log("Could not open the output folder.")

    def _finish_check(self, result):
        self.activity_heading.configure(text="Download plan  ·  No files saved")
        ready = sum(item["status"] == "planned" for item in self.results)
        total = len(self.results)
        status = result["status"]
        if status == "cancelled":
            outcome = ("cancelled", "Cancelled", "The check stopped. No files saved.")
        elif not ready:
            reason = (result.get("error") or {}).get("message") or "No matching files."
            outcome = ("error", "Check failed", reason)
        elif ready != total or status == "partial" or any(
                (item.get("plan") or {}).get("missing") for item in self.results):
            outcome = ("warning", "Review", f"{ready} of {total} checked. See the plan below.")
        else:
            quality = self.results[0].get("selected_quality") if total == 1 else None
            info = f"{quality} available" if quality else f"{ready} checked"
            outcome = ("success", "Checked", f"{info}. No files saved.")

        self._download_finished(*outcome)
        # Scroll to the start of this check, even for paginated batches.
        self.has_current_plan = True
        self.txt_log.mark_set("plan_start", "end-1c")
        self.txt_log.mark_gravity("plan_start", "left")
        if not self.results or status in ("cancelled", "failed", "partial"):
            self._log(describe(result), "attention")
        for item in self.results:
            for line, tag in plan_lines(item):
                self._log(line, tag)
        if "TRACK" in str((result.get("error") or {}).get("code", "")):
            self.reset_tracks()
            self._log("Use Scan tracks to pick an available track.")
        self.txt_log.yview("plan_start")

    def follow(self, job):
        if not self._is_destroying and self.job == job and self.downloading:
            self.call("job_status", dict(self.job_scope, job_id=job, wait_seconds=0), self.observe)

    def send_cancel(self):
        self.cancel_sent = True
        job = self.job
        self.call("cancel", dict(self.job_scope, job_id=job),
                  lambda result: self.cancel_response(result) if self.job == job else None)

    def cancel_response(self, result):
        if result.get("error"):
            self._log(describe(result))
            self.cancel_event.clear()
            self.cancel_sent = False
            self._close_when_idle = False
            if self.downloading and self.own_job:
                self.btn_cancel.configure(state="normal")

    def jobs_panel(self):
        if self.profile_blocked:
            self._set_status("error", "Unavailable", "Reload a profile in Settings.")
            return
        top = window(self, "Jobs & files", "780x480")
        self.private_windows.add(top)
        body = ttk.Frame(top, padding=14, style="CardBody.TFrame")
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Running & recent jobs", style="SectionTitle.TLabel").pack(anchor="w")
        box = scroll_list(body)
        info = tk.StringVar(top, "Loading…")
        ttk.Label(body, textvariable=info, style="Muted.TLabel", wraplength=670).pack(fill="x")
        row = ttk.Frame(body, style="CardBody.TFrame")
        row.pack(fill="x", pady=6)
        selection = ttk.Frame(body, style="CardBody.TFrame")
        selection.pack(fill="x")
        ttk.Label(selection, text="Item number for Verify or Show file").pack(side="left")
        number = ttk.Entry(selection, width=6)
        number.insert(0, "1")
        number.pack(side="left", padx=8)
        ttk.Label(selection, text="Use 1 for a single link.", style="Muted.TLabel").pack(side="left")
        entries = []

        def page(cursor=None):
            def loaded(result):
                if not top.winfo_exists():
                    return
                data = result.get("data") or {}
                entries.extend(data.get("entries", []))
                if data.get("next_cursor"):
                    page(data["next_cursor"])
                    return
                for item in entries:
                    box.insert("end", f" {item['status'].upper()}    {item['operation']}    {item['job_id']}")
                info.set(describe(result) if result.get("error") else "Select a job. Watching does not take ownership.")
            self.call("jobs", dict(self.access(), **({"cursor": cursor} if cursor else {})), loaded)

        def action(op):
            if not box.curselection():
                return
            job = entries[box.curselection()[0]]["job_id"]
            args = dict(self.access(), job_id=job)
            if op in ("verify", "reveal"):
                value = number.get().strip()
                if not value.isascii() or not value.isdigit() or len(value) > 6 or int(value) < 1:
                    info.set("Enter an item number starting at 1.")
                    number.focus_set()
                    return
                index = int(value) - 1
                self.call(op, dict(args, index=index), lambda result: self._log(describe(result) + " " +
                          str(result.get("data", {}))))
            elif self.downloading or self.updating:
                info.set("Finish the current operation before switching jobs.")
            elif op == "retry":
                self.submit("retry", dict(args, wait_seconds=0))
                top.destroy()
            else:
                self.downloading = True
                self.clear_retry_choices()
                self.cancel_event.clear()
                self.job = job
                self._activity_key = None
                self.progress.show_transfer(None)
                self._set_status("running", "Watching", "Reading download progress…")
                self.job_scope = self.access()
                self.results.clear()
                self.own_job = False
                self.checking_download = False
                self.activity_heading.configure(text="Activity")
                self._set_busy(True, refresh_status=False)
                self.btn_cancel.configure(state="disabled")
                self.follow(job)
                top.destroy()

        for text, op in (("Watch / results", "watch"), ("Verify", "verify"), ("Show file", "reveal"),
                         ("Retry missing", "retry")):
            ttk.Button(row, text=text, command=lambda op=op: action(op)).pack(side="left", padx=3)
        page()
