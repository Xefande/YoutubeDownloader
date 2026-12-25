"""Read-only native icon resolution used by Windows packaging regression tests."""
from __future__ import annotations

import ctypes as c
from ctypes import wintypes as w
import hashlib
import struct
import zlib
from pathlib import Path


def shell_icon_location(path: Path) -> tuple[Path, int]:
    class FileInfo(c.Structure):
        _fields_ = [("icon", w.HICON), ("index", c.c_int), ("attrs", w.DWORD),
                    ("name", w.WCHAR * 260), ("type_name", w.WCHAR * 80)]

    shell32 = c.WinDLL("shell32")
    ole = c.WinDLL("ole32")
    shell32.SHGetFileInfoW.argtypes = [w.LPCWSTR, w.DWORD, c.POINTER(FileInfo), w.UINT, w.UINT]
    shell32.SHGetFileInfoW.restype = c.c_size_t
    initialized = ole.CoInitialize(None) in (0, 1)
    try:
        info = FileInfo()
        if not shell32.SHGetFileInfoW(str(path), 0, c.byref(info), c.sizeof(info), 0x1000):
            raise RuntimeError(f"Shell could not resolve the shortcut icon location: {path}")
        return Path(info.name), info.index
    finally:
        if initialized:
            ole.CoUninitialize()


def icon_pixel_details(path: Path, *, shell: bool, size: int = 32, save_to: Path | None = None) -> dict:
    class FileInfo(c.Structure):
        _fields_ = [("icon", w.HICON), ("index", c.c_int), ("attrs", w.DWORD),
                    ("name", w.WCHAR * 260), ("type_name", w.WCHAR * 80)]

    class BitmapHeader(c.Structure):
        _fields_ = [("size", w.DWORD), ("width", w.LONG), ("height", w.LONG),
                    ("planes", w.WORD), ("bits", w.WORD), ("compression", w.DWORD),
                    ("image_size", w.DWORD), ("x", w.LONG), ("y", w.LONG),
                    ("used", w.DWORD), ("important", w.DWORD)]

    class BitmapInfo(c.Structure):
        _fields_ = [("header", BitmapHeader), ("colors", w.DWORD * 3)]

    class IconInfo(c.Structure):
        _fields_ = [("is_icon", w.BOOL), ("x", w.DWORD), ("y", w.DWORD),
                    ("mask", w.HBITMAP), ("color", w.HBITMAP)]

    class Bitmap(c.Structure):
        _fields_ = [("kind", w.LONG), ("width", w.LONG), ("height", w.LONG),
                    ("stride", w.LONG), ("planes", w.WORD), ("bits", w.WORD), ("data", c.c_void_p)]

    user = c.WinDLL("user32", use_last_error=True)
    gdi = c.WinDLL("gdi32", use_last_error=True)
    shell32 = c.WinDLL("shell32", use_last_error=True)
    ole = c.WinDLL("ole32")
    user.LoadImageW.argtypes = [w.HINSTANCE, w.LPCWSTR, w.UINT, c.c_int, c.c_int, w.UINT]
    user.LoadImageW.restype = w.HANDLE
    user.DestroyIcon.argtypes = [w.HICON]
    user.GetIconInfo.argtypes = [w.HICON, c.POINTER(IconInfo)]
    user.DrawIconEx.argtypes = [w.HDC, c.c_int, c.c_int, w.HICON, c.c_int, c.c_int, w.UINT, w.HBRUSH, w.UINT]
    shell32.SHGetFileInfoW.argtypes = [w.LPCWSTR, w.DWORD, c.POINTER(FileInfo), w.UINT, w.UINT]
    shell32.SHGetFileInfoW.restype = c.c_size_t
    gdi.CreateCompatibleDC.argtypes = [w.HDC]
    gdi.CreateCompatibleDC.restype = w.HDC
    gdi.CreateDIBSection.argtypes = [w.HDC, c.POINTER(BitmapInfo), w.UINT, c.POINTER(c.c_void_p), w.HANDLE, w.DWORD]
    gdi.CreateDIBSection.restype = w.HBITMAP
    gdi.SelectObject.argtypes = [w.HDC, w.HGDIOBJ]
    gdi.SelectObject.restype = w.HGDIOBJ
    gdi.DeleteObject.argtypes = [w.HGDIOBJ]
    gdi.DeleteDC.argtypes = [w.HDC]
    gdi.GetObjectW.argtypes = [w.HGDIOBJ, c.c_int, c.c_void_p]
    initialized = ole.CoInitialize(None) in (0, 1)
    icon = dc = bitmap = previous = None
    try:
        if shell:
            info = FileInfo()
            if not shell32.SHGetFileInfoW(str(path), 0, c.byref(info), c.sizeof(info), 0x100):
                raise RuntimeError(f"Shell could not resolve the icon: {path}")
            icon = info.icon
        else:
            icon = user.LoadImageW(None, str(path), 1, size, size, 0x10)
        if not icon:
            raise c.WinError(c.get_last_error())
        icon_info = IconInfo()
        if not user.GetIconInfo(icon, c.byref(icon_info)):
            raise c.WinError(c.get_last_error())
        dimensions = Bitmap()
        try:
            gdi.GetObjectW(icon_info.color or icon_info.mask, c.sizeof(dimensions), c.byref(dimensions))
            width, height = dimensions.width, dimensions.height
            if not icon_info.color:
                height //= 2
        finally:
            if icon_info.color:
                gdi.DeleteObject(icon_info.color)
            if icon_info.mask:
                gdi.DeleteObject(icon_info.mask)
        dc = gdi.CreateCompatibleDC(None)
        pixels = c.c_void_p()
        info = BitmapInfo()
        info.header = BitmapHeader(c.sizeof(BitmapHeader), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        bitmap = gdi.CreateDIBSection(dc, c.byref(info), 0, c.byref(pixels), None, 0)
        if not bitmap:
            raise c.WinError(c.get_last_error())
        previous = gdi.SelectObject(dc, bitmap)
        c.memset(pixels, 0, width * height * 4)
        if not user.DrawIconEx(dc, 0, 0, icon, width, height, 0, None, 3):
            raise c.WinError(c.get_last_error())
        raw = c.string_at(pixels, width * height * 4)
        if save_to is not None:
            def chunk(name, value):
                return struct.pack(">I", len(value)) + name + value + struct.pack(">I", zlib.crc32(name + value))
            rgba = bytearray(raw)
            rgba[0::4], rgba[2::4] = raw[2::4], raw[0::4]
            scanlines = b"".join(b"\0" + rgba[row * width * 4:(row + 1) * width * 4] for row in range(height))
            png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            save_to.write_bytes(png + chunk(b"IDAT", zlib.compress(scanlines)) + chunk(b"IEND", b""))
        return {"width": width, "height": height, "sha256": hashlib.sha256(raw).hexdigest()}
    finally:
        if previous:
            gdi.SelectObject(dc, previous)
        if bitmap:
            gdi.DeleteObject(bitmap)
        if dc:
            gdi.DeleteDC(dc)
        if icon:
            user.DestroyIcon(icon)
        if initialized:
            ole.CoUninitialize()
