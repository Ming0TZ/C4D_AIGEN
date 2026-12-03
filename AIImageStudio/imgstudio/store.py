"""Reference queue and result gallery, both backed by plain folders."""
import ctypes
import json
import os
import re
import struct
import time
import winreg
from ctypes import wintypes
from dataclasses import dataclass

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff")
_JPEG_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
# The names the plugin gives its own files. Only files named like this are ever deleted or rotated, so a user's own
# "refs" or "backups" folder stays safe when it becomes part of the output folder.
_OWN_NAMES = {
    "refs": re.compile(r"ref_\d{6}_[A-Za-z0-9]+(?:_\d+)?\.png", re.IGNORECASE),
    "backups": re.compile(r".+_\d{8}_\d{6}(?:_\d+)?\.(?:c4d|json)", re.IGNORECASE),
}


def _own(kind, name):
    return bool(_OWN_NAMES[kind].fullmatch(name))


def foreign_files(folder, kind):
    """Names of the files in a "refs" or "backups" folder that the plugin did not make; it leaves those alone."""
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return [n for n in names if os.path.isfile(os.path.join(folder, n)) and not _own(kind, n)]


def _jpeg_size(f):
    f.seek(2)
    while True:
        byte = f.read(1)
        while byte and byte != b"\xff":
            byte = f.read(1)
        while byte == b"\xff":
            byte = f.read(1)
        if not byte:
            return None
        marker = byte[0]
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:
            continue
        if marker in (0xD9, 0xDA):
            return None
        raw = f.read(2)
        if len(raw) < 2:
            return None
        length = struct.unpack(">H", raw)[0]
        if length < 2:
            return None
        if marker in _JPEG_SOF:
            data = f.read(5)
            if len(data) < 5:
                return None
            height, width = struct.unpack(">HH", data[1:5])
            return width, height
        f.seek(length - 2, 1)


def image_size(path):
    try:
        with open(path, "rb") as f:
            head = f.read(26)
            if head[:8] == b"\x89PNG\r\n\x1a\n" and len(head) >= 24:
                return struct.unpack(">II", head[16:24])
            if head[:2] == b"BM" and len(head) >= 26:
                if struct.unpack("<I", head[14:18])[0] == 12:
                    return struct.unpack("<HH", head[18:22])
                width, height = struct.unpack("<ii", head[18:26])
                return width, abs(height)
            if head[:2] == b"\xff\xd8":
                return _jpeg_size(f)
    except (OSError, struct.error):
        return None
    return None


