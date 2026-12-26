"""Desktop-only, owner-initiated download via the official Studio controls in Chrome."""
from __future__ import annotations

import sys
import time

from . import app_paths, login_runtime
from .contracts import AppError, source
from .downloader import resolve_output_dir
from .media_export import tool
from .studio_output import StudioOutput
from .studio_windows import (AUTO_ID, BUTTON, CONTROL, EDIT, HYPERLINK, MENU_ITEM, NAME, TEXT,
                             active_document, controls)
from .tool_access import ToolsBusy, tool_access


_DOWNLOAD = {"Download", "Letöltés", "Herunterladen", "Télécharger", "Descargar", "Scarica",
             "Pobierz", "Stáhnout", "Stiahnuť", "Baixar", "Downloaden", "ダウンロード"}
_PAGE_ERRORS = ("Hoppá, valami hiba történt.", "Oops, something went wrong.", "Oops! Something went wrong.")


def _editor(ui, doc, ident):
    # The upload link belongs to Studio's details panel, not the page title or the omnibox.
    video = ui.find(doc, (AUTO_ID, "video-link"), (CONTROL, HYPERLINK))
    if not video or ui.prop(video, NAME) != "https://youtu.be/" + ident:
        return None
    title = ui.find(doc, (AUTO_ID, "textbox"), (CONTROL, EDIT))
    name = ui.value(title).strip() if title else ""
    if not name or len(name) > 100:
        return None
    return name


def _download_item(ui, doc):
    item = ui.find(doc, (AUTO_ID, "text-item-0"), (CONTROL, MENU_ITEM))
    if not ui.visible(item) or ui.prop(item, NAME) not in _DOWNLOAD:
        return None
    # Match the accessible label only. Studio handles its signed URL entirely in Chrome.
    link = ui.find(item, (CONTROL, HYPERLINK))
    if ui.visible(link) and ui.prop(link, NAME) == ui.prop(item, NAME):
        # Invoking the surrounding menu row merely dismisses the menu on Chrome.
        return link
    return None


def _request(ui, chrome, ident, check, progress, output, dry_run):
    expected = f"https://studio.youtube.com/video/{ident}/edit"
    deadline = time.monotonic() + 50
    selected = None
    step = "the Studio page"
    while time.monotonic() < deadline:
        check()
        with ui.scope():
            current = active_document(ui, chrome, expected)
            if current:
                hwnd, doc = current
                if selected and selected != hwnd:
                    raise AppError("CONFLICT", "The active Chrome window changed.")
                if step == "the Studio page":
                    progress("Reading the selected upload in Studio…")
                step = "the upload link and title"
                title = _editor(ui, doc, ident)
                if not title and any(ui.visible(ui.find(doc, (CONTROL, TEXT), (NAME, label)))
                                     for label in _PAGE_ERRORS):
                    raise AppError("UNAVAILABLE", "Studio could not open this upload. Check the active Chrome "
                                   "channel and the video link before retrying.")
                if title:
                    if not selected and not _download_item(ui, doc):
                        step = "the Options button"
                        options = ui.find(doc, (AUTO_ID, "overflow-menu-button"), (CONTROL, BUTTON))
                        if ui.visible(options):
                            check()
                            if ui.foreground() != hwnd or ui.value(doc) != expected:
                                raise AppError("CONFLICT", "The Studio tab changed.")
                            progress("Checking the Download action in Studio…")
                            ui.invoke(options)
                            selected = hwnd
                    else:
                        step = "the Download option"
                        action = _download_item(ui, doc)
                        if action:
                            if dry_run:
                                if selected and ui.foreground() == hwnd and ui.value(doc) == expected:
                                    options = ui.find(doc, (AUTO_ID, "overflow-menu-button"), (CONTROL, BUTTON))
                                    if ui.visible(options):
                                        ui.invoke(options)
                                return None
                            output.begin()
                            check()
                            if (ui.foreground() != hwnd or ui.value(doc) != expected or not ui.visible(action)
                                    or ui.prop(action, NAME) not in _DOWNLOAD or _editor(ui, doc, ident) != title):
                                raise AppError("CONFLICT", "The Studio page changed before downloading.")
                            check()
                            ui.invoke(action)
                            return title
            elif selected:
                raise AppError("CONFLICT", "Keep the selected upload open in Chrome during the Studio request.")
        time.sleep(.35)
    raise AppError("UNAVAILABLE", f"Could not verify {step}. Check the active Chrome channel and retry.")


def download(url, folder, windows, check, progress, *, dry_run=False):
    """Call on a worker only. Require interactive Chrome, never grant automation access."""
    ident, _ = source(url)
    check()
    if sys.platform != "win32" or not folder.strip():
        raise AppError("INVALID_REQUEST", "Choose a local Windows output folder.")
    chrome = login_runtime._find("Chrome")
    if not chrome:
        raise AppError("UNAVAILABLE", "Install a signed copy of Google Chrome in Program Files.")
    try:
        with tool_access(app_paths.APP_DIR, exclusive=False):
            tool("ffprobe")
            output = None if dry_run else StudioOutput(str(resolve_output_dir(folder, app_paths.APP_DIR)), ident)
            check()
            progress("Opening your upload in Chrome. Keep the Studio tab active…")
            with controls() as ui:
                # Reuse the exact active editor when present. An open Chrome menu
                # can otherwise look like another browser profile to Windows.
                with ui.scope():
                    here = bool(active_document(ui, chrome, f"https://studio.youtube.com/video/{ident}/edit"))
                if not here and not login_runtime.open_youtube("studio:" + ident, "Chrome", windows):
                    raise AppError("UNAVAILABLE", "Activate the Chrome profile for this channel and try again.")
                title = _request(ui, chrome, ident, check, progress, output, dry_run)
            if dry_run:
                return {"dry_run": True}
            return output.wait(title, check, progress)
    except ToolsBusy:
        raise AppError("TOOLS_BUSY") from None
    except OSError:
        raise AppError("UNAVAILABLE", "Could not operate the selected Studio tab. Check Chrome and retry.") from None
