"""Shared visual tokens and native window styling; no application state."""
from __future__ import annotations

import sys
from dataclasses import dataclass
from tkinter import TclError, ttk

COLORS = {
    "line": "#263444",
    "field": "#0E1620",
    "bg": "#0B1119",
    "surface": "#151F2B",
    "surface_subtle": "#223143",
    "border": "#35475C",
    "text": "#F4F7FB",
    "muted": "#B3C3D7",
    "primary": "#42E1C4",
    "primary_pressed": "#13B890",
    "primary_text": "#031613",
    "selection": "#126B5F",
    "success_text": "#9AF0B3",
    "success_bg": "#123822",
    "warning_text": "#F5C84C",
    "warning_bg": "#3A2A0E",
    "danger_text": "#FF8A98",
    "danger_bg": "#3C171F",
}


def configure_styles(window) -> None:
    style = ttk.Style(window)
    if "clam" in style.theme_names():
        style.theme_use("clam")

    style.configure(".", font=("Segoe UI", 10), background=COLORS["bg"], foreground=COLORS["text"])
    style.configure("App.TFrame", background=COLORS["bg"])
    style.configure(
        "Card.TFrame",
        background=COLORS["surface"],
        bordercolor=COLORS["border"],
        lightcolor=COLORS["border"],
        darkcolor=COLORS["border"],
        borderwidth=0,
        relief="flat",
    )
    style.configure("CardBody.TFrame", background=COLORS["surface"])
    style.configure("Subtle.TFrame", background=COLORS["surface_subtle"])
    style.configure("TLabel", background=COLORS["surface"], foreground=COLORS["text"])
    style.configure("Muted.TLabel", background=COLORS["surface"], foreground=COLORS["muted"])
    style.configure("AppMuted.TLabel", background=COLORS["bg"], foreground=COLORS["muted"])
    style.configure("Title.TLabel", background=COLORS["bg"], foreground=COLORS["text"], font=("Segoe UI", 14, "bold"))
    style.configure("SectionTitle.TLabel", background=COLORS["surface"], foreground=COLORS["text"], font=("Segoe UI", 11, "bold"))
    style.configure("Header.TLabel", background=COLORS["bg"], foreground=COLORS["muted"])
    # Clam inherits light active/disabled backgrounds from its root state map.
    # Define the whole control state palette, including its indicator, locally.
    for control in ("TCheckbutton", "TRadiobutton"):
        style.configure(
            control,
            background=COLORS["surface"], foreground=COLORS["text"],
            indicatorbackground=COLORS["surface_subtle"], indicatorforeground=COLORS["text"],
            upperbordercolor=COLORS["muted"], lowerbordercolor=COLORS["muted"],
            focuscolor=COLORS["primary"],
        )
        indicator_border = [
            ("disabled", COLORS["border"]), ("focus", COLORS["primary"]),
            ("active", COLORS["primary"]), ("!disabled", COLORS["muted"]),
        ]
        style.map(
            control,
            background=[
                ("disabled", COLORS["surface"]), ("pressed", COLORS["selection"]),
                ("active", COLORS["surface_subtle"]), ("!disabled", COLORS["surface"]),
            ],
            foreground=[("disabled", COLORS["muted"]), ("!disabled", COLORS["text"])],
            indicatorbackground=[
                ("disabled", "selected", COLORS["border"]),
                ("disabled", "alternate", COLORS["border"]),
                ("disabled", COLORS["surface_subtle"]),
                ("pressed", "selected", COLORS["primary_pressed"]),
                ("pressed", "alternate", COLORS["primary_pressed"]),
                ("selected", COLORS["primary"]), ("alternate", COLORS["primary"]),
                ("!disabled", COLORS["surface_subtle"]),
            ],
            indicatorforeground=[
                ("disabled", COLORS["muted"]), ("selected", COLORS["primary_text"]),
                ("alternate", COLORS["primary_text"]), ("!disabled", COLORS["text"]),
            ],
            upperbordercolor=indicator_border, lowerbordercolor=indicator_border,
        )
    style.configure(
        "TEntry",
        fieldbackground=COLORS["surface"],
        foreground=COLORS["text"],
        bordercolor=COLORS["border"],
        lightcolor=COLORS["border"],
        darkcolor=COLORS["border"],
        insertcolor=COLORS["text"],
    )
    style.map(
        "TEntry",
        fieldbackground=[("disabled", COLORS["surface_subtle"]), ("!disabled", COLORS["surface"])],
        foreground=[("disabled", COLORS["muted"]), ("!disabled", COLORS["text"])],
    )
    style.configure(
        "TCombobox",
        fieldbackground=COLORS["surface_subtle"],
        background=COLORS["surface_subtle"],
        foreground=COLORS["text"],
        bordercolor=COLORS["border"],
        lightcolor=COLORS["border"],
        darkcolor=COLORS["border"],
        arrowcolor=COLORS["text"],
        selectbackground=COLORS["selection"],
        selectforeground=COLORS["text"],
    )
    style.map(
        "TCombobox",
        fieldbackground=[
            ("readonly", COLORS["surface_subtle"]),
            ("disabled", COLORS["surface_subtle"]),
            ("!disabled", COLORS["surface"]),
        ],
        background=[
            ("readonly", COLORS["surface_subtle"]),
            ("disabled", COLORS["surface_subtle"]),
            ("active", COLORS["border"]),
            ("!disabled", COLORS["surface"]),
        ],
        foreground=[("disabled", COLORS["muted"]), ("!disabled", COLORS["text"])],
        arrowcolor=[("disabled", COLORS["muted"]), ("!disabled", COLORS["text"])],
    )
    window.option_add("*TCombobox*Listbox.background", COLORS["surface"])
    window.option_add("*TCombobox*Listbox.foreground", COLORS["text"])
    window.option_add("*TCombobox*Listbox.selectBackground", COLORS["selection"])
    window.option_add("*TCombobox*Listbox.selectForeground", COLORS["text"])
    style.configure("TNotebook", background=COLORS["bg"], bordercolor=COLORS["border"])
    style.configure(
        "TNotebook.Tab",
        background=COLORS["surface_subtle"],
        foreground=COLORS["text"],
        bordercolor=COLORS["border"],
        padding=(10, 5),
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", COLORS["surface"]), ("active", COLORS["surface_subtle"])],
        foreground=[("selected", COLORS["text"]), ("active", COLORS["text"])],
    )
    style.configure("Horizontal.TProgressbar", troughcolor=COLORS["surface_subtle"], background=COLORS["primary"])
    style.configure(
        "TButton",
        background=COLORS["surface"],
        foreground=COLORS["text"],
        bordercolor=COLORS["border"],
        lightcolor=COLORS["border"],
        darkcolor=COLORS["border"],
        relief="flat",
        borderwidth=1,
        focusthickness=1,
        focuscolor=COLORS["primary"],
        padding=(10, 6),
    )
    style.map(
        "TButton",
        background=[("disabled", COLORS["surface_subtle"]), ("active", COLORS["border"]), ("!disabled", COLORS["surface"])],
        foreground=[("disabled", COLORS["muted"]), ("!disabled", COLORS["text"])],
    )
    style.configure(
        "Secondary.TButton",
        background=COLORS["surface_subtle"],
        foreground=COLORS["text"],
        bordercolor=COLORS["border"],
        lightcolor=COLORS["border"],
        darkcolor=COLORS["border"],
        relief="flat",
        borderwidth=1,
        padding=(10, 6),
    )
    style.map(
        "Secondary.TButton",
        background=[
            ("disabled", COLORS["surface_subtle"]),
            ("active", COLORS["border"]),
            ("!disabled", COLORS["surface_subtle"]),
        ],
        foreground=[("disabled", COLORS["muted"]), ("!disabled", COLORS["text"])],
    )
    style.configure(
        "Vertical.TScrollbar",
        background=COLORS["surface_subtle"],
        troughcolor=COLORS["bg"],
        bordercolor=COLORS["border"],
        lightcolor=COLORS["border"],
        darkcolor=COLORS["border"],
        arrowcolor=COLORS["text"],
        relief="flat",
        borderwidth=0,
        width=12,
    )
    style.map(
        "Vertical.TScrollbar",
        background=[("active", COLORS["border"]), ("!active", COLORS["surface_subtle"])],
        arrowcolor=[("disabled", COLORS["muted"]), ("!disabled", COLORS["text"])],
    )
    style.configure(
        "Primary.TButton",
        background=COLORS["primary"],
        foreground=COLORS["primary_text"],
        bordercolor=COLORS["primary"],
        relief="flat",
        borderwidth=0,
        focusthickness=2,
        focuscolor=COLORS["primary"],
        padding=(14, 7),
    )
    style.map(
        "Primary.TButton",
        background=[("pressed", COLORS["primary_pressed"]), ("active", COLORS["primary_pressed"]), ("disabled", COLORS["border"])],
        foreground=[("disabled", COLORS["muted"])],
    )


    # Short section labels and a single action color keep form controls distinct
    # from tool status and machine integration actions.
    style.configure("Empty.TLabel", background=COLORS["field"], foreground=COLORS["muted"], font=("Segoe UI", 10))
    style.configure("Summary.TLabel", foreground=COLORS["text"], background=COLORS["surface_subtle"],
                    font=("Segoe UI", 10, "bold"), padding=(9, 5))
    style.configure("Title.TLabel", font=("Segoe UI", 15, "bold"))
    style.configure("SectionTitle.TLabel", font=("Segoe UI", 12, "bold"))
    for name in ("Muted.TLabel", "AppMuted.TLabel"):
        style.configure(name, font=("Segoe UI", 9))
    style.configure("Access.TCheckbutton", background=COLORS["bg"])
    style.map("Access.TCheckbutton", background=[("!selected", COLORS["bg"]), ("selected", COLORS["bg"])])
    style.configure("TEntry", padding=(7, 5), fieldbackground=COLORS["field"])
    style.map("TEntry", fieldbackground=[("disabled", COLORS["surface_subtle"]), ("!disabled", COLORS["field"])],
              bordercolor=[("focus", COLORS["primary"])])
    style.configure("TCombobox", padding=(8, 6), arrowsize=14)
    style.map("TCombobox", bordercolor=[("focus", COLORS["primary"]), ("active", COLORS["muted"])])
    style.configure("Secondary.TButton", font=("Segoe UI", 10), padding=(12, 5), width=0)
    style.configure("Mini.TButton", font=("Segoe UI", 9), padding=(9, 2), width=0,
                    borderwidth=1, relief="flat", bordercolor=COLORS["border"],
                    lightcolor=COLORS["border"], darkcolor=COLORS["border"])
    style.map("Mini.TButton", background=[("active", COLORS["border"]), ("!disabled", COLORS["surface_subtle"])])
    style.configure("Secondary.TMenubutton", foreground=COLORS["text"], background=COLORS["surface_subtle"],
                    bordercolor=COLORS["border"], lightcolor=COLORS["border"], darkcolor=COLORS["border"],
                    arrowcolor=COLORS["text"], relief="flat", font=("Segoe UI", 10), padding=(10, 5))
    style.map("Secondary.TMenubutton", background=[("active", COLORS["border"]), ("!disabled", COLORS["surface_subtle"])])
    style.configure("Primary.TButton", font=("Segoe UI", 12, "bold"), padding=(14, 9),
                    foreground=COLORS["primary_text"], background=COLORS["primary"], focuscolor=COLORS["primary_text"])
    style.map("Primary.TButton", background=[("disabled", "#16493F"),
                                             ("pressed", COLORS["primary_pressed"]), ("active", "#57F1CA")],
              foreground=[("disabled", "#B6E9DA"), ("!disabled", COLORS["primary_text"])])
    for name, bg, fg in (("Footer", COLORS["bg"], COLORS["muted"]), ("Link", COLORS["surface"], COLORS["muted"]),
                         ("Selected", COLORS["selection"], COLORS["text"]),
                         ("Paste", COLORS["surface_subtle"], COLORS["primary"])):
        style.configure(f"{name}.TButton", font=("Segoe UI", 9, "bold" if name in ("Paste", "Selected") else "normal"),
                        width=0, padding=(12 if name == "Paste" else 7, 4), anchor="center", borderwidth=0,
                        relief="flat", background=bg, foreground=fg, focuscolor=COLORS["primary"])
        style.map(f"{name}.TButton", background=[("disabled", bg), ("active", COLORS["border"]), ("!disabled", bg)],
                  foreground=[("disabled", COLORS["muted"]), ("active", COLORS["text"]), ("!disabled", fg)])
    style.configure("Paste.TButton", font=("Segoe UI", 10, "bold"), padding=(12, 5), borderwidth=1,
                    bordercolor=COLORS["border"], lightcolor=COLORS["border"], darkcolor=COLORS["border"])
    for token, fill, ink in (("Guide", COLORS["bg"], COLORS["muted"]),
                             ("GuideActive", COLORS["selection"], COLORS["text"])):
        style.configure(f"{token}.TButton", font=("Segoe UI", 10, "bold"), anchor="w", padding=(14, 9),
                        width=16, background=fill, foreground=ink, borderwidth=0)
        style.map(f"{token}.TButton", background=[("active", COLORS["border"]), ("!disabled", fill)],
                  foreground=[("active", COLORS["text"]), ("!disabled", ink)])
    style.configure("Pinned.TCheckbutton", font=("Segoe UI", 9, "bold"), padding=0)
    style.layout("Mode.TRadiobutton", style.layout("TButton"))
    style.configure("Mode.TRadiobutton", font=("Segoe UI", 10, "bold"), width=0, anchor="center", padding=(4, 7),
                    borderwidth=1, relief="flat", background=COLORS["surface_subtle"], focuscolor=COLORS["primary"])
    for token in ("bordercolor", "lightcolor", "darkcolor"):
        style.map("Mode.TRadiobutton", **{token: [("selected", COLORS["primary"]), ("focus", COLORS["text"]),
                                                 ("active", COLORS["muted"]), ("!disabled", COLORS["border"])]})
    style.map("Mode.TRadiobutton",
              background=[("selected", COLORS["selection"]), ("active", COLORS["border"]),
                          ("!selected", COLORS["surface_subtle"])],
              foreground=[("disabled", COLORS["muted"]), ("selected", COLORS["text"]),
                          ("active", COLORS["text"]), ("!selected", COLORS["muted"])])
    style.configure("Horizontal.TScrollbar", background=COLORS["surface_subtle"], troughcolor=COLORS["field"],
                    arrowcolor=COLORS["muted"], borderwidth=0, bordercolor=COLORS["field"],
                    lightcolor=COLORS["surface_subtle"], darkcolor=COLORS["surface_subtle"])
    style.configure("Transfer.Horizontal.TProgressbar", thickness=10, borderwidth=0, relief="flat",
                    background=COLORS["primary"], troughcolor=COLORS["border"], bordercolor=COLORS["surface"],
                    lightcolor=COLORS["primary"], darkcolor=COLORS["primary"])
    window.option_add("*TCombobox*Listbox.font", ("Segoe UI", 10))