def image_complete(path):
    """Whether a PNG, JPEG or WebP file ends the way its format says it must. A file cut off while it was being
    written does not; neither does a file of another kind, which cannot be told."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - 8))
            tail = f.read()
    except OSError:
        return False
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return tail == b"IEND\xaeB`\x82"
    if head[:2] == b"\xff\xd8":
        return size > 4 and tail.endswith(b"\xff\xd9")
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return struct.unpack("<I", head[4:8])[0] + 8 <= size
    return False


def fit_within(width, height, limit):
    """(width, height) shrunk proportionally so that neither side exceeds `limit`; smaller sizes are kept."""
    scale = min(1.0, float(limit) / max(width, height))
    return max(1, int(round(width * scale))), max(1, int(round(height * scale)))


def unique_path(folder, stem, ext):
    candidate = os.path.join(folder, stem + ext)
    n = 2
    while os.path.exists(candidate):
        candidate = os.path.join(folder, "%s_%d%s" % (stem, n, ext))
        n += 1
    return candidate


def backups_to_delete(paths, keep):
    """All but the `keep` most recently modified backups the plugin saved; other scene files are never listed."""
    ordered = sorted((p for p in paths if p.lower().endswith(".c4d") and _own("backups", os.path.basename(p))),
                     key=_mtime, reverse=True)
    return ordered[max(0, keep):]


def _listed(folder):
    try:
        return [os.path.join(folder, name) for name in os.listdir(folder)]
    except OSError:
        return []


def rotate_backups(folder, keep):
    """Deletes all but the `keep` newest backups the plugin saved in `folder`, each with its record; returns them."""
    doomed = backups_to_delete(_listed(folder), keep)
    for path in doomed:
        for victim in (path, _meta_path(path)):
            try:
                os.remove(victim)
            except OSError:
                pass
    return doomed


def latest_backup(folder):
    """The newest backup the plugin saved in `folder`, or None."""
    newest = backups_to_delete(_listed(folder), 0)
    return newest[0] if newest else None


def backup_origin(path):
    """(document name, folder) of the scene a backup was taken from. A backup without its record (older versions of
    the plugin wrote none) gives the name in its file name and no folder; so does a folder that no longer exists."""
    record = read_meta(path)
    name, folder = record.get("document"), record.get("folder")
    if not isinstance(name, str) or not name:
        name = re.sub(r"_\d{8}_\d{6}(?:_\d+)?\.c4d$", "", os.path.basename(path), flags=re.IGNORECASE)
    if not isinstance(folder, str) or not os.path.isdir(folder):
        folder = ""
    return name, folder


def restored_name(document_name, folder):
    """The name a backup opens under: its scene's name marked as restored, and not taken yet in `folder`."""
    stem = document_name or ""
    if stem.lower().endswith(".c4d"):
        stem = stem[:-4]
    stem = stem or "未标题"
    number = 1
    while True:
        name = "%s（恢复%s）.c4d" % (stem, "" if number == 1 else " %d" % number)
        if not folder or not os.path.exists(os.path.join(folder, name)):
            return name
        number += 1


def _meta_path(image_path):
    return os.path.splitext(image_path)[0] + ".json"


def write_meta(image_path, data):
    """Records how a result image was made, in a .json file next to it."""
    with open(_meta_path(image_path), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def read_meta(image_path):
    try:
        with open(_meta_path(image_path), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


@dataclass
class RefItem:
    path: str
    source: str
    size: tuple = None
    checked: bool = True  # sent with the next generation or modeling turn


class _FILETIME(ctypes.Structure):
    _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]


def process_start_time():
    """When this process (Cinema 4D) started, as a Unix time; None when Windows cannot tell."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(_FILETIME),) * 4
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    times = [_FILETIME() for _ in range(4)]
    if not kernel32.GetProcessTimes(kernel32.GetCurrentProcess(), *[ctypes.byref(t) for t in times]):
        return None
    return ((times[0].high << 32) | times[0].low) / 1e7 - 11644473600.0


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p),
                ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]


_DRIVE_FIXED = 3


_EXPLORER_POLICY = "Software\\Microsoft\\Windows\\CurrentVersion\\Policies\\Explorer"
_BITBUCKET = "Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\BitBucket\\Volume\\"


def _registry_number(root, key, name):
    """A number stored in the registry, or None when it is not there."""
    try:
        with winreg.OpenKey(root, key) as handle:
            value, _kind = winreg.QueryValueEx(handle, name)
    except OSError:
        return None
    return value if isinstance(value, int) else None


def _volume_id(drive):
    """The "{…}" id Windows gives the volume of a drive such as "C:", or None."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetVolumeNameForVolumeMountPointW.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    name = ctypes.create_unicode_buffer(64)
    if not kernel32.GetVolumeNameForVolumeMountPointW(drive + "\\", name, 64):
        return None
    found = re.search(r"\{[0-9A-Fa-f-]+\}", name.value)
    return found.group(0) if found else None


def bin_switched_off(drive, number=_registry_number, volume_id=_volume_id):
    """Whether Windows is set to delete files on this drive for good instead of moving them to the Recycle Bin:
    "Don't move files to the Recycle Bin" in the bin's properties, or the policy that does the same for every drive."""
    if any(number(root, _EXPLORER_POLICY, "NoRecycleFiles") == 1
           for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)):
        return True
    volume = volume_id(drive)
    return bool(volume) and number(winreg.HKEY_CURRENT_USER, _BITBUCKET + volume, "NukeOnDelete") == 1


