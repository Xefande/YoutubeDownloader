"""Short contextual help for the desktop. No polling and no focus grabs."""
from __future__ import annotations

import tkinter as tk

from .ui_theme import COLORS
from .presets import SUB_LANGS_UI


class Tips:
    """One delayed, non-interactive hint per window, also available by keyboard."""

    def __init__(self, owner):
        self.owner = owner
        self.timer = self.tip = self.target = None
        owner.bind("<Unmap>", self._unmap, add="+")
        owner.bind("<Escape>", self.hide, add="+")

    def attach(self, widget, message):
        def enter(event):
            self.hide()
            self.target = widget
            delay = 600 if event.type == tk.EventType.Enter else 850
            self.timer = self.owner.after(delay, lambda: self.show(widget, message))

        def leave(event):
            if self.target is widget:
                self.hide()

        for trigger in ("<Enter>", "<FocusIn>"):
            widget.bind(trigger, enter, add="+")
        for trigger in ("<Leave>", "<FocusOut>", "<ButtonPress>", "<KeyPress>", "<Unmap>", "<Destroy>"):
            widget.bind(trigger, leave, add="+")

    def _unmap(self, event):
        if event.widget is self.owner:
            self.hide()

    def hide(self, _event=None):
        if self.timer is not None:
            self.owner.after_cancel(self.timer)
            self.timer = None
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None
        self.target = None

    def show(self, widget, message):
        self.timer = None
        if (self.target is not widget or not widget.winfo_exists() or not widget.winfo_viewable()
                or not self.owner.winfo_viewable() or float(self.owner.attributes("-alpha")) == 0):
            return
        text = message() if callable(message) else message
        if not text:
            return
        tip = self.tip = tk.Toplevel(self.owner, background=COLORS["border"], takefocus=False)
        tip.withdraw()
        tip.overrideredirect(True)
        tip.transient(self.owner)
        tk.Label(tip, text=text, padx=12, pady=8, justify="left", wraplength=320, bd=0,
                 font=("Segoe UI", 10), bg=COLORS["surface_subtle"], fg=COLORS["text"]).pack(padx=1, pady=1)
        tip.update_idletasks()
        if self.tip is not tip:
            return
        left = self.owner.winfo_rootx()
        top = self.owner.winfo_rooty()
        x = max(left, min(widget.winfo_rootx(), left + self.owner.winfo_width() - tip.winfo_reqwidth() - 6))
        y = widget.winfo_rooty() + widget.winfo_height() + 6
        if y + tip.winfo_reqheight() > top + self.owner.winfo_height():
            y = widget.winfo_rooty() - tip.winfo_reqheight() - 6
        tip.geometry(f"+{x}+{y}")
        tip.deiconify()
        self.timer = self.owner.after(9000, self.hide)


def install_tips(ui):
    tips = Tips(ui)
    pairs = (
        (ui.profile_box, "Choose saved settings or select + Add profile to create a new local profile."),
        (ui.btn_settings, "Manage profiles, subtitle languages, optional YouTube accounts and tools.  Ctrl+,"),
        (ui.account_button, "Use the YouTube account linked to this profile. Turn off to download without signing in."),
        (ui.btn_guides, "Open user guides, examples, AI instructions and connection settings.  F1"),
        (ui.txt_urls, "One link per line. Paste a list with Ctrl+V.  Ctrl+L focuses this box."),
        (ui.btn_paste, "Add links from the clipboard without replacing the existing list.  Ctrl+Shift+V"),
        (ui.btn_clear_urls, "Remove all links from this list. Saved files stay on disk."),
        (ui.btn_watch, "Open this video on YouTube in the selected browser."),
        (ui.btn_offline, "Ask YouTube to save this video for offline viewing in Chrome, if available. "
                         "Requires an eligible account. No separate MP4 is created."),
        (ui.btn_upload, "Download one video you uploaded using Chrome and YouTube Studio. "
                        "Studio chooses the MP4 quality. Extra track and format settings do not apply. "
                        "Keep Studio in front until the download starts."),
        (ui.btn_save_own, "Use the uploader’s YouTube Studio in Chrome. Studio sets the MP4 quality and tracks. "
                          "Keep the tab active until downloading starts."),
        (ui.btn_viewer, "Turn on Use YouTube account for this profile and retry the listed links. "
                        "YouTube must allow access. Your selected format and tracks still apply."),
        (ui.btn_tab_options, "Set a date filter, run checks only, or open advanced media settings."),
        (ui.btn_tab_setup, "Return to format, quality and language choices. Your options stay active."),
        (ui.cmb_quality, "Highest resolution to try. The line below shows the order used if it is unavailable."),
        (ui.cmb_bitrate, "Limit the source bitrate in kbps. No limit allows the highest matching bitrate."),
        (ui.cmb_audio_track, "Choose a preferred language. Use Scan tracks to pick an exact track from one video."),
        (ui.chk_subs, "Include the selected subtitle languages when available."),
        (ui.btn_languages, "Add more subtitle languages to this profile in Settings."),
        (ui.btn_scan, "Check available video, audio and subtitle tracks. In Audio only, select one row to save it."),
        (ui.btn_media, "Fine-tune codecs, audio tracks, subtitles, file names and format settings."),
        (ui.btn_save, "Save the current choices to the selected profile.  Ctrl+S"),
        (ui.btn_browse, "Choose where to save downloaded files.  Ctrl+O"),
        (ui.ent_out, ui.output_hint),
        (ui.btn_output, lambda: "Open the download folder.\n" + ui.output_hint()),
        (ui.btn_preview, "Check the selected quality, tracks and expected files on YouTube. See the plan below. No media is saved."),
        (ui.btn_start, lambda: "Retry only with this profile’s approved download access.  Ctrl+Enter"
         if ui._age_retry and not ui.var_dry.get()
         else "Retry the ordinary download with the selected settings.  Ctrl+Enter" if ui.studio_choice()
         else "Check without saving media.  Ctrl+Enter" if ui.var_dry.get()
         else "Download the listed links with the settings shown.  Ctrl+Enter"),
        (ui.btn_cancel, "Stop this job. Files already saved will be kept.  Esc"),
        (ui.btn_jobs, "View recent jobs, verify a result or show a file in its folder.  Ctrl+J"),
        (ui.btn_commands, "Get instructions for an AI, or copy a PowerShell command or MCP request."),
        (ui.btn_update, "Check for updates to the download and media tools. You can review changes first."),
        (ui.lbl_tool_status, ui.var_tool_status.get),
        (ui.btn_app_folder, "Open the folder containing the installed program."),
        (ui.btn_docs_folder, "Open the folder with user guides, AI_COMMAND.md and the technical guide."),
    )
    for widget, text in pairs:
        tips.attach(widget, text)
    for (name, _), button in zip(SUB_LANGS_UI, ui.sub_lang_buttons):
        tips.attach(button, name)
    return tips
