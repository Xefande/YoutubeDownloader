"""Tk widget tree and rendering, separated from application orchestration.

App supplies the event handlers referenced while building the view.
This presentation base never imports the downloader or performs I/O.
"""
from __future__ import annotations

import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from . import __version__
from .branding import APP_NAME
from .presets import AUDIO_PRESETS, AUDIO_TRACK_LANGS_UI, BITRATE_PRESETS_UI, QUALITY_PRESETS, SUB_LANGS_UI, SUB_LANG_SHORT_LABELS
from .ui_theme import COLORS, configure_styles
from .ui_help import install_tips

MODE_VIDEO = "video"
MODE_AUDIO = "audio"


class TransferBar(ttk.Progressbar):
    """Keep the actual byte fraction visible while a moving highlight signals activity."""

    def __init__(self, parent):
        super().__init__(parent, mode="determinate", style="Transfer.Horizontal.TProgressbar")
        self.highlight = tk.Frame(self, bg="#B3FFF0", bd=0, takefocus=False)
        self._pulse_timer = None

    def show_transfer(self, percent):
        if percent is None:
            if str(self.cget("mode")) != "indeterminate":
                self.stop()
                self.configure(mode="indeterminate", value=0)
                self.start(16)
            return
        if str(self.cget("mode")) != "determinate":
            self.stop()
        self.configure(mode="determinate", value=percent)
        if self._pulse_timer is None:
            self._pulse()

    def _pulse(self):
        # The highlight only runs across bytes already received. Never advance
        # the numeric value on a timer or pretend a stalled download grew.
        filled = int(self.winfo_width() * float(self.cget("value")) / 100)
        width = min(34, filled // 3)
        if width >= 2:
            offset = int((time.monotonic() % 1.35) / 1.35 * (filled - width))
            self.highlight.place(x=offset, y=1, width=width, relheight=1, height=-2)
        else:
            # At the first few bytes a full-width pulse would imply progress.
            # Blink the leading edge until there is space for the highlight.
            if time.monotonic() % 1 < .55:
                self.highlight.place(x=0, y=1, width=4, relheight=1, height=-2)
            else:
                self.highlight.place_forget()
        self._pulse_timer = self.after(40, self._pulse)

    def stop(self):
        if self._pulse_timer is not None:
            self.after_cancel(self._pulse_timer)
            self._pulse_timer = None
        self.highlight.place_forget()
        super().stop()


class AppView(tk.Tk):
    def _build_ui(self) -> None:
        configure_styles(self)

        viewport = tk.Canvas(self, highlightthickness=0, bg=COLORS["bg"])
        scroll = ttk.Scrollbar(self, orient="vertical", command=viewport.yview)
        viewport.pack(fill="both", expand=True)

        def scroll_changed(first, last):
            if float(first) <= 0 and float(last) >= 1:
                if scroll.winfo_manager():
                    scroll.pack_forget()
            elif not scroll.winfo_manager():
                scroll.pack(side="right", fill="y", before=viewport)
            scroll.set(first, last)

        viewport.configure(yscrollcommand=scroll_changed)
        root = ttk.Frame(viewport, padding=(20, 12, 20, 8), style="App.TFrame")
        sheet = viewport.create_window(0, 0, window=root, anchor="nw")

        def resize(event=None):
            height = max(viewport.winfo_height(), root.winfo_reqheight())
            viewport.itemconfigure(sheet, width=viewport.winfo_width(), height=height)
            viewport.configure(scrollregion=(0, 0, viewport.winfo_width(), height))

        def focus(event):
            if event.widget.winfo_toplevel() != self:
                return
            y = event.widget.winfo_rooty() - root.winfo_rooty()
            end = y + event.widget.winfo_height()
            if y < viewport.canvasy(0):
                viewport.yview_moveto(y / root.winfo_height())
            elif end > viewport.canvasy(viewport.winfo_height()):
                viewport.yview_moveto((end - viewport.winfo_height()) / root.winfo_height())

        root.bind("<Configure>", resize)
        viewport.bind("<Configure>", resize)
        self.bind("<FocusIn>", focus, add="+")
        self.bind("<MouseWheel>", lambda e: viewport.yview_scroll(-int(e.delta / 120), "units")
                  if not isinstance(e.widget, (tk.Text, ttk.Combobox, tk.Listbox)) else None)

        root.columnconfigure(0, weight=1)
        root.rowconfigure(3, weight=1)
        self._build_header(root)
        self._build_source(root)
        main = ttk.Frame(root, style="App.TFrame")
        main.grid(row=2, column=0, sticky="ew")
        main.columnconfigure(0, weight=3, uniform="columns")
        main.columnconfigure(1, weight=2, uniform="columns")
        self._build_middle(main)
        self._build_destination(main)
        self._build_status()
        self._build_details(root)
        self._compact = None

        def density(event):
            compact = event.height < 745
            if self._compact == compact:
                return
            self._compact = compact
            root.configure(padding=(16, 5, 16, 2) if compact else (20, 12, 20, 8))
            gap = 6 if compact else 12
            for panel in (self.source_card, self.middle, self.dest_card):
                panel.configure(pady=5 if compact else 12)
            self.lbl_logo.master.grid_configure(pady=(0, gap))
            self.source_card.grid_configure(pady=(0, gap))
            self.details.grid_configure(pady=(gap, 0))
            self.details.configure(pady=3 if compact else 9)
            self.txt_urls.configure(pady=4 if compact else 8)
            self.lbl_status_detail.configure(wraplength=self._detail_width)
            self.middle_body.grid_configure(pady=(6 if compact else 12, 0))
            self.queue_idle_action(resize)

        viewport.bind("<Configure>", density, add="+")
        # Wrapping status text can lower the requested page height without
        # resizing the enclosing canvas item. Recompute it once grid settles.
        self.lbl_status_detail.bind("<Configure>", lambda _: self.queue_idle_action(resize))

        def fit_columns(event):
            # Large system fonts can make the checkboxes wider than half a window.
            stack = event.width < self.middle.winfo_reqwidth() + self.dest_card.winfo_reqwidth() + 16
            if stack == self._narrow:
                return
            self._narrow = stack
            if stack:
                main.columnconfigure(0, weight=1, uniform="")
                main.columnconfigure(1, weight=0, uniform="")
                self.middle.grid_configure(padx=0)
                self.dest_card.grid_configure(row=1, column=0, padx=0, pady=(8, 0))
            else:
                main.columnconfigure(0, weight=3, uniform="columns")
                main.columnconfigure(1, weight=2, uniform="columns")
                self.middle.grid_configure(padx=(0, 6))
                self.dest_card.grid_configure(row=0, column=1, padx=(6, 0), pady=0)

        self._narrow = False
        main.bind("<Configure>", fit_columns)
        self._bind_shortcuts()
        for value in (self.var_mode, self.var_dry, self.var_out, self.var_quality, self.var_subs,
                      self.var_audio_label, self.var_after):
            self.watch_value(self, value, self._show_draft)

        self._idle_actions = {}
        self.tips = install_tips(self)
        self.queue_idle_action(self.txt_urls.focus_set)

    @staticmethod
    def watch_value(owner, variable, callback):
        # Variable.trace_add registers Tcl commands independently of widget
        # bindings. Delete the command while its owning interpreter is alive.
        token = variable.trace_add("write", callback)

        def release(event):
            if event.widget is owner:
                variable.trace_remove("write", token)

        owner.bind("<Destroy>", release, add="+")

    def queue_idle_action(self, callback):
        # A second Tk root can pump Tcl events after this window has closed.
        if self._is_destroying or callback in self._idle_actions:
            return

        def run():
            self._idle_actions.pop(callback, None)
            if not self._is_destroying:
                callback()

        self._idle_actions[callback] = self.after_idle(run)

    def cancel_idle_actions(self):
        for timer in self._idle_actions.values():
            self.after_cancel(timer)
        self._idle_actions.clear()


    def _build_header(self, parent):
        bar = ttk.Frame(parent, style="App.TFrame")
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        bar.columnconfigure(1, weight=1)
        self.lbl_logo = ttk.Label(bar, image=self.header_logo, style="Title.TLabel")
        self.lbl_logo.grid(row=0, column=0, padx=(0, 12))
        title = ttk.Frame(bar, style="App.TFrame")
        title.grid(row=0, column=1, sticky="w")
        self.lbl_title = ttk.Label(title, text=APP_NAME, style="Title.TLabel")
        self.lbl_title.pack(anchor="w")
        version = f"Version {__version__}"
        if self.isolated_profiles:
            version += "  ·  Isolated profiles"
        elif not getattr(sys, "frozen", False):
            version += "  ·  Development"
        self.lbl_version = ttk.Label(title, text=version, style="AppMuted.TLabel")
        self.lbl_version.pack(anchor="w")

        self.profile_box = ttk.Combobox(bar, state="readonly", width=20, takefocus=True)
        self.profile_box.grid(row=0, column=3, padx=(10, 12))
        self.profile_box.bind("<<ComboboxSelected>>", self.pick_profile)
        self.identity = tk.StringVar(self, "Guest")
        self.use_account = tk.BooleanVar(self)
        self.account_button = ttk.Checkbutton(bar, text="Use YouTube account", variable=self.use_account,
                                               command=self.toggle_account, style="Access.TCheckbutton")
        self.account_button.grid(row=0, column=5, padx=(0, 12))
        self.account_button.grid_remove()
        self.channel_hint = ttk.Label(bar, text="Channel linked\nPublic access", style="AppMuted.TLabel")
        self.channel_hint.grid(row=0, column=5, padx=(0, 12))
        self.channel_hint.grid_remove()
        self.btn_settings = ttk.Button(bar, text="Settings", command=self.settings_window, style="Secondary.TButton")
        self.btn_settings.grid(row=0, column=6)
        self.btn_guides = ttk.Button(bar, text="Guides", command=self.show_guides, style="Secondary.TButton")
        self.btn_guides.grid(row=0, column=7, padx=(8, 0))
        ttk.Label(bar, text="Profile", style="AppMuted.TLabel").grid(row=0, column=2, sticky="e")

    @staticmethod
    def _card(parent, number, title):
        card = tk.Frame(parent, padx=16, pady=12, bg=COLORS["surface"], bd=0,
                        highlightthickness=1, highlightbackground=COLORS["line"])
        card.columnconfigure(0, weight=1)
        titlebar = ttk.Frame(card, style="CardBody.TFrame")
        titlebar.grid(row=0, column=0, sticky="ew")
        titlebar.columnconfigure(1, weight=1)
        tk.Label(titlebar, text=f"0{number}", font=("Segoe UI", 10, "bold"), anchor="center",
                 bg=COLORS["surface"], fg=COLORS["primary"], bd=0).grid(row=0, column=0, padx=(0, 10))
        ttk.Label(titlebar, text=title, style="SectionTitle.TLabel").grid(row=0, column=1, sticky="w")
        return card, titlebar

    def _build_source(self, parent):
        card, head = self._card(parent, "1", "Add YouTube links")
        self.source_card = card
        card.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        self.var_link_count = tk.StringVar(self)
        ttk.Label(head, textvariable=self.var_link_count, style="Muted.TLabel").grid(row=0, column=2, padx=10)
        self.btn_clear_urls = ttk.Button(head, text="Clear", command=self._clear_urls, style="Secondary.TButton")
        self.btn_clear_urls.grid(row=0, column=5)
        self.btn_upload = ttk.Button(head, text="Download my upload", command=self.open_studio,
                                     style="Secondary.TButton")
        self.btn_upload.grid(row=0, column=4, padx=(0, 8))
        self.btn_upload.grid_remove()
        self.btn_watch = ttk.Button(head, text="Watch on YouTube", command=self.watch_video,
                                    style="Secondary.TButton")
        self.btn_watch.grid(row=0, column=3, padx=(0, 8))
        self.btn_watch.grid_remove()
        row = ttk.Frame(card, style="CardBody.TFrame")
        row.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        row.columnconfigure(0, weight=1)
        self.txt_urls = tk.Text(row, height=4, width=12, undo=True, maxundo=40, wrap="none", takefocus=True,
                                bg=COLORS["field"], fg=COLORS["text"], insertbackground=COLORS["primary"],
                                selectbackground=COLORS["selection"], font=("Segoe UI", 10), bd=0,
                                highlightthickness=1, highlightbackground=COLORS["border"],
                                highlightcolor=COLORS["primary"], padx=11, pady=8)
        self.txt_urls.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(row, orient="vertical", command=self.txt_urls.yview, takefocus=False)
        scroll.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(row, orient="horizontal", command=self.txt_urls.xview, takefocus=False)
        def show_horizontal(first, last):
            if float(first) > 0 or float(last) < 1:
                horizontal.grid(row=1, column=0, sticky="ew")
            else:
                horizontal.grid_remove()
            horizontal.set(first, last)
        self.txt_urls.configure(yscrollcommand=scroll.set, xscrollcommand=show_horizontal)
        self.url_placeholder = tk.Label(self.txt_urls, text="Paste a YouTube link or add several, one per line.",
                                   bg=COLORS["field"], fg=COLORS["muted"], bd=0, font=("Segoe UI", 10))
        self.url_placeholder.bind("<Button-1>", lambda _: self.txt_urls.focus_set())
        self.txt_urls.bind("<<Modified>>", self._on_urls_modified)
        self.txt_urls.bind("<<Paste>>", lambda _: self.queue_idle_action(self._refresh_ready_state))
        self.txt_urls.bind("<Control-Return>", self._shortcut_start)
        self.txt_urls.bind("<Control-Shift-V>", lambda _: self._paste_shortcut())
        self.txt_urls.bind("<Tab>", lambda e: self._move_focus(e.widget.tk_focusNext()))
        self.txt_urls.bind("<Shift-Tab>", lambda e: self._move_focus(e.widget.tk_focusPrev()))
        self.btn_paste = ttk.Button(head, text="Paste links", command=self._paste_links, style="Paste.TButton")
        self.btn_paste.grid(row=0, column=6, padx=(8, 0))

    @staticmethod
    def _move_focus(target):
        if target:
            target.focus_set()
        return "break"

    def _build_middle(self, parent):
        self.middle, head = self._card(parent, "2", "Format & tracks")
        self.middle.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        self.btn_tab_setup = ttk.Button(head, text="Back to format", style="Secondary.TButton",
                                        command=lambda: self._select_middle_tab("setup"))
        self.btn_tab_options = ttk.Button(head, text="More options", style="Secondary.TButton",
                                          command=lambda: self._select_middle_tab("options"))
        self.btn_tab_setup.grid(row=0, column=2)
        self.btn_tab_options.grid(row=0, column=2)
        self.middle_body = ttk.Frame(self.middle, style="CardBody.TFrame")
        self.middle_body.grid(row=1, column=0, sticky="ew", pady=(9, 0))
        self.middle_body.columnconfigure(0, weight=1)
        self.setup_section = ttk.Frame(self.middle_body, style="CardBody.TFrame")
        self.options_section = ttk.Frame(self.middle_body, style="CardBody.TFrame")
        for frame in (self.setup_section, self.options_section):
            frame.grid(row=0, column=0, sticky="nsew")
        self._build_setup_content(self.setup_section)
        self._build_options_content(self.options_section)
        self._select_middle_tab("setup")

        language_line = ttk.Frame(self.middle, style="CardBody.TFrame")
        language_line.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.chk_subs = ttk.Checkbutton(language_line, text="Include subtitles", variable=self.var_subs,
                                        command=self._refresh_subs_ui)
        self.chk_subs.pack(side="left")
        self.btn_languages = ttk.Button(language_line, text="+ Languages",
                                         command=lambda: self.settings_window("Languages"), style="Mini.TButton")
        self.btn_languages.pack(side="right")
        self.subs_lang_frame = ttk.Frame(self.middle, style="CardBody.TFrame")
        self.subs_lang_frame.grid(row=3, column=0, sticky="ew", pady=(4, 0))
        for index, (_, code) in enumerate(SUB_LANGS_UI):
            self.subs_lang_frame.columnconfigure(index, weight=1, uniform="pinned")
            var = tk.BooleanVar(self)
            self.sub_lang_vars[code] = var
            button = ttk.Checkbutton(self.subs_lang_frame, text=SUB_LANG_SHORT_LABELS[code], variable=var,
                                     style="Pinned.TCheckbutton")
            button.grid(row=0, column=index, sticky="w")
            self.sub_lang_buttons.append(button)
        extras = ttk.Frame(self.middle, style="CardBody.TFrame")
        extras.grid(row=4, column=0, sticky="sew", pady=(8, 0))
        self.middle.rowconfigure(4, weight=1)
        self.btn_scan = ttk.Button(extras, text="Scan tracks", style="Secondary.TButton", command=self.probe_panel)
        self.btn_scan.pack(side="left")
        self.btn_save = ttk.Button(extras, text="Save to profile", command=self._save_config_from_ui, style="Secondary.TButton")
        self.btn_save.pack(side="right")

    def _select_middle_tab(self, tab):
        self._middle_tab = tab
        for key, button, frame in (("setup", self.btn_tab_setup, self.setup_section),
                                   ("options", self.btn_tab_options, self.options_section)):
            if key == tab:
                frame.grid()
                button.grid_remove()
            else:
                frame.grid_remove()
                button.grid()

    def _build_setup_content(self, parent):
        parent.columnconfigure(0, weight=1)
        self.var_mode = tk.StringVar(self, MODE_VIDEO)
        self.var_audio_only = tk.BooleanVar(self)
        modes = ttk.Frame(parent, style="CardBody.TFrame")
        modes.grid(row=1, column=0, sticky="ew")
        self.mode_buttons = []
        for col, (text, value) in enumerate((("Video + audio", MODE_VIDEO), ("Audio only", MODE_AUDIO),
                                               ("Video only", "video_only"), ("Subtitles", "subtitles"))):
            modes.columnconfigure(col, weight=1, uniform="format")
            btn = ttk.Radiobutton(modes, text=text, style="Mode.TRadiobutton", variable=self.var_mode,
                                  value=value, command=self._refresh_mode_ui)
            btn.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 4, 0))
            self.mode_buttons.append(btn)
        self.rdo_video, self.rdo_audio = self.mode_buttons[:2]
        self.var_quality = tk.StringVar(self)
        self.var_bitrate = tk.StringVar(self, next(iter(BITRATE_PRESETS_UI)))
        self.var_audio_label = tk.StringVar(self)
        self.var_audio_track = tk.StringVar(self, AUDIO_TRACK_LANGS_UI[0][0])
        self.quality_hint = tk.StringVar(self)

        self.audio_summary = tk.StringVar(self)
        self.format_fields = ttk.Frame(parent, style="CardBody.TFrame")
        self.format_fields.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        self.video_settings = ttk.Frame(self.format_fields, style="CardBody.TFrame")
        self.video_settings.columnconfigure(0, weight=3)
        self.video_settings.columnconfigure(1, weight=2)
        ttk.Label(self.video_settings, text="Video quality", style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(self.video_settings, text="Bitrate (kbps)", style="Muted.TLabel").grid(row=0, column=1, sticky="w")
        self.cmb_quality = ttk.Combobox(self.video_settings, textvariable=self.var_quality,
                                        values=list(QUALITY_PRESETS), state="readonly", width=10)
        self.cmb_quality.grid(row=1, column=0, sticky="ew", padx=(0, 10), pady=(3, 0))
        self.cmb_bitrate = ttk.Combobox(self.video_settings, textvariable=self.var_bitrate,
                                        values=list(BITRATE_PRESETS_UI), width=8)
        self.cmb_bitrate.grid(row=1, column=1, sticky="ew", pady=(3, 0))
        self.lbl_quality_hint = ttk.Label(parent, textvariable=self.quality_hint, style="Muted.TLabel", width=1)
        self.audio_hint = ttk.Label(parent, textvariable=self.audio_summary, style="Muted.TLabel", width=1)
        self.subs_hint = ttk.Label(parent, text="Choose subtitle languages below or use Scan tracks.",
                                   style="Muted.TLabel", width=1)

        self.audio_settings = ttk.Frame(self.format_fields, style="CardBody.TFrame")
        self.audio_settings.columnconfigure(0, weight=1)
        ttk.Label(self.audio_settings, text="Audio format", style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        self.cmb_audio = ttk.Combobox(self.audio_settings, width=10, state="readonly")
        self.cmb_audio.grid(row=1, column=0, sticky="ew", pady=(3, 0))

        self.track_settings = ttk.Frame(self.format_fields, style="CardBody.TFrame")
        self.track_settings.grid(row=0, column=1, sticky="ew", padx=(10, 0))
        self.track_settings.columnconfigure(0, weight=1)
        ttk.Label(self.track_settings, text="Audio track", style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        self.cmb_audio_track = ttk.Combobox(self.track_settings,
                                             values=[name for name, _ in AUDIO_TRACK_LANGS_UI],
                                             state="readonly", width=15)
        self.cmb_audio_track.grid(row=1, column=0, sticky="ew", pady=(3, 0))

    def _build_options_content(self, parent):
        parent.columnconfigure(1, weight=1)
        self.var_subs = tk.BooleanVar(self)
        self.var_dry = tk.BooleanVar(self)
        self.var_open_folder = tk.BooleanVar(self)
        ttk.Label(parent, text="Uploaded after").grid(row=0, column=0, sticky="w")
        self.var_after = tk.StringVar(self)
        self.ent_after = ttk.Entry(parent, textvariable=self.var_after, width=12)
        self.ent_after.grid(row=0, column=1, padx=(12, 0), sticky="ew")
        ttk.Label(parent, text="Use YYYY-MM-DD or YYYYMMDD. Leave blank for all dates.",
                  style="Muted.TLabel").grid(row=1, column=0, columnspan=2, sticky="w", pady=3)
        self.chk_dry = ttk.Checkbutton(parent, text="Check only · show the plan without saving files", variable=self.var_dry,
                                          command=self._refresh_ready_state)
        self.chk_dry.grid(row=2, column=0, columnspan=2, sticky="w")
        self.btn_media = ttk.Button(parent, text="Advanced media settings…", style="Secondary.TButton",
                                    command=self.media_panel)
        self.btn_media.grid(row=3, column=0, columnspan=2, sticky="w", pady=(8, 0))

    def _build_destination(self, parent):
        self.dest_card, head = self._card(parent, "3", "Save to")
        self.dest_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        self.dest_card.rowconfigure(4, weight=1)
        self.btn_output = ttk.Button(head, text="Open folder", command=self.open_output, style="Secondary.TButton")
        self.btn_output.grid(row=0, column=2, padx=(0, 8))
        self.btn_browse = ttk.Button(head, text="Browse…", command=self._browse_out, style="Secondary.TButton")
        self.btn_browse.grid(row=0, column=3)
        self.var_out = tk.StringVar(self)
        self.ent_out = ttk.Entry(self.dest_card, textvariable=self.var_out, width=12)
        self.ent_out.grid(row=1, column=0, sticky="ew", pady=(9, 0))
        self.folder_hint = tk.StringVar(self)
        ttk.Label(self.dest_card, textvariable=self.folder_hint, style="Muted.TLabel", width=1).grid(
            row=2, column=0, sticky="ew", pady=4)
        self.chk_open_folder = ttk.Checkbutton(self.dest_card, text="Open folder when finished", variable=self.var_open_folder)
        self.chk_open_folder.grid(row=3, column=0, sticky="w")

        self.export_hint = tk.StringVar(self)
        self.lbl_export_hint = ttk.Label(self.dest_card, textvariable=self.export_hint, style="Summary.TLabel",
                                          width=1, anchor="w")
        self.lbl_export_hint.grid(row=4, column=0, sticky="ew", pady=(8, 0))

    def _build_status(self):
        panel = self.dest_card
        block = ttk.Frame(panel, style="CardBody.TFrame")
        block.grid(row=5, column=0, sticky="ew", pady=(8, 0))
        block.columnconfigure(1, weight=1)
        self.lbl_status_badge = tk.Label(block, text="Ready", padx=8, pady=3, bd=0, font=("Segoe UI", 9, "bold"))
        self.lbl_status_badge.grid(row=0, column=0, sticky="w")
        self.var_status_detail = tk.StringVar(self)
        self.lbl_status_detail = ttk.Label(block, textvariable=self.var_status_detail, style="Muted.TLabel", width=1)
        self.lbl_status_detail.grid(row=0, column=1, sticky="ew", padx=(10, 0))
        self._detail_width = 250
        def reflow(event):
            self._detail_width = max(140, event.width - self.lbl_status_badge.winfo_reqwidth() - 12)
            self.lbl_status_detail.configure(wraplength=self._detail_width)
        block.bind("<Configure>", reflow)
        track = ttk.Frame(block, style="Subtle.TFrame", height=10)
        track.grid(row=1, column=0, sticky="ew", columnspan=2, pady=(8, 10))
        track.pack_propagate(False)
        self.progress = TransferBar(track)
        self.progress.pack(fill="both", expand=True)

        actions = ttk.Frame(block, style="CardBody.TFrame")
        actions.grid(row=2, column=0, columnspan=2, sticky="ew")
        actions.columnconfigure(1, weight=1)
        self.btn_preview = ttk.Button(actions, text="Check download", command=self.preview,
                                      style="Secondary.TButton")
        self.btn_preview.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.btn_cancel = ttk.Button(actions, text="Cancel", command=self._cancel_download,
                                     state="disabled", style="Secondary.TButton")
        self.btn_cancel.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.btn_cancel.grid_remove()
        self.btn_start = ttk.Button(actions, text="Download video", command=self._start_download, style="Primary.TButton",
                                    width=1)
        self.btn_start.grid(row=0, column=1, sticky="ew")
        self.btn_save_own = ttk.Button(actions, text="Download my upload", command=self.save_own_video,
                                       style="Primary.TButton", width=1)
        self.btn_save_own.grid(row=0, column=1, sticky="ew")
        self.btn_save_own.grid_remove()
        self.btn_viewer = ttk.Button(actions, text="Use account & retry", command=self.download_as_viewer,
                                     style="Primary.TButton", width=1)
        self.btn_viewer.grid(row=0, column=1, sticky="ew")
        self.btn_viewer.grid_remove()
        self._set_status("idle", "Ready", "Add a link to get started.")

    def _build_details(self, parent):
        details = tk.Frame(parent, bg=COLORS["surface"], bd=0, highlightthickness=1,
                           highlightbackground=COLORS["line"], padx=14, pady=5)
        self.details = details
        details.grid(row=3, column=0, sticky="nsew", pady=(12, 0))
        details.columnconfigure(0, weight=1)
        details.rowconfigure(1, weight=1)
        header = ttk.Frame(details, style="CardBody.TFrame")
        header.grid(row=0, column=0, sticky="ew")
        self.activity_heading = ttk.Label(header, text="Activity", style="SectionTitle.TLabel")
        self.activity_heading.pack(side="left")
        self.btn_jobs = ttk.Button(header, text="Jobs & files", style="Secondary.TButton", command=self.jobs_panel)
        self.btn_jobs.pack(side="right")
        self.btn_clear_log = ttk.Button(header, text="Clear log", command=self._clear_log, style="Secondary.TButton")
        self.btn_verify_age = ttk.Button(header, text="Verify age on Google", command=self.open_age_check,
                                         style="Secondary.TButton")
        self.btn_offline = ttk.Button(header, text="YouTube offline", command=self.open_offline,
                                      style="Secondary.TButton")
        self.btn_access = ttk.Button(header, text="YouTube access", style="Primary.TButton",
                                     command=self.open_download_access)
        self.btn_studio = ttk.Button(header, text="Open in Studio", style="Secondary.TButton",
                                     command=self.open_studio)

        log_shell = ttk.Frame(details, style="CardBody.TFrame")
        log_shell.grid(row=1, column=0, sticky="nsew", pady=(7, 0))
        log_shell.columnconfigure(0, weight=1)
        log_shell.rowconfigure(0, weight=1)
        self.txt_log = tk.Text(log_shell, height=1, width=12, takefocus=True, wrap="word", state="disabled",
                               bg=COLORS["field"], fg=COLORS["muted"], selectbackground=COLORS["selection"],
                               padx=9, pady=6, bd=0, highlightthickness=1, highlightbackground=COLORS["field"],
                               highlightcolor=COLORS["primary"], font=("Segoe UI", 10))
        self.txt_log.tag_configure("plan", foreground=COLORS["primary"], font=("Segoe UI", 10, "bold"))
        self.txt_log.tag_configure("live", foreground=COLORS["primary"])
        self.txt_log.tag_configure("attention", foreground=COLORS["warning_text"])
        self.txt_log.grid(row=0, column=0, sticky="nsew")
        scr = ttk.Scrollbar(log_shell, orient="vertical", command=self.txt_log.yview)
        scr.grid(row=0, column=1, sticky="ns")
        self.txt_log.configure(yscrollcommand=scr.set)

        tools = ttk.Frame(parent, style="App.TFrame")
        tools.grid(row=4, column=0, sticky="ew", pady=(5, 0))
        tools.columnconfigure(2, weight=1)
        self.btn_app_folder = ttk.Button(tools, text="Open app folder", style="Secondary.TButton",
                                         command=self.open_app_folder)
        self.btn_app_folder.grid(row=0, column=0, sticky="w")
        self.btn_docs_folder = ttk.Button(tools, text="Open guides folder", style="Secondary.TButton",
                                          command=lambda: self.open_app_folder("docs"))
        self.btn_docs_folder.grid(row=0, column=1, sticky="w", padx=8)
        self.var_tool_status = tk.StringVar(self)
        self.lbl_tool_status = tk.Label(tools, bd=0, padx=8, pady=3,
                                         anchor="w", font=("Segoe UI", 9), highlightthickness=0)
        self.btn_commands = ttk.Button(tools, text="AI & commands", style="Secondary.TButton",
                                       command=self.commands_panel)
        self.btn_commands.grid(row=0, column=2, sticky="w")
        self.lbl_tool_status.grid(row=0, column=3, sticky="e")
        self.btn_update = ttk.Button(tools, text="Update tools" if sys.platform == "win32" else "Update downloader",
                                     command=self._start_update_tools, style="Secondary.TButton")
        self.btn_update.grid(row=0, column=4, sticky="e", padx=(8, 0))
        self._refresh_tool_status()
        self.activity_empty = ttk.Label(log_shell, style="Empty.TLabel",
                                        text="Use Check download to see the available quality and files before saving.")
        self.activity_empty.place(x=11, y=7)
        self.activity_empty.bind("<Button-1>", lambda _: self.txt_log.focus_set())

    def _show_draft(self, *_):
        mode = self.var_mode.get()
        urls = self._get_urls()
        one_video = self.watch_target(urls)
        offer = self.studio_choice()
        viewer = self.viewer_choice()
        if one_video:
            self.btn_watch.grid()
        else:
            self.btn_watch.grid_remove()
        if (one_video and not self.channel_revision and not offer and not self.age_request_current(self._age_request)
                and sys.platform == "win32" and self.profile != "default" and not self.profile_blocked):
            self.btn_upload.configure(text="Check my upload" if self.var_dry.get() else "Download my upload")
            self.btn_upload.grid()
            self.btn_studio.pack_forget()
        else:
            self.btn_upload.grid_remove()
        dry = self.var_dry.get()
        buttons = {MODE_VIDEO: "Download video", MODE_AUDIO: "Download audio",
                   "video_only": "Download video only", "subtitles": "Download subtitles"}
        label = "Check only" if dry else buttons[mode]
        if self._compact and mode == "video_only" and not dry:
            label = "Video only"
        if self._age_retry:
            label = "Check with account" if dry else "Retry with account"
        self.btn_preview.configure(text="Check with account" if self._age_retry else "Check download")
        height = QUALITY_PRESETS.get(self.var_quality.get())
        fmt = self.var_audio_label.get()
        summary = {MODE_VIDEO: "Video with sound", MODE_AUDIO: "Original audio" if fmt == "audio_original" else fmt.upper() + "  ·  Audio only",
                   "video_only": "Video without sound", "subtitles": "Subtitles only"}[mode]
        if mode in (MODE_VIDEO, "video_only"):
            summary += f"  ·  Up to {height}p" if height else "  ·  Best quality"
        if self.var_subs.get() and mode != "subtitles":
            summary += "  ·  Subtitles"
        if self.var_after.get().strip():
            summary += "  ·  Date filter"
        self.export_hint.set("Check only  ·  No files saved" if dry else summary)
        self.btn_tab_options.configure(text="Options active" if dry or self.var_after.get().strip() else "More options")
        if self.downloading:
            label = "Checking…" if self.checking_download else "Working…"
        self.btn_viewer.grid_remove()
        self.btn_save_own.grid_remove()
        if offer or viewer:
            if viewer:
                self.btn_viewer.grid()
            else:
                self.export_hint.set("Studio MP4  ·  Original audio  ·  No extra tracks")
                self.btn_save_own.grid()
            self.btn_start.configure(text="Retry as guest" if viewer else "Retry",
                                     style="Secondary.TButton", width=13 if viewer else 8)
            self.btn_start.grid_configure(column=0, padx=(0, 8))
        else:
            self.btn_start.grid_configure(column=1, padx=0)
            self.btn_start.configure(text=label if len(urls) < 2 else f"{label}  ({len(urls)})",
                                     style="Primary.TButton", width=1)
        self.btn_preview.configure(state="disabled" if self.downloading or self.updating or not urls or dry else "normal")
        if self.downloading and (self.own_job or not self.job):
            self.btn_preview.grid_remove()
            self.btn_cancel.grid()
        else:
            self.btn_cancel.grid_remove()
            if dry or offer or viewer:
                self.btn_preview.grid_remove()
            else:
                self.btn_preview.grid()
        if not urls and not (self.downloading or self.updating):
            self.url_placeholder.place(x=13, y=8)
        else:
            self.url_placeholder.place_forget()
        self.btn_clear_urls.configure(state="normal" if urls and not self.downloading and not self.updating else "disabled")
        if urls:
            self.btn_clear_urls.grid()
        else:
            self.btn_clear_urls.grid_remove()
        output = self.var_out.get().strip()
        hint = "Use Browse to choose an output folder."
        if output:
            hint = "Selected folder" if Path(output).is_absolute() else "Inside the app folder"
        self.folder_hint.set(hint)

    def _set_status(self, kind: str, label: str, detail: str) -> None:
        status_colors = {
            "idle": (COLORS["surface_subtle"], COLORS["muted"]),
            "ready": (COLORS["surface_subtle"], COLORS["text"]),
            "running": ("#123A35", COLORS["primary"]),
            "success": (COLORS["success_bg"], COLORS["success_text"]),
            "warning": (COLORS["warning_bg"], COLORS["warning_text"]),
            "cancelled": (COLORS["warning_bg"], COLORS["warning_text"]),
            "error": (COLORS["danger_bg"], COLORS["danger_text"]),
        }
        bg, fg = status_colors.get(kind, status_colors["idle"])
        self.lbl_status_badge.configure(text=label, bg=bg, fg=fg)
        limit = 62 if getattr(self, "_compact", False) else 105
        if len(detail) > limit and hasattr(self, "txt_log"):
            self._log(detail)
        if len(detail) > limit:
            if "audio track" in detail.lower():
                detail = "No matching audio. Use Scan tracks to choose another."
            elif kind in ("warning", "error"):
                detail = "See Activity below for details and next steps."
            else:
                detail = detail[:limit-1].rsplit(" ", 1)[0].rstrip() + "…"
        self.var_status_detail.set(detail)