def recycle_bin_available(path, switched_off=bin_switched_off):
    """Whether files deleted at `path` can go to the Recycle Bin. Only local fixed drives have one, and only while it
    is not switched off; network folders, USB sticks and the like delete files for good."""
    path = os.path.abspath(path)
    if path.startswith("\\\\?\\") and not path[4:].upper().startswith("UNC\\"):
        path = path[4:]
    drive = os.path.splitdrive(path)[0]
    if len(drive) != 2 or drive[1] != ":":
        return False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetDriveTypeW.argtypes = (wintypes.LPCWSTR,)
    kernel32.GetDriveTypeW.restype = wintypes.UINT
    return kernel32.GetDriveTypeW(drive + "\\") == _DRIVE_FIXED and not switched_off(drive)


def delete_files(paths):
    """Deletes files for good; raises OSError when one of them cannot be deleted."""
    for path in paths:
        if os.path.exists(path):
            os.remove(path)


def move_to_recycle_bin(paths, owner=None):
    """Moves files to the Windows Recycle Bin, from where they can be restored; raises OSError when that fails.

    Should a file not fit in the bin after all (it is larger than the bin may get), Windows asks before it deletes
    the file for good, in a window owned by `owner` (default: this thread's active window, which is Cinema 4D's).
    """
    paths = [os.path.abspath(p) for p in paths if os.path.exists(p)]
    if not paths:
        return
    names = ctypes.create_unicode_buffer("\0".join(paths) + "\0\0")  # a list ends with an empty name
    # No FOF_NOCONFIRMATION: with it, Windows deletes a file that cannot be recycled without asking (tested on a
    # network path). Without it, recycling asks only if the user turned on Explorer's delete confirmation.
    fo_delete, fof_silent, fof_allowundo, fof_noerrorui, fof_wantnukewarning = 3, 0x4, 0x40, 0x400, 0x4000
    user32 = ctypes.WinDLL("user32")
    user32.GetActiveWindow.restype = wintypes.HWND
    operation = _SHFILEOPSTRUCTW(owner or user32.GetActiveWindow(), fo_delete, ctypes.addressof(names), None,
                                 fof_silent | fof_allowundo | fof_noerrorui | fof_wantnukewarning, False, None, None)
    shell32 = ctypes.WinDLL("shell32")
    shell32.SHFileOperationW.argtypes = (ctypes.POINTER(_SHFILEOPSTRUCTW),)
    result = shell32.SHFileOperationW(ctypes.byref(operation))
    if operation.fAnyOperationsAborted:
        raise OSError("已取消，%s没有删除" % ("文件" if all(os.path.exists(p) for p in paths) else "有的文件"))
    if result or any(os.path.exists(p) for p in paths):
        raise OSError("没能移到回收站（错误码 %d）" % result)


