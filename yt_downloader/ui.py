from __future__ import annotations

import sys
import threading
import traceback
from dataclasses import replace
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox

from .app_paths import APP_DIR, DEFAULT_CONFIG_PATH, get_tool_path, get_yt_dlp, resolve_component
from .branding import APP_NAME, apply_window_branding, set_process_identity
from .config import AppConfig, parse_after_date
from .application import Application
from .automation_ui import Automation, describe
from .profile_ui import Profiles
from .media_ui import Media
from .diagnostics import write_error_report
from .downloader import resolve_output_dir
from .tool_access import tool_access, ToolsBusy
from .presets import AUDIO_PRESETS, AUDIO_TRACK_LANGS_UI, BITRATE_PRESETS_UI, QUALITY_PRESETS, SUB_LANGS_UI, SUB_LANG_SHORT_LABELS
from .ui_theme import COLORS, enable_dark_title_bar
from .ui_view import AppView, MODE_VIDEO, MODE_AUDIO

from .ui_events import LogBuffer, WorkerEvents, format_progress


class App(Profiles, Media, Automation, AppView):
    def __init__(self, *, config_path: Path | None = None, hidden: bool = False):
        set_process_identity()
        super().__init__()
        self.withdraw()
        if hidden:
            self.attributes("-alpha", 0.0)
        apply_window_branding(self)
        self.geometry(f"{min(1100, max(920, self.winfo_screenwidth() - 70))}x"
                      f"{min(810, max(660, self.winfo_screenheight() - 100))}")
        self.minsize(920, 660)
        self.configure(bg=COLORS["bg"])

        self.config_path = config_path if config_path is not None else DEFAULT_CONFIG_PATH
        context = {"channel": "gui"}
        if config_path is not None:
            context["home"] = config_path.parent
        self.service = Application(context)
        self.service.accounts.allow_source_client = not hidden and not getattr(sys, "frozen", False)
        self.isolated_profiles = config_path is not None
        self.cfg = AppConfig()
        self.init_automation()

        self.log_queue = LogBuffer()
        self.downloading = False
        self.updating = False
        self.worker_events = WorkerEvents()
        self.cancel_event = threading.Event()
        self._close_when_idle = False
        self._middle_tab: str | None = None
        self.sub_lang_vars: dict[str, tk.BooleanVar] = {}
        self.sub_lang_buttons = []
        self._log_poll_after_id: str | None = None
        self._is_destroying = False

        self._build_ui()
        self.init_media()
        self.init_profiles()
        self.check_identity()
        from .browser_windows import BrowserWindows
        self.browser_windows = BrowserWindows()
        if not hidden and sys.platform == "win32":
            self.browser_windows.start()
        self.protocol("WM_DELETE_WINDOW", self._request_close)
        self._poll_log_queue()
        # Realize the native wrapper while hidden, then style it before the
        # first visible frame. Mapping may recreate a wrapper, so handle that
        # synchronously too instead of waiting for a timer or focus change.
        self.update_idletasks()
        self._apply_native_theme()
        self.bind("<Map>", self._apply_native_theme, add="+")
        self.deiconify()


    def _apply_native_theme(self, event=None) -> None:
        if event is None or event.widget is self:
            self._native_theme = enable_dark_title_bar(self)


    def _bind_shortcuts(self) -> None:
        self.bind("<Control-Return>", self._shortcut_start)
        self.bind("<Control-s>", lambda _: self._save_shortcut())
        self.bind("<Control-S>", lambda _: self._save_shortcut())
        self.bind("<Control-comma>", lambda _: self.settings_window())
        self.bind("<Control-j>", lambda _: self.jobs_panel())
        self.bind("<Control-J>", lambda _: self.jobs_panel())
        self.bind("<Control-l>", self._shortcut_focus_urls)
        self.bind("<Control-L>", self._shortcut_focus_urls)
        self.bind("<Control-o>", self._shortcut_browse)
        self.bind("<Control-O>", self._shortcut_browse)
        self.bind("<Escape>", lambda _event: self._cancel_download())
        self.bind("<F1>", lambda _: self.show_guides())


    def _save_shortcut(self):
        if not (self.downloading or self.updating):
            self._save_config_from_ui()
        return "break"

    def _paste_shortcut(self):
        self._paste_links()
        return "break"

    def _paste_links(self):
        if self.downloading or self.updating:
            return
        try:
            content = self.clipboard_get()
        except tk.TclError:
            content = ""
        lines = [line.strip() for line in content.splitlines() if line.strip()]
        if not lines:
            self._set_status("warning", "Clipboard empty", "Copy a YouTube link first.")
            self.txt_urls.focus_set()
            return
        existing = self.txt_urls.get("1.0", "end-1c")
        prefix = "\n" if existing.strip() and not existing.endswith("\n") else ""
        self.txt_urls.edit_separator()
        self.txt_urls.insert("end-1c", prefix + "\n".join(lines))
        self.txt_urls.edit_separator()
        self.txt_urls.mark_set("insert", "end-1c")
        self.txt_urls.see("insert")
        self.txt_urls.focus_set()
        self._refresh_ready_state()

    def _open_integration_guide(self):
        self.show_guides("agent")

    def show_guides(self, page="user"):
        from .guide_ui import GuideWindow
        dialog = getattr(self, "_guide_window", None)
        if dialog is None or not dialog.winfo_exists():
            dialog = self._guide_window = GuideWindow(self, APP_DIR)
        dialog.select_page(page)
        dialog.deiconify()
        dialog.lift()
        return dialog

    def open_app_folder(self, subfolder=""):
        from .guide_ui import resource
        from .platforms import open_folder
        path = resource(APP_DIR, subfolder, "") if subfolder else APP_DIR
        try:
            if not path.is_dir():
                raise FileNotFoundError
            open_folder(path)
        except OSError:
            self._set_status("warning", "Cannot open folder", str(path))

    def _shortcut_start(self, _event: tk.Event) -> str:
        if str(self.btn_start.cget("state")) != "disabled":
            self._start_download()
        return "break"


    def _shortcut_focus_urls(self, _event: tk.Event) -> str:
        self.txt_urls.focus_set()
        return "break"


    def _shortcut_browse(self, _event: tk.Event) -> str:
        if not (self.downloading or self.updating):
            self._browse_out()
        return "break"


    def _refresh_tool_status(self) -> None:
        try:
            with tool_access(APP_DIR, exclusive=False):
                if sys.platform == "win32":
                    # The next worker loads this generation. Do not retain imports of an older engine in Tk.
                    _, version, _ = resolve_component(APP_DIR, "engine")
                else:
                    version = getattr(getattr(get_yt_dlp(), "version", None), "__version__", "OK")
            ytdlp_status = f"yt-dlp {version}"
        except ToolsBusy:
            ytdlp_status = "Tools in use"
        except Exception:
            ytdlp_status = "yt-dlp missing"

        deno_status = "Deno OK" if get_tool_path("deno").is_file() else "Deno missing"
        ffmpeg_status = "FFmpeg OK" if get_tool_path("ffmpeg").is_file() else "FFmpeg missing"
        self.var_tool_status.set(f"{ytdlp_status} | {ffmpeg_status} | {deno_status}")

        missing = "missing" in self.var_tool_status.get().lower() or ytdlp_status == "Tools in use"
        self.lbl_tool_status.configure(text="Check tools" if missing else "Tools ready")
        self.lbl_tool_status.configure(
            bg=COLORS["warning_bg"] if missing else COLORS["success_bg"],
            fg=COLORS["warning_text"] if missing else COLORS["success_text"],
            highlightbackground=COLORS["border"],
        )


    def _on_urls_modified(self, _event: tk.Event | None = None) -> None:
        if self.txt_urls.edit_modified():
            self.clear_retry_choices()
            self.btn_offline.pack_forget()
            self.btn_studio.pack_forget()
            self.btn_verify_age.pack_forget()
            self.btn_access.pack_forget()
            if self.upload_check:
                self.upload_check.cancel()
            self.txt_urls.edit_modified(False)
            self._refresh_ready_state()


    def _clear_urls(self) -> None:
        if self.downloading or self.updating:
            return
        self.txt_urls.edit_separator()
        self.txt_urls.delete("1.0", "end")
        self.txt_urls.edit_separator()
        self.txt_urls.focus_set()
        self._refresh_ready_state()


    def _refresh_ready_state(self) -> None:
        urls = self._get_urls()
        count = len(urls)
        self.var_link_count.set("" if count == 0 else f"{count} link{'s' if count != 1 else ''} detected")
        self._update_start_button()

        if self.downloading or self.updating:
            return
        if count:
            detail = "Check only. No files will be saved." if self.var_dry.get() else "Check or start the download."
            self._set_status("ready", "Ready", detail)
        else:
            self._set_status("idle", "Waiting", "Paste a link in step 1.")


    def _refresh_subs_ui(self) -> None:
        enabled = bool(self.var_subs.get())
        busy = self.downloading or self.updating
        self.subs_lang_frame.grid()
        state = "normal" if enabled and not busy else "disabled"
        for child in self.sub_lang_buttons:
            child.configure(state=state)


    def _refresh_mode_ui(self) -> None:
        audio_only = self.var_mode.get() == MODE_AUDIO
        self.var_audio_only.set(audio_only)
        busy = self.downloading or self.updating

        mode = self.var_mode.get()
        has_track = mode in (MODE_AUDIO, MODE_VIDEO)
        self.format_fields.columnconfigure(0, weight=2 if mode == MODE_VIDEO else 1, uniform="fields")
        self.format_fields.columnconfigure(1, weight=1 if has_track else 0, uniform="fields" if has_track else "")
        for hint in (self.audio_hint, self.lbl_quality_hint, self.subs_hint):
            hint.grid_remove()
        hint = self.subs_hint if mode == "subtitles" else self.audio_hint if audio_only else self.lbl_quality_hint
        hint.grid(row=3, column=0, sticky="ew", pady=(5, 0))
        if mode == "subtitles":
            if not self.var_subs.get():
                self.var_subs.set(True)
            self._refresh_subs_ui()
            self.video_settings.grid_remove()
            self.audio_settings.grid_remove()
        elif audio_only:
            self.video_settings.grid_remove()
            self.audio_settings.grid(row=0, column=0, sticky="ew")
        else:
            self.audio_settings.grid_remove()
            self.video_settings.grid(row=0, column=0, sticky="ew")

        mode_state = "disabled" if busy else "normal"
        combo_state = "disabled" if busy else "readonly"
        for button in self.mode_buttons:
            button.configure(state=mode_state)
        self.cmb_quality.configure(state=combo_state)
        self.cmb_audio.configure(state=combo_state)
        self.cmb_bitrate.configure(state=mode_state)
        self.cmb_audio_track.configure(state="disabled" if mode in ("video_only", "subtitles") else combo_state)
        if mode in ("video_only", "subtitles"):
            self.track_settings.grid_remove()
        else:
            self.track_settings.grid()
        self.chk_subs.configure(state="disabled" if busy or mode == "subtitles" else "normal")
        self._show_draft()


    def output_hint(self):
        value = self.var_out.get().strip()
        if value:
            try:
                return str(resolve_output_dir(value, APP_DIR))
            except (OSError, RuntimeError, ValueError):
                pass
        return "Choose a local folder with Browse."

    def open_output(self):
        from .contracts import AppError
        from .platforms import open_folder
        value = self.var_out.get().strip()
        try:
            if not value:
                raise ValueError
            path = resolve_output_dir(value, APP_DIR)
            path = Path(self.service.output({"output": str(path)}, {}))
            if path == APP_DIR / "downloads":
                path.mkdir(exist_ok=True)
            if not path.is_dir():
                self._set_status("warning", "Folder missing", "The first download will create this folder.")
                return
            open_folder(path)
        except (AppError, OSError, RuntimeError, ValueError):
            self._set_status("warning", "Cannot open", "Use Browse to choose a local folder.")

    def _browse_out(self) -> None:
        initial = str(resolve_output_dir(self.var_out.get().strip() or "downloads", APP_DIR))
        selected = filedialog.askdirectory(initialdir=initial, title="Select output folder")
        if selected:
            self.var_out.set(selected)


    def _clear_log(self) -> None:
        self.has_current_plan = False
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.configure(state="disabled")
        self.btn_clear_log.pack_forget()
        self.btn_verify_age.pack_forget()
        self.btn_offline.pack_forget()
        self.btn_access.pack_forget()
        self.btn_studio.pack_forget()
        self.activity_heading.configure(text="Activity")
        self.activity_empty.place(x=11, y=7)


    def _log(self, msg: str, tag: str = "") -> None:
        self.txt_log.configure(state="normal")
        self.activity_empty.place_forget()
        if not self.btn_clear_log.winfo_manager():
            self.btn_clear_log.pack(side="right", padx=(0, 8))
        self.txt_log.insert("end", msg + "\n", (tag,) if tag else ())
        # Bound widget memory during long playlists, without starving UI events.
        excess = int(self.txt_log.index("end-1c").split(".")[0]) - 2000
        if excess > 0:
            self.txt_log.delete("1.0", f"{excess + 1}.0")
        self.txt_log.see("end")
        self.txt_log.configure(state="disabled")


    def _poll_log_queue(self) -> None:
        if self._is_destroying:
            return
        if self._log_poll_after_id is not None:
            self.after_cancel(self._log_poll_after_id)
            self._log_poll_after_id = None
        self.poll_application()
        if self._is_destroying:
            return
        messages = self.log_queue.drain()
        if messages:
            self._log("\n".join(messages))
        progress, finished = self.worker_events.drain()
        if progress is not None and self.downloading and not self.cancel_event.is_set():
            percent, detail = format_progress(progress)
            if percent is not None:
                self.progress.stop()
                self.progress.configure(mode="determinate", value=percent)
            self.var_status_detail.set(detail)
        for operation, outcome in finished:
            if operation == "download":
                self._download_finished(*outcome)
            else:
                self._update_finished(*outcome)
        if self._close_when_idle and not (self.downloading or self.updating):
            self.destroy()
            return
        self._log_poll_after_id = self.after(100, self._poll_log_queue)


    def destroy(self) -> None:
        if self._is_destroying:
            return
        self._is_destroying = True
        self.cancel_upload_check()
        if hasattr(self, "browser_windows"):
            self.browser_windows.close()
        self.tips.hide()
        self.cancel_job_timer()
        self.cancel_idle_actions()
        if self.identity_timer is not None:
            self.after_cancel(self.identity_timer)
        if hasattr(self, "progress"):
            self.progress.stop()
        self.cancel_event.set()
        if self._log_poll_after_id is not None:
            try:
                self.after_cancel(self._log_poll_after_id)
            except Exception:
                pass
            self._log_poll_after_id = None
        super().destroy()

    def _request_close(self) -> None:
        if self.updating:
            self._set_status("running", "Updating", "Please wait for the tool update to finish before closing.")
            return
        if not self.confirm_edits():
            return
        if self.upload_check:
            # Chrome owns an already-started transfer. Do not trap the UI
            # behind an unresponsive browser provider on shutdown.
            self.destroy()
            return
        if self.downloading and self.own_job:
            choice = messagebox.askyesnocancel(APP_NAME, "Continue your download in the background?\n\n"
                                                "Yes — continue and close\nNo — stop my download and close\n"
                                                "Cancel — return", parent=self)
            if choice:
                self.destroy()
            elif choice is False:
                self._close_when_idle = True
                self._cancel_download()
            return
        self.destroy()

    def report_callback_exception(self, exc_type, exc_value, exc_traceback) -> None:
        # Exception messages can contain source URLs, private titles or local session paths.
        details = f"{exc_type.__name__} in GUI callback\n" + "".join(traceback.format_tb(exc_traceback))
        log_path = write_error_report(details, APP_DIR)
        self._log(details)
        self._set_status("error", "Interface error", "Check settings and retry.")
        messagebox.showerror("Unexpected error", f"Check settings and retry.\n\nDetails: {log_path or 'see log'}", parent=self)

    def _cancel_download(self) -> None:
        if not self.downloading or self.cancel_event.is_set() or (self.job and not self.own_job):
            return
        self.cancel_event.set()
        if self.upload_check:
            self.upload_check.cancel()
        self.progress.show_transfer(None)
        self._log("Stopping at the next safe point…")
        if self.job and self.own_job:
            self.send_cancel()
        self.btn_cancel.configure(state="disabled")
        self._set_status("warning", "Stopping", "Waiting for a safe stopping point…")


    def _collect_cfg_from_ui(self) -> AppConfig:
        out_dir = self.var_out.get().strip()
        if not out_dir:
            raise ValueError("Please select an output folder.")

        after = self.var_after.get().strip() or None
        parse_after_date(after)

        quality_label = self.var_quality.get().strip() or list(QUALITY_PRESETS.keys())[0]
        audio_label = self.var_audio_label.get().strip() or list(AUDIO_PRESETS.keys())[0]

        if quality_label not in QUALITY_PRESETS:
            quality_label = list(QUALITY_PRESETS.keys())[0]
        if audio_label not in AUDIO_PRESETS:
            audio_label = list(AUDIO_PRESETS.keys())[0]

        subs_enabled = bool(self.var_subs.get())
        subs_langs = [code for code, choice in self.sub_lang_vars.items() if choice.get()]
        if subs_enabled and not subs_langs:
            raise ValueError("Select at least one subtitle language in Options.")

        bitrate_label = (self.var_bitrate.get() or "").strip()
        if bitrate_label not in BITRATE_PRESETS_UI:
            bitrate_label = list(BITRATE_PRESETS_UI.keys())[0]

        label_to_code = {name: code for name, code in AUDIO_TRACK_LANGS_UI}

        return replace(
            self.cfg,
            out_dir=out_dir,
            after=after,
            subs=subs_enabled,
            subs_langs=subs_langs,
            open_folder_after=bool(self.var_open_folder.get()),
            quality_label=quality_label,
            audio_only=self.var_mode.get() == MODE_AUDIO,
            audio_label=audio_label,
            max_video_bitrate_kbps=BITRATE_PRESETS_UI.get(bitrate_label),
            audio_track_lang=label_to_code.get(self.var_audio_track.get(), "default"),
        )


    def _get_urls(self) -> list[str]:
        raw = self.txt_urls.get("1.0", "end").strip()
        if not raw:
            return []
        return [line.strip() for line in raw.splitlines() if line.strip()]


    def _update_start_button(self) -> None:
        state = "normal" if self._get_urls() and not (self.downloading or self.updating) else "disabled"
        self.btn_start.configure(state=state)
        self._show_draft()


    def _set_busy(self, busy: bool, *, refresh_status: bool = True) -> None:
        state = "disabled" if busy else "normal"
        text_state = "disabled" if busy else "normal"

        self.txt_urls.configure(state=text_state)
        self.ent_out.configure(state=state)
        self.ent_after.configure(state=state)
        self.btn_browse.configure(state=state)
        self.btn_save.configure(state=state)
        self.btn_update.configure(state=state)
        self.btn_clear_urls.configure(state=state)
        self.btn_paste.configure(state=state)
        self.btn_tab_options.configure(state=state)
        self.btn_scan.configure(state=state)
        self.btn_media.configure(state=state)
        self.btn_languages.configure(state=state)
        self.chk_subs.configure(state=state)
        self.chk_open_folder.configure(state=state)
        self.chk_dry.configure(state=state)

        self.profile_box.configure(state="disabled" if self.updating else "readonly")
        self.account_button.configure(state="normal" if self.account_revision and not self.updating else "disabled")
        if self.upload_check:
            self.profile_box.configure(state="disabled")
            self.account_button.configure(state="disabled")
        self.btn_settings.configure(state="disabled" if self.upload_check else "normal")
        self.btn_watch.configure(state="disabled" if self.upload_check else "normal")
        self.btn_jobs.configure(state="disabled" if self.upload_check else "normal")
        self.btn_upload.configure(state=state)
        self._refresh_mode_ui()
        self._refresh_subs_ui()
        if busy:
            self.btn_start.configure(state="disabled")
            self._show_draft()
        else:
            self._update_start_button()
        can_stop = self.downloading and (self.own_job or not self.job) and not self.cancel_event.is_set()
        self.btn_cancel.configure(state="normal" if can_stop else "disabled")

        if refresh_status:
            self._refresh_ready_state()


    def _start_download(self) -> None:
        if self.downloading or self.updating:
            return
        if self._age_retry and not self.prepare_age_retry():
            return
        try:
            op, args = self.request()
        except ValueError as exc:
            self._set_status("error", "Check settings", str(exc))
            return
        if args.get("subtitles"):
            self._log("Subtitles: " + ", ".join(SUB_LANG_SHORT_LABELS.get(code, code)
                                               for code in args["subtitles"]))
        self.submit(op, args)


    def _download_finished(self, kind: str, label: str, detail: str) -> None:
        self.downloading = False
        self.progress.stop()
        self.progress.configure(mode="determinate", value=100 if kind == "success" else 0)
        self._set_status(kind, label, detail)
        self._set_busy(False, refresh_status=False)


    def _start_update_tools(self) -> None:
        if self.downloading or self.updating:
            return

        self.invalidate_plan()
        self.updating = True
        self._set_busy(True, refresh_status=False)
        self.progress.configure(mode="indeterminate", value=0)
        self.progress.start(12)
        self._set_status("running", "Checking tools", "Checking available versions and locks…")
        self.call("tools_status", {"check": True}, self.show_plan)

    def show_plan(self, result):
        data = result.get("data") or {}
        lines = [f"{c['name']}: {c.get('installed')} → {c.get('available')}" for c in data.get("components", [])]
        self._log("\n".join(lines))
        if not data.get("plan_id"):
            self._update_finished("warning" if result.get("error") else "success", "Tool status", describe(result))
            return
        if not messagebox.askyesno("Install checked updates?", "\n".join(lines), parent=self):
            self._update_finished("idle", "No changes", "Update declined.")
            return
        import uuid
        self._set_status("running", "Updating", "Applying verified plan…")
        self.call("update_tools", {"plan_id": data["plan_id"], "wait_seconds": 0,
                                  "idempotency_key": uuid.uuid4().hex}, self.update_result)

    def update_result(self, result):
        if result.get("next"):
            self.call("job_status", result["next"]["arguments"], self.update_result)
            return
        legacy = (result.get("data") or {}).get("component")
        if legacy and not result.get("components"):
            self._log(f"{legacy} · {result['status']}")
        for component in result.get("components", []):
            old, new = component.get("before") or "unknown", component.get("after") or "unavailable"
            self._log(f"{component['name']} · {component['status']} · {old} → {new}")
            if component.get("error"):
                self._log(describe(component))
        self._update_finished("success" if result.get("exit_code") == 0 else "warning",
                              result["status"].title(), describe(result))

    def _update_finished(self, kind: str, label: str, detail: str) -> None:
        self.updating = False
        self.progress.stop()
        self.progress.configure(mode="determinate", value=100 if kind == "success" else 0)
        self._refresh_tool_status()
        self._set_status(kind, label, detail)
        self._set_busy(False, refresh_status=False)
        self._log("========================================")
