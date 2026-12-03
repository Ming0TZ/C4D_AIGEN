"""Getting images out of Cinema 4D: render-view capture, Picture Viewer grab, clipboard, files and screen snips."""
import os
import tempfile
import time

import c4d

from . import store, winclip

PV_COPY = 430000733  # Picture Viewer "Copy"; only verified on Cinema 4D 2026.4
HW = c4d.RDATA_RENDERENGINE_PREVIEWHARDWARE
MAX_CAPTURE_SIDE = 4096
FALLBACK_SIZE = (1280, 720)
FILTER_OFF = ("GRID", "BASEGRID", "WORLDAXIS", "HORIZON", "HUD", "NULL", "CAMERA", "LIGHT", "DEFORMER", "FIELD",
              "JOINT", "GUIDELINES", "OTHER", "OBJECTHANDLES", "MULTIAXIS", "HANDLES", "SDSCAGE", "NGONLINES",
              "ONION")


class CaptureError(Exception):
    pass


def capture_render_view(doc):
    """Off-screen Viewport Renderer image of the render view, cropped to the safe frame, without editor overlays.

    The size is the render settings' resolution, scaled down proportionally when a side exceeds MAX_CAPTURE_SIDE.
    Works on a clone, so the user's document and render settings stay untouched.
    """
    clone = doc.GetClone(c4d.COPYFLAGS_DOCUMENT)
    if clone is None:
        raise CaptureError("无法复制当前场景")
    rd = clone.GetActiveRenderData()
    post = rd.GetFirstVideoPost()
    while post is not None:
        following = post.GetNext()
        if post.GetType() == HW:
            post.Remove()
        post = following
    # Display filters only take effect on the Viewport Renderer's own settings, not on the BaseDraw.
    vp = c4d.documents.BaseVideoPost(HW)
    rd.InsertVideoPost(vp)
    for key in FILTER_OFF:
        vp[getattr(c4d, "VP_PREVIEWHARDWARE_DISPLAYFILTER_" + key)] = False
    vp[c4d.VP_PREVIEWHARDWARE_DATA_SHOWPATH] = False
    vp[c4d.VP_PREVIEWHARDWARE_ANTIALIASING] = 8
    vp[c4d.VP_PREVIEWHARDWARE_SSAO] = True
    vp[c4d.VP_PREVIEWHARDWARE_SHADOW] = True

    bc = rd.GetDataInstance()
    xres, yres = int(round(bc[c4d.RDATA_XRES] or 0)), int(round(bc[c4d.RDATA_YRES] or 0))
    width, height = store.fit_within(*((xres, yres) if xres > 0 and yres > 0 else FALLBACK_SIZE),
                                     limit=MAX_CAPTURE_SIDE)
    bc[c4d.RDATA_RENDERENGINE] = HW
    bc[c4d.RDATA_XRES] = float(width)
    bc[c4d.RDATA_YRES] = float(height)
    bc[c4d.RDATA_GLOBALSAVE] = False
    bc[c4d.RDATA_SAVEIMAGE] = False
    bc[c4d.RDATA_MULTIPASS_ENABLE] = False
    bc[c4d.RDATA_MULTIPASS_SAVEIMAGE] = False
    bc[c4d.RDATA_FRAMESEQUENCE] = c4d.RDATA_FRAMESEQUENCE_CURRENTFRAME
    bc[c4d.RDATA_SHOWHUD] = False
    bc[c4d.RDATA_RENDERDOODLE] = False

    bmp = c4d.bitmaps.BaseBitmap()
    if bmp.Init(width, height, 24) != c4d.IMAGERESULT_OK:
        raise CaptureError("内存不足，无法创建 %d×%d 的图像" % (width, height))
    # Without RENDERFLAGS_EXTERNAL the Viewport Renderer stalls for about 30 seconds and returns a blank image.
    flags = c4d.RENDERFLAGS_EXTERNAL | c4d.RENDERFLAGS_NODOCUMENTCLONE
    result = c4d.documents.RenderDocument(clone, bc, bmp, flags)
    if result != c4d.RENDERRESULT_OK:
        raise CaptureError("视窗渲染失败（返回码 %s）" % result)
    view = doc.GetRenderBaseDraw()
    return bmp, (view.GetName() if view is not None else "视图")


