"""Job control and non-blocking application calls for the desktop."""
from __future__ import annotations

import json
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from .platforms import open_folder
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


class Automation:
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
            if (operation != "tools_status" and self.use_account.get()
                    and (result.get("error") or {}).get("code") in
                    ("AUTH_REQUIRED", "POLICY_DENIED", "JOB_NOT_FOUND", "CONFIG_ERROR")):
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

    def submit(self, op, args):
        if self.downloading or self.updating:
            return
        self.has_current_plan = False
        self.downloading = True
        self.cancel_event.clear()
        self.cancel_sent = False
        self.own_job = True
        self.job = None
        self.results.clear()
        self.job_scope = self.access()
        self.checking_download = bool(args.get("dry_run"))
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
        if self.checking_download or result.get("dry_run"):
            self.checking_download = False
            self._finish_check(result)
            return
        for item in self.results:
            error = item.get("error") or {}
            if item.get("file_path"):
                self._log(f"    {item['file_path']}")
            parts = [f"Item {item['index']+1}", item['status'].capitalize(), item.get('resolution')]
            if item.get("fallback_reason"):
                parts.append(f"{item.get('requested_quality')} → {item.get('selected_quality')}")
            parts.extend([error.get('message'), error.get('action')])
            self._log("  ·  ".join(part for part in parts if part))
            for artifact in item.get("artifacts", []):
                self._log(f"    {artifact.get('kind')}  {artifact.get('file_path')}")
            for missing in item.get("missing_outputs", []):
                self._log(f"    Missing: {missing}")
        detail = describe(result)
        if status == "completed" and self.results:
            saved = sum(bool(i.get("file_path")) for i in self.results)
            detail = f"{saved} of {len(self.results)} ready. See Jobs & files."
        elif status != "completed":
            self._log(detail)
        kind = {"completed": "success", "partial": "warning", "cancelled": "cancelled",
                "planned": "success"}.get(status, "error")
        self._download_finished(kind, status.title(), detail[:128])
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
