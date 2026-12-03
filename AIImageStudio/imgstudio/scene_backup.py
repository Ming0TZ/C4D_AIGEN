"""Backup copies of the active document, taken before the AI changes it."""
import os
import re
import time

import c4d

from . import store

LOAD_FLAGS = (c4d.SCENEFILTER_OBJECTS | c4d.SCENEFILTER_MATERIALS | c4d.SCENEFILTER_DIALOGSALLOWED
              | c4d.SCENEFILTER_PROGRESSALLOWED)


def _stem(doc):
    name = os.path.splitext(doc.GetDocumentName() or "")[0]
    name = re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("._") or "untitled"
    return name[:60]


def backup_document(doc, folder, keep):
    """Saves a copy without changing the document's name, path or modified state; returns the backup path.

    Next to the copy, a record notes the scene's name and folder, so the backup can later open as that scene."""
    os.makedirs(folder, exist_ok=True)
    path = store.unique_path(folder, "%s_%s" % (_stem(doc), time.strftime("%Y%m%d_%H%M%S")), ".c4d")
    flags = c4d.SAVEDOCUMENTFLAGS_DONTADDTORECENTLIST | c4d.SAVEDOCUMENTFLAGS_AUTOSAVE
    if not c4d.documents.SaveDocument(doc, path, flags, c4d.FORMAT_C4DEXPORT):
        raise OSError("无法保存备份：%s" % path)
    try:
        store.write_meta(path, {"document": doc.GetDocumentName(), "folder": doc.GetDocumentPath(),
                                "saved": time.strftime("%Y-%m-%d %H:%M:%S")})
    except OSError:
        pass  # the backup itself is there; it only opens under a plainer name
    store.rotate_backups(folder, max(1, keep))
    return path


def load_backup_copy(path):
    """The backup as a new document named after its scene with “（恢复）” added, placed in that scene's folder.

    Saving it then writes neither into the backup folder, where the rotation would delete it, nor over the scene;
    textures with relative paths resolve as they did. A scene that was never saved gives a document that was never
    saved either, so saving it asks where to.
    """
    if not os.path.isfile(path):
        raise OSError("备份文件不存在：%s" % path)
    doc = c4d.documents.LoadDocument(path, LOAD_FLAGS)
    if doc is None:
        raise OSError("无法打开备份：%s" % path)
    name, folder = store.backup_origin(path)
    doc.SetDocumentName(store.restored_name(name, folder))
    doc.SetDocumentPath(folder)
    doc.SetChanged()
    return doc


def open_backup(path):
    """Opens the backup as a new document tab (see load_backup_copy); the current document is left alone."""
    doc = load_backup_copy(path)
    c4d.documents.InsertBaseDocument(doc)
    c4d.documents.SetActiveDocument(doc)
    c4d.EventAdd()
    return doc
