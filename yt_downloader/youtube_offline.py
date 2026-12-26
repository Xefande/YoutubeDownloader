"""Request YouTube's own offline action on a user-selected Chrome watch page.

No exported file, session access, subscription changes, or consent clicks.
A verified browser status is the only success signal.
"""
from __future__ import annotations

import time

from . import login_runtime
from .contracts import AppError, source
from .studio_windows import AUTO_ID, BUTTON, CONTROL, DOCUMENT, GROUP, NAME, active_document, controls

_READY = ("Downloaded", "Letöltve", "Downloaded video", "Videó letöltve")
_START = ("Download", "Letöltés", "Download video", "Videó letöltése")
_BUSY = ("Downloading", "Letöltés folyamatban", "Downloading video")
_SHARE = ("Share", "Megosztás")


def _button(ui, doc, names):
    for name in names:
        action = ui.find(doc, (CONTROL, BUTTON), (NAME, name))
        if ui.visible(action) and ui.prop(action, NAME) == name:
            return action
    return None


def _actions(ui, doc):
    share = _button(ui, doc, _SHARE)
    if not share:
        return None
    parent = share
    for level in range(7):
        parent = ui.parent(parent)
        if not parent or ui.prop(parent, CONTROL) == DOCUMENT:
            break
        if ui.prop(parent, AUTO_ID) in {"actions", "actions-inner", "top-level-buttons-computed"}:
            return parent
        # Some Chrome accessibility providers omit HTML IDs. Accept only the
        # small group immediately surrounding the video's own action controls.
        if (level in (1, 2) and ui.prop(parent, CONTROL) == GROUP
                and _button(ui, parent, ("Save to playlist", "Mentés lejátszási listára"))
                and _button(ui, parent, ("More actions", "További műveletek"))):
            return parent
    return None


def _watch(ui, chrome, url, check, progress, dry_run):
    deadline = time.monotonic() + 30
    requested = False
    active = None
    ready_at = None
    while time.monotonic() < deadline:
        check()
        with ui.scope():
            current = active_document(ui, chrome, url)
            if not current:
                if active:
                    raise AppError("CONFLICT", "The active YouTube video changed. Check Downloads in Chrome.")
            else:
                hwnd, doc = current
                if active and active != hwnd:
                    raise AppError("CONFLICT", "Chrome switched windows. Check Downloads in Chrome.")
                active = hwnd
                group = _actions(ui, doc)
                if not group and _button(ui, doc, _SHARE):
                    if ready_at is None:
                        ready_at = time.monotonic()
                        progress("Checking the video's own controls in Chrome…")
                    elif time.monotonic() - ready_at > 4 and not requested:
                        raise AppError("UNAVAILABLE", "Cannot confirm a YouTube offline control on this video.")
                if group:
                    if _button(ui, group, _READY):
                        if ui.foreground() == hwnd and ui.value(doc) == url:
                            return {"offline": True}
                    elif not requested:
                        if ready_at is None:
                            ready_at = time.monotonic()
                            progress("Checking for YouTube's offline option in Chrome…")
                        action = _button(ui, group, _START)
                        if action or _button(ui, group, _BUSY):
                            if dry_run:
                                return {"dry_run": True}
                            if action:
                                check()
                                if (ui.foreground() != hwnd or ui.value(doc) != url or not ui.visible(action)
                                        or ui.prop(action, NAME) not in _START):
                                    raise AppError("CONFLICT", "The download control changed.")
                                ui.invoke(action)
                            requested = True
                            deadline = time.monotonic() + 60
                            progress("Check Chrome for quality choices. YouTube handles offline storage.")
                        elif time.monotonic() - ready_at > 4:
                            raise AppError("UNAVAILABLE", "No YouTube offline button found for this video and account.")
                    elif _button(ui, group, _BUSY):
                        # A confirmed active download can take longer than a minute.
                        deadline = time.monotonic() + 60
        time.sleep(.65)
    if requested:
        raise AppError("UNAVAILABLE", "YouTube did not confirm offline storage. Check Downloads in Chrome.")
    raise AppError("UNAVAILABLE", "Check your signed-in account and video access in Chrome.")


def download(url, windows, check, progress, *, dry_run=False):
    _, canonical = source(url)
    check()
    chrome = login_runtime._find("Chrome")
    if not chrome:
        raise AppError("UNAVAILABLE", "A signed Windows installation of Chrome is required.")
    try:
        with controls() as ui:
            with ui.scope():
                here = bool(active_document(ui, chrome, canonical))
            if not here:
                progress("Opening the video in Chrome. Keep the requested video active…")
                check()
                if not login_runtime.open_youtube(canonical, "Chrome", windows):
                    raise AppError("UNAVAILABLE", "Activate the Chrome profile for YouTube and try again.")
            return _watch(ui, chrome, canonical, check, progress, dry_run)
    except OSError:
        raise AppError("UNAVAILABLE", "Chrome could not confirm the YouTube offline action.") from None
