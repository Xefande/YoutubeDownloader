"""Small, thread-local Windows UI Automation client for the visible Chrome document.

Only uses named controls and Invoke. No keystrokes, coordinates, clipboard, browser
profile files, remote debugging or requests to unauthenticated media endpoints.
COM method numbers follow Windows SDK UIAutomationClient.h (x64).
"""
from __future__ import annotations

import ctypes as ct
import sys
import uuid
from contextlib import contextmanager

from .browser_windows import browser_for_window
from .contracts import AppError

_PTR = ct.c_void_p
_INT = ct.c_int32

CONTROL, NAME, ENABLED, AUTO_ID, OFFSCREEN = 30003, 30005, 30010, 30011, 30022
VALUE, LEGACY_VALUE = 30045, 30093
DOCUMENT, BUTTON, MENU_ITEM, EDIT, HYPERLINK, GROUP = 50030, 50000, 50011, 50004, 50005, 50026
TEXT = 50020


class _Variant(ct.Structure):
    _fields_ = [('kind', ct.c_ushort), ('reserved', ct.c_ushort * 3),
                ('value', _PTR), ('extra', _PTR)]


def _guid(text):
    return (ct.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


def _method(obj, slot, *types):
    if not obj:
        raise OSError("Control unavailable")
    table = ct.cast(obj, ct.POINTER(ct.POINTER(_PTR))).contents
    return ct.WINFUNCTYPE(_INT, _PTR, *types)(table[slot])


def _call(obj, slot, *pairs):
    types, values = zip(*pairs) if pairs else ((), ())
    hr = _method(obj, slot, *types)(obj, *values)
    if hr < 0:
        raise OSError("Windows control unavailable")


class Controls:
    def __init__(self):
        self.ole = ct.OleDLL('ole32')
        self.automation = ct.WinDLL('oleaut32')
        self.alloc = self.automation.SysAllocString
        self.alloc.argtypes, self.alloc.restype = [ct.c_wchar_p], _PTR
        self.user = ct.WinDLL('user32')
        self.user.GetForegroundWindow.restype = _PTR
        self.refs = []

    def ref(self, obj, slot, *args):
        result = _PTR()
        _call(obj, slot, *args, (ct.POINTER(_PTR), ct.byref(result)))
        if result:
            self.refs.append(result)
        return result

    @contextmanager
    def scope(self):
        count = len(self.refs)
        try:
            yield
        finally:
            while len(self.refs) > count:
                obj = self.refs.pop()
                _method(obj, 2)(obj)  # IUnknown::Release

    def prop(self, element, key):
        value = _Variant()
        try:
            _call(element, 10, (_INT, key), (ct.POINTER(_Variant), ct.byref(value)))
            if value.kind == 8 and value.value:  # VT_BSTR
                return ct.wstring_at(value.value)
            if value.kind == 3:
                return int(value.value or 0)
            if value.kind == 11:
                return bool((value.value or 0) & 0xffff)
        finally:
            self.automation.VariantClear(ct.byref(value))

    def condition(self, key, value):
        variant = _Variant()
        if isinstance(value, str):
            variant.kind, variant.value = 8, self.alloc(value)
            if not variant.value:
                raise MemoryError
        else:
            variant.kind, variant.value = 3, value
        try:
            return self.ref(self.client, 23, (_INT, key), (_Variant, variant))
        finally:
            self.automation.VariantClear(ct.byref(variant))

    def find(self, root, *criteria):
        condition = self.condition(*criteria[0])
        for pair in criteria[1:]:
            other = self.condition(*pair)
            condition = self.ref(self.client, 25, (_PTR, condition), (_PTR, other))
        # Descendants of the selected document/window only. Never search the desktop.
        return self.ref(root, 5, (_INT, 4), (_PTR, condition))

    def foreground(self):
        return self.user.GetForegroundWindow()

    def parent(self, element):
        walker = self.ref(self.client, 16)  # IUIAutomation::get_RawViewWalker
        return self.ref(walker, 3, (_PTR, element))

    def document(self, hwnd):
        window = self.ref(self.client, 6, (_PTR, hwnd))
        return self.find(window, (CONTROL, DOCUMENT))

    def value(self, element):
        return self.prop(element, VALUE) or self.prop(element, LEGACY_VALUE) or ""

    def visible(self, element):
        return bool(element and self.prop(element, ENABLED) is True and self.prop(element, OFFSCREEN) is False)

    def invoke(self, element):
        # Never retry an action if the provider reports an ambiguous result.
        pattern = self.ref(element, 16, (_INT, 10000))  # Invoke
        if not pattern:
            raise AppError("UNAVAILABLE", "Chrome does not expose this action to Windows.")
        _call(pattern, 3)


@contextmanager
def controls():
    if sys.platform != "win32" or ct.sizeof(_PTR) != 8:
        raise AppError("UNAVAILABLE", "Studio downloads require Windows x64.")
    ui = Controls()
    ui.ole.CoInitializeEx(None, 0)
    try:
        cls = _guid("ff48dba4-60ef-4201-aa87-54103eef594e")
        interface = _guid("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee")
        ui.client = _PTR()
        ui.ole.CoCreateInstance(ct.byref(cls), None, 1, ct.byref(interface), ct.byref(ui.client))
        with ui.scope():
            ui.refs.append(ui.client)
            yield ui
    finally:
        ui.ole.CoUninitialize()


def active_document(ui, chrome, expected):
    hwnd = ui.foreground()
    if not hwnd or browser_for_window(hwnd, chrome) != "Chrome":
        return None
    doc = ui.document(hwnd)
    if not doc or ui.value(doc) != expected or ui.prop(doc, OFFSCREEN) is not False:
        return None
    return hwnd, doc