class RefQueue:
    def __init__(self, folder):
        self.folder = os.path.abspath(folder)
        os.makedirs(self.folder, exist_ok=True)
        self.items = []
        self.selected = -1
        self._held = False
        self._doomed = []

    def hold(self):
        """While a job may be reading the references, removed ones leave the queue but keep their files."""
        self._held = True

    def release(self):
        """Deletes the files of references removed while held."""
        self._held = False
        doomed, self._doomed = self._doomed, []
        for path in doomed:
            self._delete_own_file(path)

    def purge_folder(self, before):
        """Starts an empty queue and deletes the plugin's reference files last changed before `before` (None deletes
        nothing). Files the plugin did not make are left alone.

        Files from this Cinema 4D run stay even when this queue does not know them: another open panel may use them.
        """
        if before is not None:
            for name in os.listdir(self.folder):
                path = os.path.join(self.folder, name)
                if _own("refs", name) and os.path.isfile(path) and _mtime(path) < before:
                    try:
                        os.remove(path)
                    except OSError:
                        pass
        self.items = []
        self.selected = -1

    def new_path(self, source_tag):
        tag = re.sub(r"[^A-Za-z0-9]+", "", source_tag) or "img"
        return unique_path(self.folder, "ref_%s_%s" % (time.strftime("%H%M%S"), tag), ".png")

    def add(self, path, source, checked=True):
        self.items.append(RefItem(path, source, image_size(path), checked))
        self.selected = len(self.items) - 1
        return self.selected

    def toggle(self, index):
        item = self.items[index]
        item.checked = not item.checked
        return item.checked

    def move_to_front(self, index):
        if 0 <= index < len(self.items):
            self.items.insert(0, self.items.pop(index))
            self.selected = 0

    def drop_missing(self):
        """Removes the items whose file is gone and returns their paths."""
        missing = [item.path for item in self.items if not os.path.isfile(item.path)]
        if missing:
            current = self.items[self.selected] if 0 <= self.selected < len(self.items) else None
            self.items = [item for item in self.items if item.path not in missing]
            kept = [i for i, item in enumerate(self.items) if item is current]
            self.selected = kept[0] if kept else min(self.selected, len(self.items) - 1)
        return missing

    def _delete_own_file(self, path):
        if os.path.dirname(os.path.abspath(path)) != self.folder:
            return
        if self._held:
            self._doomed.append(path)
            return
        try:
            os.remove(path)
        except OSError:
            pass

    def remove(self, index):
        if not 0 <= index < len(self.items):
            return
        self._delete_own_file(self.items.pop(index).path)
        if self.selected > index or self.selected >= len(self.items):
            self.selected -= 1

    def clear(self):
        for item in self.items:
            self._delete_own_file(item.path)
        self.items = []
        self.selected = -1

    def number(self, index):
        """The 图N this item is sent as (its place among the checked items), or None when it is not sent."""
        if not self.items[index].checked:
            return None
        return sum(1 for item in self.items[:index + 1] if item.checked)

    def label(self, index):
        number = self.number(index)
        return ("图%d · %s" % (number, self.items[index].source) if number
                else "不发送 · %s" % self.items[index].source)

    def paths(self):
        return [item.path for item in self.items]

    def send_paths(self):
        """The checked references in queue order: 图1, 图2, …"""
        return [item.path for item in self.items if item.checked]


class Gallery:
    def __init__(self, folder):
        self.folder = os.path.abspath(folder)
        os.makedirs(self.folder, exist_ok=True)
        self.paths = []
        self.index = -1

    def refresh(self):
        current = self.current()
        try:
            names = os.listdir(self.folder)
        except OSError:
            names = []
        files = [os.path.join(self.folder, n) for n in names if n.lower().endswith(IMAGE_EXTS)]
        files.sort(key=lambda p: (_mtime(p), p))
        self.paths = files
        self.index = files.index(current) if current in files else len(files) - 1

    def new_path(self, stem, ext):
        return unique_path(self.folder, stem, ext)

    def add(self, path):
        if path not in self.paths:
            self.paths.append(path)
        self.index = self.paths.index(path)

    def current(self):
        return self.paths[self.index] if 0 <= self.index < len(self.paths) else None

    def step(self, delta):
        if self.paths:
            self.index = max(0, min(len(self.paths) - 1, self.index + delta))

    def position(self):
        return (self.index + 1 if self.paths else 0), len(self.paths)

    @staticmethod
    def _with_records(paths):
        return list(paths) + [_meta_path(p) for p in paths if os.path.isfile(_meta_path(p))]

    def remove(self, path, trash):
        """Hands the image and its prompt record to `trash` (which raises when it fails), then shows the next image.

        When `trash` fails, the gallery shows what is left in the folder."""
        if path not in self.paths:
            return
        try:
            trash(self._with_records([path]))
        except OSError:
            self.refresh()
            raise
        index = self.paths.index(path)
        self.paths.pop(index)
        self.index = min(index, len(self.paths) - 1)

    def clear(self, trash):
        try:
            trash(self._with_records(self.paths))
        except OSError:
            self.refresh()
            raise
        self.paths = []
        self.index = -1
