"""Cutting an image file to a shape with Windows' own GDI+, which needs neither an image library nor Cinema 4D."""
import ctypes
import os
import uuid
from ctypes import wintypes

# Antigravity saves its JPEGs at close to the highest quality; a cut image is saved the same way, so that it looks no
# different from the one it was cut from.
JPEG_QUALITY = 100
_PNG, _JPEG = "557CF406-1A04-11D3-9A73-0000F81EF32E", "557CF401-1A04-11D3-9A73-0000F81EF32E"
_QUALITY = "1D5BE4B5-FA4A-452D-9CDD-5DB35105E7EB"
_ENCODERS = {".png": _PNG, ".jpg": _JPEG, ".jpeg": _JPEG}
_gdiplus = None


class ImagingError(OSError):
    pass


class _StartupInput(ctypes.Structure):
    _fields_ = [("GdiplusVersion", ctypes.c_uint32), ("DebugEventCallback", ctypes.c_void_p),
                ("SuppressBackgroundThread", wintypes.BOOL), ("SuppressExternalCodecs", wintypes.BOOL)]


class _Guid(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8)]


class _EncoderParameter(ctypes.Structure):
    _fields_ = [("Guid", _Guid), ("NumberOfValues", ctypes.c_uint32), ("Type", ctypes.c_uint32),
                ("Value", ctypes.c_void_p)]


class _EncoderParameters(ctypes.Structure):
    _fields_ = [("Count", ctypes.c_uint32), ("Parameter", _EncoderParameter * 1)]


def _guid(text):
    return _Guid.from_buffer_copy(uuid.UUID(text).bytes_le)


def _library():
    global _gdiplus
    if _gdiplus is None:
        library, handle = ctypes.WinDLL("gdiplus"), ctypes.c_void_p
        # Handles are pointers: without these declarations ctypes would pass them as 32-bit numbers.
        for name, arguments in {
            "GdiplusStartup": (ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(_StartupInput), handle),
            "GdipCreateBitmapFromFile": (ctypes.c_wchar_p, ctypes.POINTER(handle)),
            "GdipGetImageWidth": (handle, ctypes.POINTER(ctypes.c_uint)),
            "GdipGetImageHeight": (handle, ctypes.POINTER(ctypes.c_uint)),
            "GdipGetImagePixelFormat": (handle, ctypes.POINTER(ctypes.c_int)),
            "GdipCloneBitmapAreaI": (ctypes.c_int,) * 5 + (handle, ctypes.POINTER(handle)),
            "GdipSaveImageToFile": (handle, ctypes.c_wchar_p, ctypes.POINTER(_Guid), handle),
            "GdipDisposeImage": (handle,),
        }.items():
            function = getattr(library, name)
            function.argtypes, function.restype = arguments, ctypes.c_int
        library.GdiplusShutdown.argtypes, library.GdiplusShutdown.restype = (ctypes.c_size_t,), None
        _gdiplus = library
    return _gdiplus


def _check(status, doing):
    if status:
        raise ImagingError("%s失败（GDI+ 状态 %d）" % (doing, status))


def crop_box(width, height, ratio):
    """The middle of a width × height image that has the shape `ratio` ("21:9"), as (x, y, width, height)."""
    across, down = (int(number) for number in ratio.split(":"))
    if width * down > height * across:  # wider than the shape: the sides go
        kept = max(1, round(height * across / down))
        return (width - kept) // 2, 0, kept, height
    kept = max(1, round(width * down / across))
    return 0, (height - kept) // 2, width, kept


def crop_to_ratio(path, ratio):
    """Cuts the image file `path` down to the shape `ratio` ("21:9"), keeping its middle; returns the new
    (width, height). An image that has the shape already is not rewritten.

    ImagingError when the file cannot be read as an image or is of a kind that cannot be written (PNG and JPEG
    can); the file is then left as it was.
    """
    encoder = _ENCODERS.get(os.path.splitext(path)[1].lower())
    if encoder is None:
        raise ImagingError("这种格式的图片裁不了：%s" % os.path.basename(path))
    library, token = _library(), ctypes.c_size_t()
    _check(library.GdiplusStartup(ctypes.byref(token), ctypes.byref(_StartupInput(1, None, False, False)), None),
           "启动图像组件")
    image, part = ctypes.c_void_p(), ctypes.c_void_p()
    temporary, saved = path + ".tmp", False
    try:
        _check(library.GdipCreateBitmapFromFile(path, ctypes.byref(image)), "读取图片")
        width, height, pixel_format = ctypes.c_uint(), ctypes.c_uint(), ctypes.c_int()
        _check(library.GdipGetImageWidth(image, ctypes.byref(width)), "读取图片宽度")
        _check(library.GdipGetImageHeight(image, ctypes.byref(height)), "读取图片高度")
        _check(library.GdipGetImagePixelFormat(image, ctypes.byref(pixel_format)), "读取图片格式")
        box = crop_box(width.value, height.value, ratio)
        if box[2:] == (width.value, height.value):
            return box[2:]
        _check(library.GdipCloneBitmapAreaI(box[0], box[1], box[2], box[3], pixel_format.value, image,
                                            ctypes.byref(part)), "裁剪图片")
        parameters = None
        if encoder == _JPEG:
            quality = ctypes.c_uint32(JPEG_QUALITY)
            parameters = ctypes.byref(_EncoderParameters(1, (_EncoderParameter * 1)(
                _EncoderParameter(_guid(_QUALITY), 1, 4, ctypes.addressof(quality)))))
        _check(library.GdipSaveImageToFile(part, temporary, ctypes.byref(_guid(encoder)), parameters), "保存图片")
        saved = True
    finally:
        # The source stays locked until it is let go of, so the result takes its place only afterwards.
        for handle in (part, image):
            if handle:
                library.GdipDisposeImage(handle)
        library.GdiplusShutdown(token)
        if not saved:
            try:
                os.remove(temporary)
            except OSError:
                pass
    os.replace(temporary, path)
    return box[2:]
