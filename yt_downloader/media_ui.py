"""GUI media draft and ephemeral per-URL catalogue selections."""
from __future__ import annotations

import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

from .automation_ui import describe, scroll_list, window
from .contracts import TOOLS, needs_age_check, validate_request
from .downloader import resolve_output_dir
from .app_paths import APP_DIR
from .presets import AUDIO_TRACK_LANGS_UI, QUALITY_PRESETS, BITRATE_PRESETS_UI, SUB_LANGS_UI, SUB_LANG_SHORT_LABELS
from .ui_view import MODE_AUDIO, MODE_VIDEO

VIDEO = {"video", "video_only"}
AUDIO = {"mp3", "m4a", "audio_original", "opus", "aac", "flac", "wav"}
FORMATS = {"M4A": "m4a", "MP3": "mp3", "Original audio": "audio_original", "Opus": "opus",
           "AAC": "aac", "FLAC": "flac", "WAV": "wav"}
FIELDS = TOOLS["download"]["inputSchema"]["properties"]


def bitrate(value):
    if value in BITRATE_PRESETS_UI:
        return BITRATE_PRESETS_UI[value]
    if value.isascii() and value.isdigit() and int(value) > 0:
        return int(value)
    raise ValueError("Choose a limit or enter a positive number in kbps, e.g. 5000.")


def page_body(parent):
    frame = ttk.Frame(parent, style="CardBody.TFrame", padding=14)
    frame.pack(fill="both", expand=True, padx=10, pady=10)
    return frame


def audio_label(track):
    lang = track.get("language") or "und"
    name = next((name for name, code in AUDIO_TRACK_LANGS_UI if code == lang), lang)
    parts = ["Unspecified language" if lang == "und" else name]
    role = track.get("role")
    if role and role != "unknown":
        parts.append(role.replace("_", " "))
    if track.get("default"):
        parts.append("default")
    if track.get("channels"):
        parts.append({1: "Mono", 2: "Stereo"}.get(track["channels"], f"{track['channels']} channels"))
    if track.get("dynamic_range_compression"):
        parts.append("DRC")
    return " · ".join(parts)


def audio_description(track):
    parts = [audio_label(track)]
    if track.get("dynamic_range_compression"):
        parts[-1] += " (reduced volume differences)"
    if track.get("codecs"):
        parts.append(" / ".join(c.upper() for c in track["codecs"]))
    return " · ".join(parts)


