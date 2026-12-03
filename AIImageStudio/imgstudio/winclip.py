"""Windows clipboard access through ctypes, independent of Cinema 4D.

Cinema 4D's own clipboard reader takes over five seconds on images copied from its Picture Viewer; reading the
DIB through Win32 takes milliseconds.
"""
import contextlib
import ctypes
import struct
import time
from ctypes import wintypes

CF_TEXT = 1
CF_DIB = 8
CF_UNICODETEXT = 13
_KEEP_STANDARD = {1, 7, 8, 13, 15, 16, 17}
_KEEP_NAMED = {"HTML Format", "Rich Text Format", "PNG", "image/png", "Shell IDList Array", "FileNameW", "FileName",
               "Preferred DropEffect", "UniformResourceLocatorW", "UniformResourceLocator"}
_MAX_BYTES = 256 * 1024 * 1024
_GMEM_MOVEABLE = 0x0002

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
for _name, _args, _res in (
    ("OpenClipboard", (wintypes.HWND,), wintypes.BOOL),
    ("CloseClipboard", (), wintypes.BOOL),
    ("EmptyClipboard", (), wintypes.BOOL),
    ("EnumClipboardFormats", (wintypes.UINT,), wintypes.UINT),
    ("GetClipboardData", (wintypes.UINT,), wintypes.HANDLE),
    ("SetClipboardData", (wintypes.UINT, wintypes.HANDLE), wintypes.HANDLE),
    ("IsClipboardFormatAvailable", (wintypes.UINT,), wintypes.BOOL),
    ("GetClipboardFormatNameW", (wintypes.UINT, wintypes.LPWSTR, ctypes.c_int), ctypes.c_int),
    ("RegisterClipboardFormatW", (wintypes.LPCWSTR,), wintypes.UINT),
    ("GetClipboardSequenceNumber", (), wintypes.DWORD),
    ("CreateWindowExW", (wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                         ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                         wintypes.HINSTANCE, wintypes.LPVOID), wintypes.HWND),
):
    getattr(_user32, _name).argtypes = _args
    getattr(_user32, _name).restype = _res
for _name, _args, _res in (
    ("GlobalAlloc", (wintypes.UINT, ctypes.c_size_t), wintypes.HGLOBAL),
    ("GlobalLock", (wintypes.HGLOBAL,), wintypes.LPVOID),
    ("GlobalUnlock", (wintypes.HGLOBAL,), wintypes.BOOL),
    ("GlobalSize", (wintypes.HGLOBAL,), ctypes.c_size_t),
    ("GlobalFree", (wintypes.HGLOBAL,), wintypes.HGLOBAL),
):
    getattr(_kernel32, _name).argtypes = _args
    getattr(_kernel32, _name).restype = _res

_owner = None


class ClipboardError(Exception):
    pass


def _owner_window():
    # SetClipboardData fails after EmptyClipboard when the clipboard was opened without a window.
    global _owner
    if not _owner:
        _owner = _user32.CreateWindowExW(0, "STATIC", "AIImageStudioClipboard", 0, 0, 0, 0, 0,
                                         wintypes.HWND(-3), None, None, None)
    return _owner


@contextlib.contextmanager
def _opened(attempts=10):
    """The clipboard, opened; ClipboardError when another program still holds it after `attempts` tries 20 ms apart."""
    hwnd = _owner_window()
    for attempt in range(max(1, attempts)):
        if _user32.OpenClipboard(hwnd):
            break
        if attempt + 1 < attempts:
            time.sleep(0.02)
    else:
        raise ClipboardError("剪贴板正被其他程序占用")
    try:
        yield
    finally:
        _user32.CloseClipboard()


def _read_handle(handle):
    size = _kernel32.GlobalSize(handle)
    if not size or size > _MAX_BYTES:
        return None
    pointer = _kernel32.GlobalLock(handle)
    if not pointer:
        return None
    try:
        return ctypes.string_at(pointer, size)
    finally:
        _kernel32.GlobalUnlock(handle)


def sequence_number():
    return _user32.GetClipboardSequenceNumber()


def format_id(name):
    return _user32.RegisterClipboardFormatW(name)


def _format_name(fmt):
    buf = ctypes.create_unicode_buffer(256)
    return buf.value if _user32.GetClipboardFormatNameW(fmt, buf, 256) else ""


def read(fmt, attempts=10):
    """The clipboard's data in format `fmt`, or None; see _opened for `attempts`."""
    with _opened(attempts):
        if not _user32.IsClipboardFormatAvailable(fmt):
            return None
        handle = _user32.GetClipboardData(fmt)
        return _read_handle(handle) if handle else None


def read_dib(attempts=10):
    return read(CF_DIB, attempts)


def _keep(fmt):
    if fmt in _KEEP_STANDARD:
        return True
    return fmt >= 0xC000 and _format_name(fmt) in _KEEP_NAMED


def backup(attempts=10):
    """Text, rich text, images and file lists currently on the clipboard, as (format, bytes) pairs."""
    items = []
    with _opened(attempts):
        fmt = 0
        while True:
            fmt = _user32.EnumClipboardFormats(fmt)
            if not fmt:
                break
            if not _keep(fmt):
                continue
            handle = _user32.GetClipboardData(fmt)
            data = _read_handle(handle) if handle else None
            if data is not None:
                items.append((fmt, data))
    return items


def write(items):
    """Replace the clipboard contents; an empty list leaves the clipboard empty."""
    with _opened():
        if not _user32.EmptyClipboard():
            raise ClipboardError("无法清空剪贴板")
        for fmt, data in items:
            handle = _kernel32.GlobalAlloc(_GMEM_MOVEABLE, max(1, len(data)))
            if not handle:
                continue
            pointer = _kernel32.GlobalLock(handle)
            if not pointer:
                _kernel32.GlobalFree(handle)
                continue
            ctypes.memmove(pointer, data, len(data))
            _kernel32.GlobalUnlock(handle)
            if not _user32.SetClipboardData(fmt, handle):
                _kernel32.GlobalFree(handle)


def _dib_header_length(dib):
    """Bytes before the pixels of a packed DIB: header, colour masks and palette. ValueError for data that is not
    a whole DIB."""
    if len(dib) < 40:
        raise ValueError("DIB data too short (%d bytes)" % len(dib))
    header_size, = struct.unpack_from("<I", dib, 0)
    if header_size < 40:
        raise ValueError("unsupported DIB header size %d" % header_size)
    bits, compression = struct.unpack_from("<HI", dib, 14)
    colors_used, = struct.unpack_from("<I", dib, 32)
    length = header_size
    if header_size == 40 and compression == 3:
        length += 12
    elif header_size == 40 and compression == 6:
        length += 16
    if colors_used:
        length += 4 * colors_used
    elif bits <= 8:
        length += 4 * (1 << bits)
    if length > len(dib):
        raise ValueError("DIB header claims %d bytes, the data has %d" % (length, len(dib)))
    return length


def dib_to_bmp_bytes(dib):
    offset = 14 + _dib_header_length(dib)
    return b"BM" + struct.pack("<IHHI", 14 + len(dib), 0, 0, offset) + dib


def bmp_bytes_to_dib(data):
    if data[:2] != b"BM" or len(data) < 14:
        raise ValueError("not a BMP file")
    offset, = struct.unpack_from("<I", data, 10)
    body = data[14:]
    return body[:_dib_header_length(body)] + data[offset:]
