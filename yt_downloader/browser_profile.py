"""Windows Shell metadata for one browser window. Never execute a shell property."""
from __future__ import annotations

import ctypes as ct
import re
import uuid
from ctypes import wintypes as wt


class _PropertyKey(ct.Structure):
    _fields_ = [("guid", ct.c_ubyte * 16), ("pid", wt.DWORD)]


class _Variant(ct.Structure):
    # PROPVARIANT has a 64-bit header and room for a counted array.
    _fields_ = [("kind", wt.WORD), ("reserved", wt.WORD * 3),
                ("value", ct.c_void_p), ("space", ct.c_void_p)]


def _guid(text):
    return (ct.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


def _properties(hwnd):
    """Read only the AppUserModel ID, relaunch metadata and pinning policy for this HWND."""
    ole = ct.WinDLL("ole32")
    init = ole.CoInitializeEx
    init.argtypes, init.restype = [ct.c_void_p, wt.DWORD], wt.LONG
    status = init(None, 2)
    if status < 0 and status != -2147417850:  # RPC_E_CHANGED_MODE means COM is already initialized.
        raise OSError
    try:
        iid = _guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")
        store = ct.c_void_p()
        get_store = ct.WinDLL("shell32").SHGetPropertyStoreForWindow
        get_store.argtypes = [wt.HWND, ct.c_void_p, ct.POINTER(ct.c_void_p)]
        get_store.restype = wt.LONG
        if get_store(hwnd, ct.byref(iid), ct.byref(store)) < 0 or not store:
            raise OSError
        vtable = ct.cast(store, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
        release = ct.WINFUNCTYPE(wt.ULONG, ct.c_void_p)(vtable[2])
        try:
            read = ct.WINFUNCTYPE(wt.LONG, ct.c_void_p, ct.POINTER(_PropertyKey),
                                  ct.POINTER(_Variant))(vtable[5])
            clear = ole.PropVariantClear
            clear.argtypes, clear.restype = [ct.POINTER(_Variant)], wt.LONG
            def prop(pid):
                key = _PropertyKey(_guid("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3"), pid)
                value = _Variant()
                try:
                    if read(store, ct.byref(key), ct.byref(value)) < 0:
                        raise OSError
                    if value.kind == 31 and value.value:  # VT_LPWSTR
                        return ct.wstring_at(value.value)
                    if value.kind == 11:  # VT_BOOL
                        return bool((value.value or 0) & 0xffff)
                    return None
                finally:
                    clear(ct.byref(value))
            return prop(5), prop(2), prop(9)
        finally:
            release(store)
    finally:
        if status >= 0:
            ole.CoUninitialize()


def _parse(browser, path, model_id, relaunch, prevent_pinning):
    """Match Chromium's regular Windows shortcuts. Never run or log relaunch text."""
    prefix = {"Chrome": "Chrome", "Edge": "MSEdge"}.get(browser)
    if not prefix or prevent_pinning or not isinstance(model_id, str) or not isinstance(relaunch, str):
        return None
    # Match the entire metadata, including the verified program location. Reject custom
    # user-data directories, guest/private windows, PWA shortcuts and extra arguments.
    exe = re.escape(str(path))
    match = re.fullmatch(r'(?:"' + exe + r'"|' + exe +
                         r') --profile-directory=(?:"(Default|Profile [1-9][0-9]{0,5})"|Default)',
                         relaunch, flags=re.IGNORECASE | re.ASCII)
    if not match:
        return None
    profile = match[1] or "Default"
    expected = prefix if profile == "Default" else prefix + ".UserData." + profile.replace(" ", "")
    if model_id != expected:
        return None
    return profile


def window_profile(hwnd, browser, path):
    from .browser_windows import browser_for_window
    try:
        if browser_for_window(hwnd, path) != browser:
            return None
        return _parse(browser, path, *_properties(hwnd))
    except (AttributeError, OSError, TypeError, ValueError, ct.ArgumentError):
        return None