def bitmap_from_file(path):
    if not path or not os.path.isfile(path):
        return None
    bmp = c4d.bitmaps.BaseBitmap()
    result = bmp.InitWith(path)
    status = result[0] if isinstance(result, tuple) else result
    return bmp if status == c4d.IMAGERESULT_OK else None


def _bitmap_from_bytes(data, suffix):
    fd, path = tempfile.mkstemp(suffix=suffix, prefix="aistudio_")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        return bitmap_from_file(path)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def bitmap_from_dib(dib):
    return _bitmap_from_bytes(winclip.dib_to_bmp_bytes(dib), ".bmp")


def clipboard_bitmap(attempts=10):
    """The image on the clipboard, or None; winclip.ClipboardError while another program holds the clipboard."""
    png = winclip.read(winclip.format_id("PNG"), attempts)
    if png:
        bmp = _bitmap_from_bytes(png, ".png")
        if bmp is not None:
            return bmp
    dib = winclip.read_dib(attempts)
    if dib:
        try:
            return bitmap_from_dib(dib)
        except ValueError:
            return None
    return None


def scaled(bmp, max_side):
    """24-bit copy whose longer side is at most `max_side`; also drops any alpha channel."""
    width, height = bmp.GetBw(), bmp.GetBh()
    if width <= 0 or height <= 0:
        raise CaptureError("图片是空的")
    scale = min(1.0, float(max_side) / max(width, height))
    out = c4d.bitmaps.BaseBitmap()
    if out.Init(max(1, int(round(width * scale))), max(1, int(round(height * scale))), 24) != c4d.IMAGERESULT_OK:
        raise CaptureError("内存不足")
    bmp.ScaleIt(out, 256, True, False)
    return out


def save_png(bmp, path):
    if bmp.Save(path, c4d.FILTER_PNG) != c4d.IMAGERESULT_OK:
        raise CaptureError("无法保存图片：%s" % path)


def save_reference(bmp, path, max_side=2048):
    out = scaled(bmp, max_side)
    save_png(out, path)
    return out.GetBw(), out.GetBh()


def copy_bitmap_to_clipboard(bmp):
    fd, path = tempfile.mkstemp(suffix=".bmp", prefix="aistudio_")
    os.close(fd)
    try:
        if scaled(bmp, 100000).Save(path, c4d.FILTER_BMP) != c4d.IMAGERESULT_OK:
            raise CaptureError("无法转换图片")
        with open(path, "rb") as f:
            data = f.read()
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    winclip.write([(winclip.CF_DIB, winclip.bmp_bytes_to_dib(data))])


def grab_picture_viewer(attempts=10):
    """The image currently shown in the Picture Viewer, or None when the viewer is closed.

    Uses the viewer's Copy command and puts the user's clipboard back afterwards. winclip.ClipboardError means
    another program held the clipboard (`attempts` tries for the first look, see winclip) and the clipboard is as it
    was, so trying again later is safe. CaptureError means the user's clipboard could not be put back.
    """
    if not c4d.IsCommandEnabled(PV_COPY):
        return None
    saved = winclip.backup(attempts)
    try:
        c4d.CallCommand(PV_COPY)
        if c4d.GetC4DClipboardOwner() != c4d.CLIPBOARDOWNER_PICTUREVIEWER:
            return None
        dib = winclip.read_dib()
    finally:
        try:
            winclip.write(saved)
        except winclip.ClipboardError as exc:
            raise CaptureError("取图后没能把剪贴板里原来的内容放回去（%s），剪贴板里现在是渲染图" % exc) from None
    try:
        return bitmap_from_dib(dib) if dib else None
    except ValueError:
        return None


def start_region_snip():
    token = winclip.sequence_number()
    os.startfile("ms-screenclip:")
    return token


def poll_region_snip(token):
    """The snip once it is on the clipboard, else None. Tries the clipboard once, so a poll never waits for it:
    winclip.ClipboardError while another program holds it."""
    if winclip.sequence_number() == token:
        return None
    return clipboard_bitmap(attempts=1)


class RenderWatcher:
    """Reports the moment an external render (Shift+R, render queue) finishes."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._was_running = False
        self._quiet_until = 0.0

    def suppress(self, seconds=1.0):
        self._was_running = False
        self._quiet_until = self._clock() + seconds

    def poll(self):
        running = bool(c4d.CheckIsRunning(c4d.CHECKISRUNNING_EXTERNALRENDERING))
        finished = self._was_running and not running
        self._was_running = running
        return finished and self._clock() >= self._quiet_until