class Media:
    def refresh_audio_summary(self, *_):
        opts = self.media_options
        ids = self.probe_tracks.get("audio_track_ids")
        if ids:
            text = self.scanned_audio_summary
        elif opts.get("all_audio"):
            text = "All audio tracks"
        elif opts.get("audio_languages"):
            text = "Languages · " + ", ".join(opts["audio_languages"])
        else:
            text = "One track · " + self.var_audio_track.get()
        if not ids and opts.get("audio_kind", "any") != "any":
            text += " · " + opts["audio_kind"]
        self.audio_summary.set(text)
        if hasattr(self, "cmb_audio_track"):
            if ids and len(ids) == 1:
                self.cmb_audio_track.set(self.scanned_audio_label)
            else:
                self.cmb_audio_track.set(text if ids or opts.get("all_audio") or opts.get("audio_languages")
                                         else self.var_audio_track.get())

    def use_scanned_tracks(self, urls, selection):
        self.invalidate_plan()
        if any(t["type"] == "subtitle" for t in selection) and not self.var_subs.get():
            self.var_subs.set(True)
            self._refresh_subs_ui()
        self.probe_tracks = {}
        self.probe_urls = urls
        audio = []
        for track in selection:
            key = track["type"]
            if key == "video":
                self.probe_tracks["video_track_id"] = track["track_id"]
            else:
                self.probe_tracks.setdefault(key + "_track_ids", []).append(track["track_id"])
            if key == "audio":
                audio.append(track)
        if len(audio) == 1:
            self.scanned_audio_label = audio_label(audio[0])
            self.scanned_audio_summary = "Exact track · " + audio_description(audio[0])
        else:
            self.scanned_audio_summary = f"{len(audio)} exact audio tracks"
        self.refresh_audio_summary()

    def init_media(self):
        self.media_options = {}
        self.scanned_audio_summary = ""
        self.watch_value(self, self.var_quality, self.refresh_hint)
        self.cmb_audio.configure(values=list(FORMATS))
        def display_format(*_):
            self.cmb_audio.set(next((name for name, fmt in FORMATS.items() if fmt == self.var_audio_label.get()), "M4A"))
        def pick_audio(_event):
            self.var_audio_track.set(self.cmb_audio_track.get())
            self.audio_changed()
        self.watch_value(self, self.var_audio_label, display_format)
        self.watch_value(self, self.var_audio_track, self.refresh_audio_summary)
        self.cmb_audio.bind("<<ComboboxSelected>>", lambda _: self.var_audio_label.set(FORMATS[self.cmb_audio.get()]))
        self.cmb_audio_track.bind("<<ComboboxSelected>>", pick_audio)
        self.watch_value(self, self.var_mode, self.reset_tracks)
        self.watch_value(self, self.var_subs, self.subtitles_changed)
        for value in (self.var_quality, self.var_bitrate):
            self.watch_value(self, value, self.video_changed)
        for value in (self.var_audio_label, self.var_audio_track, self.var_out, self.var_after, self.var_dry):
            self.watch_value(self, value, self.invalidate_plan)
        self.txt_urls.bind("<<Modified>>", self.reset_tracks, add="+")
        for value in self.sub_lang_vars.values():
            self.watch_value(self, value, self.subtitles_changed)

    def subtitles_changed(self, *_):
        self.clear_track_choice("subtitle_track_ids", "subtitle")

    def video_changed(self, *_):
        self.clear_track_choice("video_track_id", "video")

    def clear_track_choice(self, key, label):
        self.invalidate_plan()
        if self.probe_tracks.pop(key, None):
            self._log(f"Exact {label} selection cleared. Using the new settings.")
        if not self.probe_tracks:
            self.probe_urls = ()

    def reset_tracks(self, *_):
        self.invalidate_plan()
        if self.probe_tracks:
            self.probe_tracks.clear()
            self.probe_urls = ()
            self._log("Track overrides cleared. Scan the current selection again.")
        self.refresh_audio_summary()

    def audio_changed(self, *_):
        self.invalidate_plan()
        self.probe_tracks.pop("audio_track_ids", None)
        if not self.probe_tracks:
            self.probe_urls = ()
        for key in ("audio_languages", "all_audio", "audio_kind"):
            self.media_options.pop(key, None)
        self.refresh_audio_summary()

    def refresh_hint(self, *_):
        limit = QUALITY_PRESETS.get(self.var_quality.get())
        fallback = self.media_options.get("fallback", "auto")
        ladder = [h for h in QUALITY_PRESETS.values() if h and limit and h <= limit]
        if fallback == "exact":
            ladder = ladder[:1]
        if len(ladder) > 1:
            hint = " → ".join(f"{h}p" for h in ladder)
        elif ladder:
            hint = f"Only {ladder[0]}p" if fallback == "exact" else f"Up to {ladder[0]}p"
        else:
            hint = "Use the highest available quality."
        self.quality_hint.set(hint)

    def load_media(self, values, remembered):
        self.media_options = dict(values)
        self.var_out.set(values.get("output") or "downloads")
        self.var_after.set(values.get("after", ""))
        self.var_open_folder.set(values.get("open_folder_after", False))
        mode = values.get("mode", "video")
        self.var_mode.set(MODE_AUDIO if mode in AUDIO else mode)
        self.var_audio_label.set(mode if mode in AUDIO else "m4a")
        self.var_quality.set(next((label for label, h in QUALITY_PRESETS.items()
                                   if values.get("quality") == (f"{h}p" if h else "best")), next(iter(QUALITY_PRESETS))))
        limit = values.get("bitrate_kbps")
        self.var_bitrate.set(next((label for label, b in BITRATE_PRESETS_UI.items() if b == limit), str(limit)))
        lang = (values.get("audio_languages") or [values.get("audio_lang", "default")])[0]
        self.var_audio_track.set(next((label for label, code in self.audio_choices.items() if code == lang), lang))
        self.var_subs.set(bool(values.get("subtitles") or values.get("all_subtitles")))
        for code, choice in self.sub_lang_vars.items():
            choice.set(code in (values.get("subtitles") or remembered))
        self.refresh_audio_summary()
        self._refresh_mode_ui()
        self._refresh_subs_ui()
        self._refresh_ready_state()
        self.refresh_hint()

    def media_values(self, *, exact_subtitles=False):
        if self.profile_blocked:
            raise ValueError("Reload a valid profile in Settings.")
        args = dict(self.media_options)
        mode = self.var_mode.get()
        args["mode"] = self.var_audio_label.get() if mode == MODE_AUDIO else mode
        output = self.var_out.get().strip()
        if not output:
            raise ValueError("Select an output folder.")
        args["output"] = str(resolve_output_dir(output, APP_DIR))
        after = self.var_after.get().strip()
        if after:
            args["after"] = datetime.strptime(after.replace("-", ""), "%Y%m%d").date().isoformat()
        else:
            args.pop("after", None)
        if mode in VIDEO:
            height = QUALITY_PRESETS[self.var_quality.get()]
            args["quality"] = f"{height}p" if height else "best"
            if not height:
                args.pop("fallback", None)
            limit = bitrate(self.var_bitrate.get().strip())
            if limit:
                args["bitrate_kbps"] = limit
            else:
                args.pop("bitrate_kbps", None)
        else:
            for field in ("quality", "fallback", "container", "video_codec", "max_fps", "dynamic_range", "bitrate_kbps"):
                args.pop(field, None)
        if mode in ("video_only", "subtitles"):
            for name in tuple(args):
                if name.startswith("audio_") or name in ("strict_language", "all_audio", "channels", "sample_rate_hz"):
                    del args[name]
        elif args.get("audio_languages") or args.get("all_audio"):
            args.pop("audio_lang", None)
        else:
            args["audio_lang"] = self.audio_choices.get(self.var_audio_track.get(), "default")
        if mode != "video":
            args.pop("audio_layout", None)
        if mode != MODE_AUDIO or args["mode"] == "audio_original":
            for field in ("channels", "sample_rate_hz", "audio_bitrate_kbps"):
                args.pop(field, None)
        if args["mode"] in ("flac", "wav"):
            args.pop("audio_bitrate_kbps", None)
        if mode not in VIDEO:
            args.pop("subtitle_layout", None)
        if self.var_subs.get() or mode == "subtitles":
            if not args.get("all_subtitles"):
                args["subtitles"] = [c for c, v in self.sub_lang_vars.items() if v.get()]
                if not args["subtitles"] and not exact_subtitles:
                    raise ValueError("Choose a language below Include subtitles or turn subtitles off.")
        else:
            args["subtitles"] = []
            for key in ("all_subtitles", "subtitle_source", "subtitle_format", "subtitle_layout", "strict_subtitles"):
                args.pop(key, None)
        return {key: value for key, value in args.items() if key in FIELDS}

    def media_panel(self):
        top = window(self, "Media preferences", "730x540")
        top.grab_set()
        body = page_body(top)
        ttk.Label(body, text=self.display_name.get(), style="SectionTitle.TLabel").pack(anchor="w")
        tabs = ttk.Frame(body, style="CardBody.TFrame")
        tabs.pack(fill="x", pady=6)
        action = ttk.Frame(body, style="CardBody.TFrame")
        action.pack(side="bottom", fill="x", pady=6)
        panel = ttk.Frame(body, style="CardBody.TFrame")
        panel.pack(fill="both", expand=True)
        mode = self.var_mode.get()
        values = dict(self.media_options)
        selected = {c for c, v in self.sub_lang_vars.items() if v.get()}
        audio = list(values.get("audio_languages", []))
        if not audio:
            code = self.audio_choices.get(self.var_audio_track.get())
            if code not in ("default", "original", None):
                audio.append(code)
        initial_audio = audio.copy()
        checkboxes = {}
        fields = {}
        current = None

        def collect():
            for key, var in fields.items():
                text = var.get().strip()
                if not text:
                    values.pop(key, None)
                elif isinstance(FIELDS[key].get("enum", [""])[0], int) or FIELDS[key].get("type") == "integer":
                    values[key] = int(text)
                else:
                    values[key] = text
            for key, var in checkboxes.items():
                if var.get():
                    values[key] = True
                else:
                    values.pop(key, None)

        def field(name, label):
            row = ttk.Frame(panel, style="CardBody.TFrame")
            row.pack(fill="x", pady=4)
            ttk.Label(row, text=label, width=22).pack(side="left")
            var = fields[name] = tk.StringVar(top, values.get(name, ""))
            options = FIELDS[name].get("enum")
            if options:
                ttk.Combobox(row, textvariable=var, values=["", *options], state="readonly").pack(side="left", fill="x", expand=True)
            else:
                ttk.Entry(row, textvariable=var).pack(side="left", fill="x", expand=True)

        def check(name, label):
            var = checkboxes[name] = tk.BooleanVar(top, values.get(name, False))
            ttk.Checkbutton(panel, text=label, variable=var).pack(anchor="w")

        def choose(kind):
            nonlocal current
            try:
                collect()
            except ValueError:
                messagebox.showwarning("Number required", "Enter a whole number or leave the field blank.", parent=top)
                return
            current = kind
            fields.clear()
            checkboxes.clear()
            for item in panel.winfo_children():
                item.destroy()
            if kind == "Video":
                field("fallback", "Lower quality")
                field("container", "Container")
                field("video_codec", "Video codec")
                field("max_fps", "Maximum FPS")
                field("dynamic_range", "Dynamic range")
            elif kind == "Format":
                field("audio_bitrate_kbps", "Audio bitrate (kbps)")
                field("sample_rate_hz", "Sample rate (Hz)")
                field("channels", "Channels")
            elif kind == "Files":
                field("on_exists", "Existing files")
                field("folder_template", "Folder pattern")
                field("file_template", "Filename pattern")
                field("retries", "Retries")
                field("fragment_retries", "Fragment retries")
                field("concurrent_fragments", "Parallel fragments")
            else:
                is_audio = kind == "Audio"
                if is_audio:
                    field("audio_kind", "Role")
                    field("audio_layout", "Multiple tracks")
                    check("all_audio", "All audio tracks")
                    check("strict_language", "Require selected language")
                else:
                    field("subtitle_source", "Source")
                    field("subtitle_format", "Format")
                    field("subtitle_layout", "Destination")
                    check("all_subtitles", "All subtitle tracks")
                    check("strict_subtitles", "Require all requested subtitles")
                query = tk.StringVar(top)
                code_list = []

                def toggle(code):
                    target = audio if is_audio else selected
                    if code in target:
                        target.remove(code)
                    elif is_audio:
                        audio.append(code)
                    else:
                        selected.add(code)
                    refresh()

                pinned = ttk.Frame(panel, style="CardBody.TFrame")
                pinned.pack(fill="x", pady=4)
                for idx, (_, code) in enumerate(SUB_LANGS_UI):
                    ttk.Button(pinned, text=SUB_LANG_SHORT_LABELS[code], width=5, style="Secondary.TButton",
                               command=lambda code=code: toggle(code)).grid(row=idx // 5, column=idx % 5, padx=2, pady=1)
                ttk.Entry(panel, textvariable=query).pack(fill="x")
                box = scroll_list(panel, 3)
                label = ttk.Label(panel, style="Muted.TLabel", wraplength=560)
                label.pack(fill="x")

                def refresh(*_):
                    code_list.clear()
                    box.delete(0, "end")
                    for name, code in self.audio_choices.items():
                        if (code in self.sub_lang_vars and code not in SUB_LANG_SHORT_LABELS
                                and query.get().casefold() in name.casefold()):
                            code_list.append(code)
                            box.insert("end", name)
                    label.configure(text="Selected  ·  " + (" → ".join(audio) if is_audio else ", ".join(sorted(selected))))

                def toggle_current(event):
                    if box.curselection():
                        toggle(code_list[box.curselection()[0]])
                    return "break"
                box.bind("<Return>", toggle_current)
                box.bind("<Double-Button-1>", toggle_current)
                self.watch_value(box, query, refresh)
                refresh()

        def apply():
            try:
                collect()
            except ValueError:
                messagebox.showerror("Advanced", "Check the numeric fields.", parent=top)
                return
            if len(audio) > 16 or len(selected) > 32:
                messagebox.showerror("Track limit", "Choose up to 16 audio tracks and 32 subtitle tracks.", parent=top)
                return
            values.pop("audio_lang", None)
            if len(audio) > 1:
                values["audio_languages"] = audio
            else:
                values.pop("audio_languages", None)
            if audio != initial_audio:
                self.var_audio_track.set(next((k for k, v in self.audio_choices.items()
                                               if audio and v == audio[0]), next(iter(self.audio_choices))))
            if values.get("all_audio"):
                for key in ("audio_languages", "audio_kind", "strict_language"):
                    values.pop(key, None)
            def changed(*keys):
                return any(values.get(k) != self.media_options.get(k) for k in keys)

            if audio != initial_audio or changed("all_audio", "audio_kind", "strict_language"):
                self.clear_track_choice("audio_track_ids", "audio")
            if changed("all_subtitles", "subtitle_source", "strict_subtitles"):
                self.subtitles_changed()
            if changed("video_codec", "max_fps", "dynamic_range", "fallback"):
                self.video_changed()
            if self.media_options != values:
                self.invalidate_plan()
            self.media_options = values
            if values.get("all_subtitles") and not self.var_subs.get():
                self.var_subs.set(True)
            for code, var in self.sub_lang_vars.items():
                if var.get() != (code in selected):
                    var.set(code in selected)
            self._refresh_subs_ui()
            self.refresh_hint()
            self.refresh_audio_summary()
            top.destroy()

        for page, active in (("Video", mode in VIDEO), ("Audio", mode not in ("video_only", "subtitles")),
                             ("Format", mode == MODE_AUDIO), ("Subtitles", True), ("Files", True)):
            ttk.Button(tabs, text=page, command=lambda page=page: choose(page), style="Secondary.TButton",
                       state="normal" if active else "disabled").pack(side="left", padx=3)
        ttk.Button(action, text="Apply", command=apply, style="Primary.TButton").pack(side="right")
        ttk.Button(action, text="Cancel", command=top.destroy).pack(side="right", padx=8)
        choose("Video" if mode in VIDEO else "Audio" if mode == MODE_AUDIO else "Subtitles")

    def preview(self):
        if self._age_retry and not self.prepare_age_retry():
            return
        try:
            op, args = self.request()
        except ValueError as exc:
            self._set_status("error", "Check settings", str(exc))
            return
        self.submit(op, dict(args, dry_run=True))

    def probe_panel(self, multiple=False):
        urls = tuple(self._get_urls())
        if not urls:
            self._set_status("warning", "Scan tracks", "Paste a link first.")
            return
        mode = self.var_mode.get()
        single = mode == MODE_AUDIO and len(urls) == 1 and not multiple
        top = window(self, f"Tracks · {self.display_name.get()} · {self.identity.get()}", "820x550")
        self.private_windows.add(top)
        body = page_body(top)
        # Probe callbacks can outlive the window. Avoid retaining a Tk variable
        # in their recursive closure which can be collected on a worker thread.
        heading = ttk.Label(body, style="SectionTitle.TLabel")
        heading.pack(anchor="w")
        if single:
            help_text = "Select one audio track, then click Use track. Double-click a row to select and close."
        elif len(urls) > 1:
            help_text = "Compare languages here. Use Advanced to set preferences for all links."
        else:
            help_text = "Add tracks in order. The first audio track is the default."
        ttk.Label(body, text=help_text, style="Muted.TLabel",
                  wraplength=710).pack(anchor="w", pady=6)
        box = scroll_list(body)
        selection = []
        chosen = None if single else scroll_list(body, 3)
        row = ttk.Frame(body, style="CardBody.TFrame")
        row.pack(fill="x")
        rows = []

        def redraw():
            chosen.delete(0, "end")
            for item in selection:
                chosen.insert("end", "  " + item["description"])

        def add(event=None):
            if box.curselection() and len(urls) == 1:
                item = rows[box.curselection()[0]]
                if item not in selection:
                    if item["type"] == "video":
                        selection[:] = [t for t in selection if t["type"] != "video"]
                    selection.append(item)
                    redraw()
            return "break"

        def move(delta):
            if chosen.curselection():
                i = chosen.curselection()[0]
                item = selection.pop(i)
                j = min(max(i + delta, 0), len(selection))
                if delta:
                    selection.insert(j, item)
                redraw()
                if selection:
                    chosen.selection_set(min(j, len(selection) - 1))
            return "break"

        def apply(event=None):
            if tuple(self._get_urls()) != urls:
                heading.configure(text="Links changed. Scan again.")
                return
            if self.var_mode.get() != mode:
                heading.configure(text="Mode changed. Scan again.")
                return
            if single:
                if not box.curselection():
                    heading.configure(text="Select an audio track first.")
                    return "break"
                selection[:] = [rows[box.curselection()[0]]]
            self.use_scanned_tracks(urls, selection)
            self._log(f"Exact tracks · {self.display_name.get()} · {self.identity.get()}: " +
                      ", ".join(t["description"] for t in selection))
            top.destroy()
            return "break"

        def restart(multi=False):
            top.destroy()
            self.probe_panel(multi)

        def probe(index=0, cursor=None):
            if not top.winfo_exists() or tuple(self._get_urls()) != urls:
                return
            heading.configure(text=f"Checking {index + 1} of {len(urls)} …")
            def loaded(result):
                if not top.winfo_exists():
                    return
                if tuple(self._get_urls()) != urls:
                    heading.configure(text="Links changed. Scan again.")
                    return
                data = result.get("data") or {}
                if result.get("error"):
                    heading.configure(text=describe(result), wraplength=700)
                    if result["error"].get("code") == "AUTH_REQUIRED":
                        def access_settings():
                            top.destroy()
                            self.settings_window("YouTube")
                        ttk.Button(body, text="YouTube access", style="Primary.TButton",
                                   command=access_settings).pack(before=box.master, anchor="w", pady=6)
                    if needs_age_check(result["error"]):
                        ttk.Button(body, text="Verify age on Google", style="Secondary.TButton",
                                   command=self.open_age_check).pack(before=box.master, anchor="w", pady=6)
                    return
                for item in data["tracks"]:
                    if len(urls) == 1:
                        if mode in (MODE_AUDIO, "subtitles") and item["type"] == "video":
                            continue
                        if mode in ("video_only", "subtitles") and item["type"] == "audio":
                            continue
                    if single and item["type"] != "audio":
                        continue
                    if item["type"] == "audio":
                        text = "Audio · " + audio_description(item)
                    else:
                        text = "   ·   ".join(str(item.get(k)) for k in ("type", "language", "role", "source",
                                                "height", "fps", "codec", "track_id") if item.get(k))
                    prefix = len(rows) + 1 if single else index + 1
                    box.insert("end", f" {prefix}    {text}")
                    rows.append(dict(item, description=text))
                if data.get("next_cursor"):
                    probe(index, data["next_cursor"])
                elif index + 1 < len(urls):
                    probe(index + 1)
                else:
                    if single:
                        if not rows:
                            heading.configure(text="No audio tracks found. Check the link or scan again.")
                            return
                        if len(rows) == 1:
                            box.selection_set(0)
                        heading.configure(text=f"Choose one audio track ({len(rows)} available)")
                        return
                    heading.configure(text=f"{len(rows)} tracks   ·   {self.profile}   ·   {self.identity.get()}")
            args = dict(self.access(), url=urls[index])
            if cursor:
                args["cursor"] = cursor
            self.call("probe", args, loaded)

        if single:
            box.bind("<Return>", apply)
            box.bind("<Double-Button-1>", apply)
            ttk.Button(row, text="Use track", command=apply, style="Primary.TButton").pack(side="right")
            ttk.Button(row, text="Rescan", command=restart, style="Secondary.TButton").pack(side="left")
            ttk.Button(row, text="Multiple tracks", command=lambda: restart(True),
                       style="Secondary.TButton").pack(side="left", padx=6)
            probe()
            return
        box.bind("<Return>", add)
        box.bind("<Double-Button-1>", add)
        chosen.bind("<Delete>", lambda _: move(0))
        for delta, key in ((-1, "Up"), (1, "Down")):
            chosen.bind(f"<Alt-{key}>", lambda _, d=delta: move(d))
        for label, fn in (("Add", add), ("Up", lambda: move(-1)), ("Down", lambda: move(1)),
                          ("Remove", lambda: move(0)), ("Rescan", lambda: restart(multiple)), ("Use tracks", apply)):
            ttk.Button(row, text=label, command=fn, style="Secondary.TButton").pack(side="left", padx=3)
        probe()