@dataclass(frozen=True)
class TitleBarStyleResult:
    hwnd: int | None = None
    dark_mode_hresult: int | None = None
    caption_color_hresult: int | None = None
    text_color_hresult: int | None = None
    frame_refreshed: bool = False
    error: str | None = None

    @property
    def dark_mode_applied(self) -> bool:
        return self.dark_mode_hresult is not None and self.dark_mode_hresult >= 0


def _colorref(color: str) -> int:
    """Convert a Tk #RRGGBB color into Win32's 0x00BBGGRR COLORREF."""
    red, green, blue = (int(color[index:index + 2], 16) for index in (1, 3, 5))
    return red | green << 8 | blue << 16


def enable_dark_title_bar(window) -> TitleBarStyleResult:
    """Style the actual Tk wrapper synchronously, without activating the window.

    At startup the caller must withdraw, build and update_idletasks first, then
    call this before deiconify. Tk's wrapper HWND does not exist reliably before
    that idle geometry pass. A root <Map> callback can also call this when a
    wrapper is recreated. No delayed timer or focus change is needed to repaint.
    """
    if sys.platform != "win32":
        return TitleBarStyleResult()
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetAncestor.restype = wintypes.HWND
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user32.SetWindowPos.restype = wintypes.BOOL
        user32.RedrawWindow.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT),
                                       wintypes.HRGN, wintypes.UINT]
        user32.RedrawWindow.restype = wintypes.BOOL
        dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD,
                                               ctypes.c_void_p, wintypes.DWORD]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long  # HRESULT, not a pointer

        # winfo_id identifies Tk's client window; DWM owns its top-level wrapper.
        hwnd = user32.GetAncestor(window.winfo_id(), 2)  # GA_ROOT
        if not hwnd:
            raise ctypes.WinError(ctypes.get_last_error())

        def set_attribute(attribute: int, value: int) -> int:
            data = wintypes.DWORD(value)  # BOOL and COLORREF are both 32 bits
            return int(dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data)))

        dark_result = set_attribute(20, 1)  # DWMWA_USE_IMMERSIVE_DARK_MODE
        if dark_result < 0:
            dark_result = set_attribute(19, 1)  # compatibility with older Windows 10
        # Explicit colors also keep active/inactive captions aligned on Windows
        # 11. Windows 10 rejects these with E_INVALIDARG; dark mode still works.
        caption_result = set_attribute(35, _colorref(COLORS["bg"]))
        text_result = set_attribute(36, _colorref(COLORS["text"]))
        flags = 0x0020 | 0x0001 | 0x0002 | 0x0004 | 0x0010
        # SWP_FRAMECHANGED | NOSIZE | NOMOVE | NOZORDER | NOACTIVATE
        positioned = bool(user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, flags))
        # RDW_INVALIDATE | RDW_FRAME | RDW_UPDATENOW: repaint non-client chrome
        # immediately instead of waiting for a later activation message.
        redrawn = bool(user32.RedrawWindow(hwnd, None, None, 0x0001 | 0x0400 | 0x0100))
        return TitleBarStyleResult(int(hwnd), dark_result, caption_result, text_result, positioned and redrawn)
    except (OSError, TclError) as exc:
        return TitleBarStyleResult(error=str(exc))
