"""The AI 生图工作台 dialog: capture references, send prompts to the engine, browse and use the results."""
import os
import subprocess
import threading
import time
import traceback

import c4d

from . import agent_chat, c4d_capture, codex_chat, jobs, prompts, scene_backup, settings, store, ui_widgets, winclip
from .engines.antigravity import NOT_RUNNING, AntigravityEngine
from .engines.base import GenerateRequest
from .engines.codex import NOT_INSTALLED, CodexEngine

TITLE = "AI 生图工作台"

ID_ENGINE, ID_STATUS, ID_CHECK, ID_TABS = 1001, 1002, 1003, 1010
ID_CAP_VIEW, ID_CAP_SNIP, ID_CAP_CLIP, ID_CAP_FILE, ID_AUTO_RENDER = 1101, 1102, 1103, 1104, 1105
ID_REF_STRIP, ID_REF_INFO, ID_ATTACH = 1201, 1202, 1203
ID_REF_COPY, ID_REF_VIEW, ID_REF_DELETE, ID_REF_CLEAR, ID_REF_FIRST = 1204, 1205, 1206, 1207, 1208
ID_TEMPLATE, ID_ASPECT, ID_QUALITY, ID_LOCK, ID_NEGATIVE, ID_PROMPT = 1301, 1302, 1303, 1304, 1305, 1306
ID_SEND, ID_STOP, ID_CLEAR_PROMPT, ID_MODEL_REFS = 1307, 1308, 1309, 1310
ID_PREVIEW, ID_GAL_PREV, ID_GAL_NEXT, ID_GAL_PASTE = 1401, 1403, 1404, 1405
ID_GAL_TO_REF, ID_GAL_COPY, ID_GAL_FOLDER, ID_GAL_MODEL = 1406, 1409, 1410, 1411
ID_GAL_DELETE, ID_GAL_CLEAR = 1412, 1413
ID_LOG, ID_LOG_CLEAR = 1501, 1502
ID_BAR_CHECK, ID_BAR_CAPTURE, ID_BAR_REFS, ID_BAR_SEND, ID_BAR_GALLERY = 1701, 1702, 1703, 1704, 1705
ID_SET_MODEL, ID_SET_TIMEOUT, ID_SET_ARCHIVE, ID_SET_CODEX_MODEL = 1601, 1602, 1603, 1604
ID_SET_OUTDIR, ID_SET_OUTDIR_PICK, ID_SET_OUTDIR_OPEN, ID_SET_TEMPLATES_OPEN = 1605, 1606, 1607, 1608
ID_SET_CHAT_MODEL, ID_SET_CHAT_TIMEOUT, ID_SET_BACKUP, ID_SET_BACKUP_KEEP = 1611, 1612, 1613, 1614
ID_SET_OPEN_BACKUP, ID_SET_BACKUP_DIR, ID_SET_CHAT_ARCHIVE = 1615, 1616, 1617
ID_SET_CHAT_ENGINE, ID_SET_CODEX_CHAT_MODEL = 1618, 1619
G_BASE = 2000

TIMER_MS = 200
GRAB_WINDOW_S = 3.0
SNIP_TIMEOUT_S = 60.0
MAX_LOG_LINES = 500
THUMB_SIDE = 300
MODEL_MAX_REFERENCES = 6
MODEL_EVENT_PREFIX = {"tool": "建模 · ", "say": "AI：", "reply": "AI：", "warn": "⚠ ", "error": "✗ "}

# Engines in settings.ENGINES order: the name, the top drop-down's item, and the settings keys of its two models.
ENGINE_NAMES = {"antigravity": "Antigravity", "codex": "Codex"}
ENGINE_ITEMS = ["Antigravity 后台生图", "Codex 后台生图"]
MODEL_KEYS = {"antigravity": ("model", "chat_model"), "codex": ("codex_model", "codex_chat_model")}
CHAT_ENGINE_CHOICES = tuple((engine_id, ENGINE_NAMES[engine_id]) for engine_id in settings.ENGINES)
# Errors that mean the engine itself is missing, rather than that one job failed.
ENGINE_DOWN = (NOT_RUNNING, NOT_INSTALLED)
# Where store.recycle_bin_available says no: deleting there is for good, and the panel asks first.
NO_BIN = "不经过回收站（网络文件夹、U 盘，或者这个盘关掉了回收站）"

# The main panel's buttons, drawn by ui_widgets.ButtonBar: (command id, label, tooltip, takes spare width).
BARS = {
    ID_BAR_CHECK: [(ID_CHECK, "检测", "重新检测所选的生图引擎", False)],
    ID_BAR_CAPTURE: [
        (ID_CAP_VIEW, "捕捉渲染视图", "按渲染设置的分辨率捕捉 Shift+R 会渲染的视图，加入参考图", True),
        (ID_CAP_SNIP, "框选截图", "调起 Windows 截图，框选一块屏幕加入参考图", True),
        (ID_CAP_CLIP, "剪贴板粘贴", "把剪贴板里的图片加入参考图", True),
        (ID_CAP_FILE, "添加本地图", "从电脑里选一张图片加入参考图", True),
    ],
    ID_BAR_REFS: [
        (ID_REF_COPY, "复制", "把选中的参考图复制到剪贴板", False),
        (ID_REF_VIEW, "查看", "在图片查看器里看选中的参考图", False),
        (ID_REF_FIRST, "设为图1", "把选中的参考图挪到最前面，作为图1", False),
        (ID_REF_DELETE, "删除", "从队列里删除选中的参考图", False),
        (ID_REF_CLEAR, "清空", "清空参考图队列", False),
    ],
    ID_BAR_SEND: [
        (ID_SEND, "◆ 生图", "用提示词生成一张图；勾了“生图时附带参考图”时一起发送勾选的参考图", True),
        (ID_MODEL_REFS, "▲ 按参考图建模", "让 AI 照勾选的参考图在当前场景里建模，或在同一条对话里接着改", True),
        (ID_STOP, "■ 停止", "停掉正在进行的生图或建模", False),
        (ID_CLEAR_PROMPT, "清空词", "清空提示词和排除要素", False),
    ],
    ID_BAR_GALLERY: [
        (ID_GAL_PREV, "◀", "上一张", True),
        (ID_GAL_NEXT, "▶", "下一张", True),
        (ID_GAL_PASTE, "粘贴", "把剪贴板里的图片放进画廊", True),
        (ID_GAL_TO_REF, "设为参考图", "把这张图加入参考图队列", True),
        (ID_GAL_MODEL, "▲ 按此图建模", "照这张图开一条新对话建模", True),
        (ID_GAL_COPY, "复制", "把这张图复制到剪贴板", True),
        (ID_GAL_FOLDER, "目录", "在资源管理器里打开画廊目录，并选中这张图", True),
        (ID_GAL_DELETE, "删除", "把这张图移到回收站", True),
        (ID_GAL_CLEAR, "清空", "把画廊里的图全部移到回收站", True),
    ],
}
# The template list grows with the panel; this is as narrow as it gets, clipping long template names.
TEMPLATE_MIN_W = 100


class StudioDialog(c4d.gui.GeDialog):
    def __init__(self):
        super().__init__()
        self._group_id = G_BASE
        self.prefs_dir = os.path.join(c4d.storage.GeGetC4DPath(c4d.C4D_PATH_PREFS), "AIImageStudio")
        self.settings_path = os.path.join(self.prefs_dir, "settings.json")
        self.templates_path = os.path.join(self.prefs_dir, "templates.json")
        self.settings = settings.load(self.settings_path)
        template_problems = []
        self.templates = prompts.load_templates(self.templates_path, warn=template_problems.append)
        self.engines = {"antigravity": AntigravityEngine(), "codex": CodexEngine()}
        self.engine = self.engines[self.settings["engine"]]
        self.caps = self.engine.capabilities()
        self.jobs = jobs.JobRunner()
        self.job_kind = None
        self.check_quiet = False
        self.engine_status = "◌ 正在检测 %s…" % self.caps.name
        self.status_text = self.engine_status
        self.last_busy_second = -1
        self.focus_log = False
        self.watcher = c4d_capture.RenderWatcher()
        self.grab_deadline = None
        self.snip = None
        self.strip = ui_widgets.ThumbStrip()
        self.strip.on_select = self._on_ref_selected
        self.strip.on_open = self._on_ref_open
        self.strip.on_toggle = self._on_ref_toggle
        self.preview = ui_widgets.ImageView("生成结果会显示在这里（双击在图片查看器中打开）")
        self.preview.on_open = self._on_gallery_view
        self.bars = {bar_id: ui_widgets.ButtonBar(buttons) for bar_id, buttons in BARS.items()}
        self.bar_of = {cid: bar for bar in self.bars.values() for cid in bar.ids()}
        for bar in self.bars.values():
            bar.on_click = lambda cid: self.Command(cid, c4d.BaseContainer())
        aspect = self.settings["aspect"]
        # Drop-down lists, checkboxes and the log are drawn by the panel too, addressed by the ids C4D gadgets had.
        self.drawn = {
            ID_ENGINE: ui_widgets.Dropdown(ENGINE_ITEMS, settings.ENGINES.index(self.settings["engine"])),
            ID_TEMPLATE: ui_widgets.Dropdown([name for name, _text in self.templates], self.settings["template"],
                                             min_width=TEMPLATE_MIN_W),
            ID_ASPECT: ui_widgets.Dropdown(self._aspect_items(), self._aspect_index(aspect)),
            # Wide enough for every engine's labels, so switching engines leaves the layout as it is.
            ID_QUALITY: ui_widgets.Dropdown(self._quality_items(self.caps), enabled=len(self.caps.qualities) > 1,
                                            fit=[label for engine in self.engines.values()
                                                 for label in self._quality_items(engine.capabilities())]),
            ID_AUTO_RENDER: ui_widgets.CheckBox("自动捕获 Shift+R", self.settings["auto_capture_render"]),
            ID_ATTACH: ui_widgets.CheckBox("生图时附带参考图", self.settings["attach_references"]),
            ID_LOCK: ui_widgets.CheckBox("严格锁定 3D 构图与透视", self.settings["lock_composition"]),
            ID_LOG: ui_widgets.LogView(),
        }
        for cid in (ID_ENGINE, ID_TEMPLATE, ID_ASPECT, ID_AUTO_RENDER, ID_ATTACH, ID_LOCK):
            self.drawn[cid].on_change = lambda cid=cid: self.Command(cid, c4d.BaseContainer())
        self.engine_box, self.quality_box = self.drawn[ID_ENGINE], self.drawn[ID_QUALITY]
        self.template_box, self.aspect_box = self.drawn[ID_TEMPLATE], self.drawn[ID_ASPECT]
        self.auto_render_box, self.attach_box, self.lock_box = (self.drawn[ID_AUTO_RENDER], self.drawn[ID_ATTACH],
                                                                self.drawn[ID_LOCK])
        self.log_view = self.drawn[ID_LOG]
        self.log_view.on_clear = lambda: self.Command(ID_LOG_CLEAR, c4d.BaseContainer())
        self.preview_path = None
        self.preview_bitmap = None
        self.thumbs = {}
        self.prompt_text = ""
        self.negative_text = ""
        self.log_lines = []
        self.pending_meta = None
        self.trash = store.move_to_recycle_bin
        self.delete_for_good = store.delete_files
        self.model_turn = 0
        self.model_tools = 0
        self.model_requested = ""
        self.pending_turn = None
        self.last_backup = None
        self._open_folders()
        for problem in template_problems:
            self.log("⚠ " + problem)
        self.chat_engine = self.settings["chat_engine"]
        self.chat = self._make_chat(self.chat_engine)
        self.handlers = {
            ID_ENGINE: self._on_engine,
            ID_CHECK: lambda: self._start_check(quiet=False),
            ID_CAP_VIEW: self._on_capture_view,
            ID_CAP_SNIP: self._on_capture_snip,
            ID_CAP_CLIP: self._on_paste_reference,
            ID_CAP_FILE: self._on_add_file,
            ID_AUTO_RENDER: lambda: self._set("auto_capture_render", self.auto_render_box.checked),
            ID_ATTACH: lambda: self._set("attach_references", self.attach_box.checked),
            ID_REF_COPY: self._on_ref_copy,
            ID_REF_VIEW: lambda: self._on_ref_open(self.refs.selected),
            ID_REF_DELETE: self._on_ref_delete,
            ID_REF_CLEAR: self._on_ref_clear,
            ID_REF_FIRST: self._on_ref_first,
            ID_TEMPLATE: lambda: self._set("template", self.template_box.selected),
            ID_ASPECT: self._on_aspect,
            ID_LOCK: lambda: self._set("lock_composition", self.lock_box.checked),
            ID_NEGATIVE: self._on_negative_edit,
            ID_PROMPT: self._on_prompt_edit,
            ID_SEND: self._on_send,
            ID_MODEL_REFS: self._on_model_from_refs,
            ID_STOP: self._on_stop,
            ID_CLEAR_PROMPT: self._on_clear_prompt,
            ID_GAL_PREV: lambda: self._step_gallery(-1),
            ID_GAL_NEXT: lambda: self._step_gallery(1),
            ID_GAL_PASTE: self._on_gallery_paste,
            ID_GAL_TO_REF: self._on_gallery_to_ref,
            ID_GAL_MODEL: self._on_model_from_result,
            ID_GAL_DELETE: self._on_gallery_delete,
            ID_GAL_CLEAR: self._on_gallery_clear,
            ID_GAL_COPY: self._on_gallery_copy,
            ID_GAL_FOLDER: self._on_gallery_folder,
            ID_LOG_CLEAR: self._on_log_clear,
            ID_SET_MODEL: lambda: self._set("model", self._choice(ID_SET_MODEL, settings.MODEL_IDS)),
            ID_SET_CODEX_MODEL: lambda: self._set("codex_model",
                                                  self._choice(ID_SET_CODEX_MODEL, settings.CODEX_MODEL_IDS)),
            ID_SET_TIMEOUT: lambda: self._set("timeout_s", self.GetInt32(ID_SET_TIMEOUT)),
            ID_SET_ARCHIVE: lambda: self._set("archive", self.GetBool(ID_SET_ARCHIVE)),
            ID_SET_OUTDIR_PICK: self._on_pick_output_dir,
            ID_SET_OUTDIR_OPEN: lambda: os.startfile(self.output_dir()),
            ID_SET_TEMPLATES_OPEN: lambda: os.startfile(self.templates_path),
            ID_SET_CHAT_ENGINE: self._on_chat_engine,
            ID_SET_CHAT_MODEL: lambda: self._set("chat_model", self._choice(ID_SET_CHAT_MODEL, settings.MODEL_IDS)),
            ID_SET_CODEX_CHAT_MODEL: lambda: self._set("codex_chat_model", self._choice(ID_SET_CODEX_CHAT_MODEL,
                                                                                        settings.CODEX_MODEL_IDS)),
            ID_SET_CHAT_TIMEOUT: lambda: self._set("chat_timeout_s", self.GetInt32(ID_SET_CHAT_TIMEOUT)),
            ID_SET_BACKUP: lambda: self._set("chat_backup", self.GetBool(ID_SET_BACKUP)),
            ID_SET_BACKUP_KEEP: lambda: self._set("backup_keep", self.GetInt32(ID_SET_BACKUP_KEEP)),
            ID_SET_CHAT_ARCHIVE: lambda: self._set("chat_archive_on_new", self.GetBool(ID_SET_CHAT_ARCHIVE)),
            ID_SET_OPEN_BACKUP: self._on_open_backup,
            ID_SET_BACKUP_DIR: self._on_open_backup_dir,
        }
        self.log("生图工作台已就绪。生图：%s，建模：%s" % (ENGINE_NAMES[self.settings["engine"]],
                                                ENGINE_NAMES[self.chat_engine]))

    # ------------------------------------------------------------------ folders and settings

    def output_dir(self):
        return self.settings["output_dir"] or settings.default_output_dir()

    def _open_folders(self):
        root = self.output_dir()
        try:
            self.refs = store.RefQueue(os.path.join(root, "refs"))
            self.gallery = store.Gallery(os.path.join(root, "gallery"))
        except OSError as exc:
            fallback = settings.default_output_dir()
            self.log("输出目录不可用（%s），改用默认目录 %s" % (exc, fallback))
            self.settings["output_dir"] = ""
            self.refs = store.RefQueue(os.path.join(fallback, "refs"))
            self.gallery = store.Gallery(os.path.join(fallback, "gallery"))
        self.refs.purge_folder(store.process_start_time())
        self.gallery.refresh()
        for kind, folder in (("refs", self.refs.folder), ("backups", self._backup_dir())):
            foreign = store.foreign_files(folder, kind)
            if foreign:
                self.log("%s 文件夹里有 %d 个文件不是插件建的，插件不会删除或改动它们：%s" % (
                    folder, len(foreign), "、".join(sorted(foreign)[:3]) + ("…" if len(foreign) > 3 else "")))

    def _set(self, key, value):
        self.settings[key] = value
        try:
            settings.save(self.settings_path, self.settings)
        except OSError as exc:
            self.log("保存设置失败：%s" % exc)

    def _combo(self, cid, count):
        return max(0, min(count - 1, self.GetInt32(cid)))

    def Enable(self, cid, enabled):
        """Buttons on a ButtonBar are enabled there; every other id is a C4D gadget."""
        bar = self.bar_of.get(cid)
        if bar is None:
            return c4d.gui.GeDialog.Enable(self, cid, enabled)
        bar.set_enabled(cid, enabled)
        return True

    def _choice(self, cid, values):
        return values[self._combo(cid, len(values))]

    def _fill_combo(self, cid, choices, value):
        """choices: (value, label) pairs, shown in this order."""
        self.FreeChildren(cid)
        for index, (_value, label) in enumerate(choices):
            self.AddChild(cid, index, label)
        values = [choice for choice, _label in choices]
        self.SetInt32(cid, values.index(value) if value in values else 0)

    # ------------------------------------------------------------------ engines

    def _aspect_items(self):
        return ["自动（匹配参考图）"] + list(self.caps.aspect_ratios)

    def _aspect_index(self, aspect):
        return self.caps.aspect_ratios.index(aspect) + 1 if aspect in self.caps.aspect_ratios else 0

    @staticmethod
    def _quality_items(caps):
        return [q + ("（固定）" if len(caps.qualities) == 1 else "") for q in caps.qualities]

    def _on_engine(self):
        engine_id = settings.ENGINES[self.engine_box.selected]
        if self._busy():
            self.engine_box.set_items(ENGINE_ITEMS, settings.ENGINES.index(self.settings["engine"]))
            self.log("任务进行中，结束后再切换生图引擎")
            return
        if engine_id == self.settings["engine"]:
            return
        self._set("engine", engine_id)
        self.engine = self.engines[engine_id]
        self.caps = self.engine.capabilities()
        self.aspect_box.set_items(self._aspect_items(), self._aspect_index(self.settings["aspect"]))
        self.quality_box.set_items(self._quality_items(self.caps))
        self.quality_box.set_enabled(len(self.caps.qualities) > 1)
        self._refresh_ref_info()
        self.log("生图引擎改为 %s" % self.caps.name)
        self._start_check(quiet=False)

    def _on_chat_engine(self):
        engine_id = self._choice(ID_SET_CHAT_ENGINE, settings.ENGINES)
        if engine_id != self.settings["chat_engine"]:
            self._set("chat_engine", engine_id)
            self.log("建模引擎改为 %s" % ENGINE_NAMES[engine_id])

    def _make_chat(self, engine_id):
        if engine_id == "codex":
            return codex_chat.CodexModelingChat(work_dir=os.path.join(self.output_dir(), "codex_work"))
        return agent_chat.ModelingChat()

    # ------------------------------------------------------------------ layout

    def _gid(self):
        self._group_id += 1
        return self._group_id

    def _section(self, title, cols=1, scale_v=False):
        flags = c4d.BFH_SCALEFIT | (c4d.BFV_SCALEFIT if scale_v else c4d.BFV_TOP)
        self.GroupBegin(self._gid(), flags, cols, 0, title)
        self.GroupBorder(c4d.BORDER_GROUP_IN | c4d.BORDER_WITH_TITLE_BOLD)
        self.GroupBorderSpace(5, 2, 5, 3)
        self.GroupSpace(4, 3)

    def _row(self, cols, flags=c4d.BFH_SCALEFIT):
        self.GroupBegin(self._gid(), flags, cols, 0)
        self.GroupSpace(4, 2)

    def CreateLayout(self):
        self._group_id = G_BASE
        self.SetTitle(TITLE)
        self.GroupBorderSpace(6, 4, 6, 6)
        self.GroupSpace(4, 4)
        self._row(4)
        self.AddStaticText(0, c4d.BFH_LEFT, name="生图引擎:")
        self.AddUserArea(ID_ENGINE, c4d.BFH_LEFT)
        self.AddStaticText(ID_STATUS, c4d.BFH_SCALEFIT, name="")
        self.AddUserArea(ID_BAR_CHECK, c4d.BFH_RIGHT)
        self.GroupEnd()

        self.TabGroupBegin(ID_TABS, c4d.BFH_SCALEFIT | c4d.BFV_SCALEFIT, c4d.TAB_TABS)
        self._layout_main_tab()
        self._layout_settings_tab()
        self.GroupEnd()

        self.AddUserArea(ID_LOG, c4d.BFH_SCALEFIT)

        self.AttachUserArea(self.strip, ID_REF_STRIP)
        self.AttachUserArea(self.preview, ID_PREVIEW)
        for bar_id, bar in self.bars.items():
            self.AttachUserArea(bar, bar_id)
        for cid, area in self.drawn.items():
            self.AttachUserArea(area, cid)
        return True

    def _layout_main_tab(self):
        self.GroupBegin(self._gid(), c4d.BFH_SCALEFIT | c4d.BFV_SCALEFIT, 1, 0, "视图捕捉与生图")
        self.GroupBorderSpace(0, 2, 0, 0)
        self.GroupSpace(0, 2)

        self._section("① 捕捉 C4D 视图 / 渲染成图 / 自定义截图")
        self._row(2)
        self.AddUserArea(ID_BAR_CAPTURE, c4d.BFH_SCALEFIT)
        self.AddUserArea(ID_AUTO_RENDER, c4d.BFH_RIGHT)
        self.GroupEnd()
        self.GroupEnd()

        self._section("② 参考图队列（勾选的图按 图1、图2… 一起发送；双击看大图，滚轮左右滚动）")
        self.AddUserArea(ID_REF_STRIP, c4d.BFH_SCALEFIT | c4d.BFV_TOP)
        self._row(3)
        # Starting with the widest usual text makes C4D keep room for it when the panel is at its narrowest.
        self.AddStaticText(ID_REF_INFO, c4d.BFH_SCALEFIT, name="参考图 99 张 · 勾选 99")
        self.AddUserArea(ID_ATTACH, c4d.BFH_RIGHT)
        self.AddUserArea(ID_BAR_REFS, c4d.BFH_RIGHT)
        self.GroupEnd()
        self.GroupEnd()

        self._section("③ 生图控制与提示词")
        self._row(6)
        self.AddStaticText(0, c4d.BFH_LEFT, name="快捷模板:")
        self.AddUserArea(ID_TEMPLATE, c4d.BFH_SCALEFIT)
        self.AddStaticText(0, c4d.BFH_LEFT, name="比例:")
        self.AddUserArea(ID_ASPECT, c4d.BFH_LEFT)
        self.AddStaticText(0, c4d.BFH_LEFT, name="画质:")
        self.AddUserArea(ID_QUALITY, c4d.BFH_LEFT)
        self.GroupEnd()
        self._row(3)
        self.AddUserArea(ID_LOCK, c4d.BFH_LEFT)
        self.AddStaticText(0, c4d.BFH_LEFT, name="排除要素(可选):")
        self.AddEditText(ID_NEGATIVE, c4d.BFH_SCALEFIT)
        self.GroupEnd()
        self.AddMultiLineEditText(ID_PROMPT, c4d.BFH_SCALEFIT, 0, 38, c4d.DR_MULTILINE_WORDWRAP)
        self.AddUserArea(ID_BAR_SEND, c4d.BFH_SCALEFIT)
        self.GroupEnd()

        self._section("④ 生成结果画廊", scale_v=True)
        self.AddUserArea(ID_PREVIEW, c4d.BFH_SCALEFIT | c4d.BFV_SCALEFIT)
        # Double-clicking the preview opens the Picture Viewer, so the row has no separate view button.
        self.AddUserArea(ID_BAR_GALLERY, c4d.BFH_SCALEFIT)
        self.GroupEnd()

        self.GroupEnd()

    def _layout_settings_tab(self):
        self.GroupBegin(self._gid(), c4d.BFH_SCALEFIT | c4d.BFV_SCALEFIT, 1, 0, "连接与引擎设置")
        self.GroupBorderSpace(0, 4, 0, 0)

        self._section("生图", cols=2)
        self.AddStaticText(0, c4d.BFH_LEFT, name="Antigravity 模型:")
        self.AddComboBox(ID_SET_MODEL, c4d.BFH_LEFT, 320)
        self.AddStaticText(0, c4d.BFH_LEFT, name="Codex 模型:")
        self.AddComboBox(ID_SET_CODEX_MODEL, c4d.BFH_LEFT, 320)
        self.AddStaticText(0, c4d.BFH_LEFT, name="超时（秒）:")
        self.AddEditNumberArrows(ID_SET_TIMEOUT, c4d.BFH_LEFT, 90)
        self.AddStaticText(0, c4d.BFH_LEFT, name="")
        self.AddCheckbox(ID_SET_ARCHIVE, c4d.BFH_LEFT, 0, 0, name="生成完成后归档这次的对话")
        self.GroupEnd()

        self._section("建模（按此图建模 / 按参考图建模）", cols=2)
        self.AddStaticText(0, c4d.BFH_LEFT, name="引擎:")
        self.AddComboBox(ID_SET_CHAT_ENGINE, c4d.BFH_LEFT, 320)
        self.AddStaticText(0, c4d.BFH_LEFT, name="Antigravity 模型:")
        self.AddComboBox(ID_SET_CHAT_MODEL, c4d.BFH_LEFT, 320)
        self.AddStaticText(0, c4d.BFH_LEFT, name="Codex 模型:")
        self.AddComboBox(ID_SET_CODEX_CHAT_MODEL, c4d.BFH_LEFT, 320)
        self.AddStaticText(0, c4d.BFH_LEFT, name="单轮超时（秒）:")
        self.AddEditNumberArrows(ID_SET_CHAT_TIMEOUT, c4d.BFH_LEFT, 90)
        self.AddStaticText(0, c4d.BFH_LEFT, name="")
        self.AddCheckbox(ID_SET_BACKUP, c4d.BFH_LEFT, 0, 0, name="建模前自动备份场景")
        self.AddStaticText(0, c4d.BFH_LEFT, name="备份保留份数:")
        self.AddEditNumberArrows(ID_SET_BACKUP_KEEP, c4d.BFH_LEFT, 90)
        self.AddStaticText(0, c4d.BFH_LEFT, name="")
        self.AddCheckbox(ID_SET_CHAT_ARCHIVE, c4d.BFH_LEFT, 0, 0, name="“按此图建模”开始新对话时归档旧对话")
        self.AddStaticText(0, c4d.BFH_LEFT, name="备份:")
        self._row(2, c4d.BFH_LEFT)
        self.AddButton(ID_SET_OPEN_BACKUP, c4d.BFH_LEFT, name="打开最近一次备份")
        self.AddButton(ID_SET_BACKUP_DIR, c4d.BFH_LEFT, name="打开备份目录")
        self.GroupEnd()
        self.GroupEnd()

        self._section("输出与模板", cols=2)
        self.AddStaticText(0, c4d.BFH_LEFT, name="输出目录:")
        self._row(3)
        self.AddStaticText(ID_SET_OUTDIR, c4d.BFH_SCALEFIT, name="")
        self.AddButton(ID_SET_OUTDIR_PICK, c4d.BFH_RIGHT, name="更改…")
        self.AddButton(ID_SET_OUTDIR_OPEN, c4d.BFH_RIGHT, name="打开")
        self.GroupEnd()
        self.AddStaticText(0, c4d.BFH_LEFT, name="快捷模板:")
        self.AddButton(ID_SET_TEMPLATES_OPEN, c4d.BFH_LEFT, name="编辑模板文件…")
        self.GroupEnd()

        self._section("说明")
        # Static text cannot wrap and sets the panel's minimum width, so each line stays short.
        for line in (
            "生图和建模分别交给本机的 Antigravity 或 Codex。",
            "Antigravity 要保持运行；Codex 装好并登录即可，不用开窗口。",
            "每次生图新建一条对话，消耗所选引擎的额度。",
            "Antigravity 出图约 1K，Codex 稍大，画质都不可调。",
            "勾选的参考图按 图1、图2… 一起发送，锁定构图时以图1为准。",
            "生图最多带 3 张参考图（Codex 5 张），建模最多 6 张。",
            "“捕捉渲染视图”按渲染设置的分辨率出图，超过 4096 像素按比例缩小。",
            "“■ 停止”直接停掉正在进行的生图或建模，包括子代理。",
            "生图的模型只负责把提示词交给生图工具；建模推荐用 Neon。",
            "生图和建模后，日志里写出实际用的模型。",
            "建模由代理通过 C4D 的 MCP 直接改当前场景，常要几分钟。",
            "Codex 建模用它自己配置里的 cinema4d MCP。",
            "“按此图建模”开新对话；“按参考图建模”在同一条对话里接着改。",
            "编辑模板文件后，重启 Cinema 4D 生效。",
        ):
            self.AddStaticText(0, c4d.BFH_SCALEFIT, name=line)
        self.GroupEnd()

        self.GroupEnd()

    # ------------------------------------------------------------------ values

    def _set_number(self, cid, key):
        lowest, highest, step = settings.RANGES[key]
        self.SetInt32(cid, int(self.settings[key]), min=lowest, max=highest, step=step)

    def InitValues(self):
        self._fill_combo(ID_SET_MODEL, settings.MODELS, self.settings["model"])
        self._fill_combo(ID_SET_CODEX_MODEL, settings.CODEX_MODELS, self.settings["codex_model"])
        self._set_number(ID_SET_TIMEOUT, "timeout_s")
        self.SetBool(ID_SET_ARCHIVE, self.settings["archive"])

        self._fill_combo(ID_SET_CHAT_ENGINE, CHAT_ENGINE_CHOICES, self.settings["chat_engine"])
        self._fill_combo(ID_SET_CHAT_MODEL, settings.MODELS, self.settings["chat_model"])
        self._fill_combo(ID_SET_CODEX_CHAT_MODEL, settings.CODEX_MODELS, self.settings["codex_chat_model"])
        self._set_number(ID_SET_CHAT_TIMEOUT, "chat_timeout_s")
        self.SetBool(ID_SET_BACKUP, self.settings["chat_backup"])
        self._set_number(ID_SET_BACKUP_KEEP, "backup_keep")
        self.SetBool(ID_SET_CHAT_ARCHIVE, self.settings["chat_archive_on_new"])
        self.SetString(ID_PROMPT, self.prompt_text)
        self.SetString(ID_NEGATIVE, self.negative_text)
        self.SetString(ID_SET_OUTDIR, self.output_dir())

        self._refresh_refs()
        self._show_gallery()
        self._render_log()
        self._set_status(self.status_text)
        self._update_buttons()
        # C4D focuses the first input after opening, which is now the exclude field; the first timer tick moves the
        # focus to the log, which passes keys on to Cinema 4D.
        self.focus_log = True
        self.SetTimer(TIMER_MS)
        # The timer stands still while the panel is closed. A job that ended meanwhile is taken up now, before
        # anything new starts, or its result would be mistaken for that of the check below.
        self._pump_jobs()
        if not self._busy():
            self._start_check(quiet=True)
        return True

    def Command(self, cid, msg):
        handler = self.handlers.get(cid)
        if handler is not None:
            try:
                handler()
            except Exception:
                self._report_exception("操作")
        return True

    def Timer(self, msg):
        try:
            if self.focus_log:
                self.focus_log = False
                self.Activate(ID_LOG)
            self._pump_jobs()
            self._tick_busy_status()
            self._tick_render_watch()
            self._tick_snip()
        except Exception:
            self._report_exception("后台检查")

    # ------------------------------------------------------------------ log and status

    def log(self, text):
        stamp = time.strftime("[%H:%M:%S] ")
        self.log_lines.extend(stamp + line for line in (str(text).splitlines() or [""]))
        del self.log_lines[:-MAX_LOG_LINES]
        if self.IsOpen():
            self._render_log()

    def _render_log(self):
        self.log_view.set_lines(self.log_lines)

    def _on_log_clear(self):
        self.log_lines = []
        self._render_log()

    def _report_exception(self, what):
        details = traceback.format_exc()
        print("[AIImageStudio] " + details)
        self.log("%s出错：%s（详情见 Python 控制台）" % (what, details.strip().splitlines()[-1]))

    def _set_status(self, text):
        self.status_text = text
        if self.IsOpen():
            self.SetString(ID_STATUS, text)

    def _update_buttons(self):
        busy = self._busy()
        self.Enable(ID_SEND, not busy)
        self.Enable(ID_MODEL_REFS, not busy)
        self.Enable(ID_GAL_MODEL, not busy and self.gallery.current() is not None)
        # While a job runs the AI may still be reading a gallery image, so nothing leaves the gallery then.
        self.Enable(ID_GAL_DELETE, not busy and self.gallery.current() is not None)
        self.Enable(ID_GAL_CLEAR, not busy and bool(self.gallery.paths))
        self.Enable(ID_STOP, busy and self.job_kind in ("generate", "model") and not self.jobs.cancelled())
        self.Enable(ID_CHECK, not busy)
        self.engine_box.set_enabled(not busy)
        self.Enable(ID_SET_CHAT_ENGINE, not busy)
        self.Enable(ID_SET_OUTDIR_PICK, not busy)

    def _tick_busy_status(self):
        if self.job_kind not in ("generate", "model") or not self.jobs.running():
            return
        seconds = int(self.jobs.elapsed())
        if seconds == self.last_busy_second:
            return
        self.last_busy_second = seconds
        if self.job_kind == "generate":
            self._set_status("◌ 生成中… 已等待 %d 秒" % seconds)
        elif self.jobs.cancelled():
            self._set_status("◌ 正在停止建模… 已 %d 秒 · 已调用 %d 个工具" % (seconds, self.model_tools))
        else:
            self._set_status("◌ 建模中… 已 %d 秒 · 已调用 %d 个工具" % (seconds, self.model_tools))

    # ------------------------------------------------------------------ background jobs

    def _busy(self):
        """A job is running, or one has ended and its result still waits for the timer to take it."""
        return self.jobs.running() or self.job_kind is not None

    def _start_check(self, quiet):
        if self._busy():
            return
        engine = self.engine
        self.check_quiet = quiet
        self._start_job("check", lambda log, cancel: engine.check())
        self._set_status("◌ 正在检测 %s…" % self.caps.name)

    def _start_job(self, kind, fn, *args):
        """Every background job starts here. While one runs, removed references keep their files, because the job may
        still be reading them."""
        self.jobs.start(fn, *args)  # raises when a job is already running, before anything here changed
        self.job_kind = kind
        self.refs.hold()
        self._update_buttons()

    def _pump_jobs(self):
        for kind, value in self.jobs.drain():
            # One event that fails to show must not lose the ones drained with it, such as the job's end.
            try:
                if kind == "log":
                    self._log_job_event(value)
                elif kind == "error":
                    self.log("任务出错：" + value)
                    self._job_finished(None)
                else:
                    self._job_finished(value)
            except Exception:
                self._report_exception("处理任务结果")

    def _log_job_event(self, value):
        if not isinstance(value, tuple):
            self.log(value)
            return
        event_kind, text = value
        if event_kind == "tool":
            self.model_tools += 1
        self.log(MODEL_EVENT_PREFIX.get(event_kind, "") + text)

    def _job_finished(self, value):
        kind, self.job_kind = self.job_kind, None
        try:
            if kind == "check":
                if value is None:
                    self.engine_status = "○ 检测失败"
                else:
                    self.engine_status = ("● " if value.ok else "○ ") + value.message
                    if not self.check_quiet or not value.ok:
                        self.log("%s：%s" % (self.caps.name, value.message))
                self._set_status(self.engine_status)
            elif kind == "generate":
                self._generation_finished(value)
            elif kind == "model_check":
                self._model_check_finished(value)
            elif kind == "model":
                self._model_finished(value)
        finally:
            # Whatever happened above, the panel must not stay locked as if the job were still running.
            if not self._busy():
                self.refs.release()
            self._update_buttons()
        if (kind == "generate" and value is not None and value.ok and self.engine_status.startswith("○")
                and not self._busy()):
            # The engine evidently works, yet the status bar still says it is not there.
            self._start_check(quiet=True)

    def _generation_finished(self, result):
        meta, self.pending_meta = self.pending_meta, None
        if result is None:
            self._set_status(self.engine_status)
            return
        requested = (meta or {}).get("model", "")
        if result.stopped:
            self._set_status(self.engine_status)
            self.log("生图已停止")
            return
        if not result.ok:
            if result.error in ENGINE_DOWN:
                self.engine_status = "○ " + result.error
            self._set_status(self.engine_status)
            self.log("生成失败：" + result.error)
            self._warn_model(requested, result.model)
            return
        self._set_status(self.engine_status)
        if meta is not None:
            try:
                store.write_meta(result.image_path, dict(meta, created=time.strftime("%Y-%m-%d %H:%M:%S")))
            except OSError as exc:
                self.log("没能记录这张图的生图信息：%s" % exc)
        self.gallery.add(result.image_path)
        self._show_gallery()
        size = store.image_size(result.image_path)
        self.log("生成完成：%s（%s，用时 %.0f 秒%s）" % (os.path.basename(result.image_path),
                                                    "%d×%d" % size if size else "尺寸未知", result.elapsed_s,
                                                    self._model_note(result.model)))
        self._warn_model(requested, result.model)

    @staticmethod
    def _model_note(actual):
        return "，" + settings.model_label(actual) if actual else ""

    def _warn_model(self, requested, actual):
        warning = settings.model_mismatch(requested, actual)
        if warning:
            self.log("⚠ " + warning)

    def _aspect_for(self, references):
        index = self.aspect_box.selected
        if index > 0:
            return self.caps.aspect_ratios[index - 1]
        size = store.image_size(references[0]) if references else None
        if not size:
            rd = c4d.documents.GetActiveDocument().GetActiveRenderData()
            size = (rd[c4d.RDATA_XRES], rd[c4d.RDATA_YRES])
        return prompts.closest_ratio(size[0], size[1], self.caps.aspect_ratios)

    def _on_send(self):
        if self._busy():
            self.log("上一个任务还没结束")
            return
        text = self.GetString(ID_PROMPT)
        index = self.template_box.selected
        template_text = self.templates[index][1] if 0 <= index < len(self.templates) else ""
        if not text.strip() and not template_text.strip():
            self.log("请先输入提示词，或选择一个快捷模板")
            return
        references = []
        if self.attach_box.checked:
            references = self._checked_references(self.caps.max_reference_images, "生图")
        aspect = self._aspect_for(references)
        image_prompt = prompts.build_image_prompt(text, template_text, self.GetString(ID_NEGATIVE),
                                                  ref_count=len(references), lock=self.lock_box.checked)
        engine_id = self.settings["engine"]
        request = GenerateRequest(image_prompt=image_prompt, aspect_ratio=aspect, reference_paths=references,
                                  image_name=prompts.new_image_name(), output_dir=self.gallery.folder,
                                  model=self.settings[MODEL_KEYS[engine_id][0]],
                                  timeout_s=float(self.settings["timeout_s"]), archive=self.settings["archive"])
        self.log("发送生图：比例 %s，参考图 %s，%s · %s" % (
            aspect, "图1–图%d" % len(references) if len(references) > 1 else "图1" if references else "无",
            ENGINE_NAMES[engine_id], settings.model_label(request.model)))
        self.pending_meta = {
            "prompt": text.strip(),
            "template": self.templates[index][0] if 0 <= index < len(self.templates) else "",
            "negative": self.GetString(ID_NEGATIVE).strip(),
            "aspect": aspect,
            "lock_composition": self.lock_box.checked,
            "references": references,
            "engine": engine_id,
            "model": request.model,
            "image_prompt": image_prompt,
        }
        engine = self.engine
        self.last_busy_second = -1
        self._start_job("generate", lambda log, cancel, req: engine.generate(req, log, cancel), request)
        self._set_status("◌ 生成中…")

    def _on_stop(self):
        if not self.jobs.running() or self.jobs.cancelled():
            return
        if self.job_kind == "generate":
            self.jobs.cancel()
            self.log("正在停止生图…")
        elif self.job_kind == "model":
            self.jobs.cancel()
            self.log("正在停止建模…")
        self._update_buttons()

    def _on_clear_prompt(self):
        self.prompt_text = ""
        self.negative_text = ""
        self.SetString(ID_PROMPT, "")
        self.SetString(ID_NEGATIVE, "")

    def _on_prompt_edit(self):
        self.prompt_text = self.GetString(ID_PROMPT)

    def _on_negative_edit(self):
        self.negative_text = self.GetString(ID_NEGATIVE)

    def _on_aspect(self):
        index = self.aspect_box.selected
        self._set("aspect", self.caps.aspect_ratios[index - 1] if index > 0 else "auto")

    # ------------------------------------------------------------------ references

    def _add_reference(self, bmp, tag, source):
        path = self.refs.new_path(tag)
        width, height = c4d_capture.save_reference(bmp, path)
        index = self.refs.add(path, source)
        self.thumbs[path] = c4d_capture.scaled(bmp, THUMB_SIDE)
        self._refresh_refs()
        self.log("已加入参考图：%s（%d×%d）" % (self.refs.label(index), width, height))

    def _selected_ref(self):
        index = self.refs.selected
        return self.refs.items[index] if 0 <= index < len(self.refs.items) else None

    def _refresh_refs(self):
        items = [(self.thumbs.get(item.path), self.refs.label(i), item.checked) for i, item in enumerate(self.refs.items)]
        self.strip.set_items(items, self.refs.selected)
        if self.IsOpen():
            self._refresh_ref_info()

    def _refresh_ref_info(self):
        item = self._selected_ref()
        checked = len(self.refs.send_paths())
        text = "参考图 %d 张 · 勾选 %d" % (len(self.refs.items), checked)
        if checked > self.caps.max_reference_images:
            text += "（生图用前 %d）" % self.caps.max_reference_images
        self.SetString(ID_REF_INFO, text)
        for cid in (ID_REF_COPY, ID_REF_VIEW, ID_REF_DELETE):
            self.Enable(cid, item is not None)
        self.Enable(ID_REF_FIRST, item is not None and self.refs.selected > 0)
        self.Enable(ID_REF_CLEAR, bool(self.refs.items))

    def _on_ref_toggle(self, index):
        if 0 <= index < len(self.refs.items):
            self.refs.toggle(index)
            self._refresh_refs()

    def _on_ref_first(self):
        if self.refs.selected > 0:
            self.refs.move_to_front(self.refs.selected)
            self._refresh_refs()

    def _checked_references(self, limit, purpose):
        """The checked references, 图1 first, up to `limit`; references whose file is gone leave the queue first."""
        missing = self.refs.drop_missing()
        if missing:
            for path in missing:
                self.thumbs.pop(path, None)
            self._refresh_refs()
            self.log("有 %d 张参考图的文件已经不在了，已从队列移除" % len(missing))
        checked = self.refs.send_paths()
        if len(checked) > limit:
            self.log("勾选了 %d 张参考图，%s一次最多用 %d 张：这次用 图1–图%d" % (len(checked), purpose, limit, limit))
        return checked[:limit]

    def _on_ref_selected(self, index):
        self.refs.selected = index
        self._refresh_ref_info()

    def _on_ref_open(self, index):
        if 0 <= index < len(self.refs.items):
            bmp = c4d_capture.bitmap_from_file(self.refs.items[index].path)
            if bmp is None:
                self.log("参考图文件已丢失")
            else:
                c4d.bitmaps.ShowBitmap(bmp)

    def _on_ref_copy(self):
        item = self._selected_ref()
        bmp = c4d_capture.bitmap_from_file(item.path) if item else None
        if bmp is None:
            self.log("没有可复制的参考图")
            return
        c4d_capture.copy_bitmap_to_clipboard(bmp)
        self.log("已复制选中的参考图")

    def _on_ref_delete(self):
        item = self._selected_ref()
        if item is None:
            return
        self.refs.remove(self.refs.selected)
        self.thumbs.pop(item.path, None)
        self._refresh_refs()

    def _on_ref_clear(self):
        self.refs.clear()
        self.thumbs.clear()
        self._refresh_refs()

    def _on_capture_view(self):
        doc = c4d.documents.GetActiveDocument()
        bmp, view_name = c4d_capture.capture_render_view(doc)
        self.watcher.suppress()
        self._add_reference(bmp, "view", view_name)
        rd = doc.GetActiveRenderData()
        xres, yres = int(round(rd[c4d.RDATA_XRES] or 0)), int(round(rd[c4d.RDATA_YRES] or 0))
        if max(xres, yres) > c4d_capture.MAX_CAPTURE_SIDE:
            self.log("渲染设置是 %d×%d，参考图按比例缩小到了 %d×%d" % (xres, yres, bmp.GetBw(), bmp.GetBh()))

    def _on_capture_snip(self):
        self.snip = (c4d_capture.start_region_snip(), time.monotonic() + SNIP_TIMEOUT_S)
        self.log("请在屏幕上框选要截取的区域（60 秒内有效）")

    def _tick_snip(self):
        if self.snip is None:
            return
        token, deadline = self.snip
        try:
            bmp = c4d_capture.poll_region_snip(token)
        except winclip.ClipboardError:
            bmp = None  # another program has the clipboard open for a moment; look again on the next tick
        if bmp is not None:
            self.snip = None
            self._add_reference(bmp, "snip", "截图")
        elif time.monotonic() > deadline:
            self.snip = None
            self.log("框选截图已超时。也可以先按 Win+Shift+S 截图，再点“剪贴板粘贴”")

    def _on_paste_reference(self):
        bmp = c4d_capture.clipboard_bitmap()
        if bmp is None:
            self.log("剪贴板里没有图片")
            return
        self._add_reference(bmp, "clip", "剪贴板")

    def _on_add_file(self):
        path = c4d.storage.LoadDialog(type=c4d.FILESELECTTYPE_IMAGES, title="选择参考图")
        if not path:
            return
        bmp = c4d_capture.bitmap_from_file(path)
        if bmp is None:
            self.log("无法读取这张图片：%s" % path)
            return
        self._add_reference(bmp, "file", "本地")

    def _tick_render_watch(self):
        if self.watcher.poll() and self.settings["auto_capture_render"]:
            self.grab_deadline = time.monotonic() + GRAB_WINDOW_S
        if self.grab_deadline is None:
            return
        try:
            bmp = c4d_capture.grab_picture_viewer(attempts=1)
        except winclip.ClipboardError:
            bmp = None  # another program has the clipboard open for a moment; try again on the next tick
        except c4d_capture.CaptureError as exc:
            self.grab_deadline = None
            self.log("自动捕获渲染图失败：%s" % exc)
            return
        if bmp is not None:
            self.grab_deadline = None
            self._add_reference(bmp, "render", "渲染")
        elif time.monotonic() > self.grab_deadline:
            self.grab_deadline = None
            self.log("渲染已结束，但没能从图片查看器取到图（查看器可能已关闭）")

    # ------------------------------------------------------------------ gallery

    def _show_gallery(self):
        path = self.gallery.current()
        if path != self.preview_path:
            self.preview_path = path
            self.preview_bitmap = c4d_capture.bitmap_from_file(path) if path else None
        index, total = self.gallery.position()
        caption = ""
        if path is not None:
            size = store.image_size(path)
            caption = "第 %d / %d 张  |  %s  |  %s（双击看大图）" % (
                index, total, "%d × %d px" % size if size else "尺寸未知", os.path.basename(path))
        self.preview.set_bitmap(self.preview_bitmap, caption)
        self.Enable(ID_GAL_PREV, index > 1)
        self.Enable(ID_GAL_NEXT, index < total)
        for cid in (ID_GAL_TO_REF, ID_GAL_COPY):
            self.Enable(cid, path is not None)
        busy = self._busy()
        self.Enable(ID_GAL_MODEL, path is not None and not busy)
        self.Enable(ID_GAL_DELETE, path is not None and not busy)
        self.Enable(ID_GAL_CLEAR, total > 0 and not busy)

    def _step_gallery(self, delta):
        self.gallery.step(delta)
        self._show_gallery()

    def _current_result(self):
        path = self.gallery.current()
        if path is None or not os.path.isfile(path):
            self.log("当前没有可用的结果图")
            return None
        return path

    def _on_gallery_paste(self):
        bmp = c4d_capture.clipboard_bitmap()
        if bmp is None:
            self.log("剪贴板里没有图片")
            return
        path = self.gallery.new_path(time.strftime("paste_%Y%m%d_%H%M%S"), ".png")
        c4d_capture.save_png(c4d_capture.scaled(bmp, 100000), path)
        self.gallery.add(path)
        self._show_gallery()
        self.log("已把剪贴板图片放入画廊：%s" % os.path.basename(path))

    def _on_gallery_to_ref(self):
        path = self._current_result()
        bmp = c4d_capture.bitmap_from_file(path) if path else None
        if bmp is not None:
            self._add_reference(bmp, "result", "结果")

    def _on_gallery_view(self):
        if self._current_result() and self.preview_bitmap is not None:
            c4d.bitmaps.ShowBitmap(self.preview_bitmap)

    def _on_gallery_copy(self):
        if self._current_result() and self.preview_bitmap is not None:
            c4d_capture.copy_bitmap_to_clipboard(self.preview_bitmap)
            self.log("已复制当前结果图")

    def _on_gallery_folder(self):
        path = self.gallery.current()
        if path and os.path.isfile(path):
            subprocess.Popen(["explorer", "/select,", path])
        else:
            os.startfile(self.gallery.folder)

    def _confirm(self, text):
        return c4d.gui.QuestionDialog(text)

    def _on_gallery_delete(self):
        path = self.gallery.current()
        if path is None or self._busy():
            return
        name = os.path.basename(path)
        permanent = not store.recycle_bin_available(path)
        if permanent and not self._confirm("%s 所在的位置%s，删除后不能还原。\n确定删除？" % (name, NO_BIN)):
            return
        try:
            self.gallery.remove(path, self.delete_for_good if permanent else self.trash)
        except OSError as exc:
            self.log("删除失败：%s" % exc)
            self._show_gallery()
            return
        self._show_gallery()
        self.log(("已永久删除 %s" if permanent else "已把 %s 移到回收站") % name)

    def _on_gallery_clear(self):
        count = len(self.gallery.paths)
        if not count or self._busy():
            return
        permanent = not store.recycle_bin_available(self.gallery.folder)
        question = ("画廊所在的位置" + NO_BIN + "，删除后不能还原。\n确定删除画廊里的 %d 张图？" if permanent
                    else "把画廊里的 %d 张图移到回收站？\n需要时可以从回收站还原。")
        if not self._confirm(question % count):
            return
        try:
            self.gallery.clear(self.delete_for_good if permanent else self.trash)
        except OSError as exc:
            self.log("清空失败：%s" % exc)
            self._show_gallery()
            return
        self._show_gallery()
        self.log(("已永久删除画廊里的 %d 张图" if permanent else "已把画廊里的 %d 张图移到回收站") % count)

    # ------------------------------------------------------------------ modeling

    def _can_model(self):
        if self._busy():
            self.log("上一个任务还没结束")
            return False
        return True

    def _on_model_from_result(self):
        if not self._can_model():
            return
        path = self._current_result()
        if path is None:
            return
        source_prompt = store.read_meta(path).get("prompt")
        instruction = prompts.build_model_instruction(self.GetString(ID_PROMPT), source_prompt)
        self._start_model_turn("按此图建模", instruction, [path], fresh=True)

    def _on_model_from_refs(self):
        if not self._can_model():
            return
        references = self._checked_references(MODEL_MAX_REFERENCES, "建模")
        text = self.GetString(ID_PROMPT).strip()
        continuing = self.chat.conversation_id is not None
        if not text and not (self.chat.unsent(references) if continuing else references):
            self.log("请先在提示词框里写下要怎么改，或者往参考图队列里加一张新图" if continuing
                     else "请先往参考图队列里加图并勾选（比如把画廊里的图“设为参考图”），或在提示词框里写建模指令")
            return
        self._start_model_turn("按参考图建模", prompts.build_model_instruction(text, revise=continuing), references)

    def _candidate_chat(self, engine_id, fresh):
        """The chat the next turn runs in, and that turn's number. It takes the current chat's place only once its
        engine passed the check, so a failed check leaves the current chat as it was."""
        if fresh:
            return self._make_chat(engine_id), 1
        if engine_id != self.chat_engine:
            # The modeling engine changed in the settings: a new session of that engine carries on with the work.
            chat = self._make_chat(engine_id)
            chat.history = list(self.chat.history)
            return chat, self.model_turn + 1
        return self.chat, self.model_turn + 1

    @staticmethod
    def _close_quietly(chat, archive):
        try:
            chat.close(archive)
        except Exception:
            pass

    def _start_model_turn(self, label, instruction, references, fresh=False):
        """`fresh`: start over in a new chat, the current one then being archived as set, instead of continuing."""
        engine_id = self.settings["chat_engine"]
        chat, turn = self._candidate_chat(engine_id, fresh)
        model = self.settings[MODEL_KEYS[engine_id][1]]
        new = chat.conversation_id is None or chat.model != model
        fresh_refs = references if new else chat.unsent(references)
        self.model_tools = 0
        self.model_requested = model
        self.last_busy_second = -1
        self.log("%s · 第 %d 轮（%s%s · %s）：%s" % (label, turn, "新对话，" if new else "",
                                                 ENGINE_NAMES[engine_id], settings.model_label(model), instruction))
        if references:
            self.log("附参考图：" + "、".join("图%d %s%s" % (n, os.path.basename(p), "" if p in fresh_refs else "（已发过）")
                                         for n, p in enumerate(references, 1)))
        # The engine is checked before the backup, so a missing engine costs neither a backup nor a turn.
        self.pending_turn = dict(chat=chat, engine=engine_id, turn=turn, fresh=fresh, instruction=instruction,
                                 references=references, model=model)
        self._start_job("model_check", lambda log, cancel: chat.check())
        self._set_status("◌ 正在检测 %s…" % ENGINE_NAMES[engine_id])

    def _model_check_finished(self, status):
        turn, self.pending_turn = self.pending_turn, None
        if status is None or not status.ok:
            error = status.message if status is not None else "检测失败"
            self._note_engine_down(turn["engine"], error)
            self.log("建模没有开始：" + error)
            self._set_status(self.engine_status)
            return
        if turn["engine"] == self.settings["engine"]:
            # The same engine makes the images, so this check also tells the status bar it is there.
            self.engine_status = "● " + status.message
        chat = turn["chat"]
        if chat is not self.chat:
            old, self.chat, self.chat_engine = self.chat, chat, turn["engine"]
            if turn["fresh"]:
                if old.conversation_id:
                    threading.Thread(target=self._close_quietly, args=(old, self.settings["chat_archive_on_new"]),
                                     daemon=True).start()
            elif old.conversation_id or old.history:
                self.log("建模换成 %s，开一个新会话接着做（已经建好的内容都在场景里）" % ENGINE_NAMES[turn["engine"]])
        self.model_turn = turn["turn"]
        if self.settings["chat_backup"]:
            self._backup()
        instruction, references, model = turn["instruction"], turn["references"], turn["model"]
        timeout = float(self.settings["chat_timeout_s"])
        self._start_job("model", lambda log, cancel: chat.run_turn(instruction, references, model, timeout,
                                                                   lambda kind, text: log((kind, text)), cancel))
        self.log("代理开始操作当前场景，期间请不要同时编辑场景")
        self._set_status("◌ 建模中…")

    def _note_engine_down(self, engine_id, error):
        """A modeling job found its engine missing; when that engine also makes the images, the status bar shows it."""
        if error in ENGINE_DOWN and engine_id == self.settings["engine"]:
            self.engine_status = "○ " + error

    def _model_finished(self, result):
        c4d.EventAdd()
        turn = self.model_turn
        if self.chat.conversation_id is None:
            self.model_turn = 0
        if result is not None and result.ok:
            if not result.reply and not result.stopped:
                self.log("AI：（没有回复，请在场景里检查结果）")
            spent = "用时 %d 秒，调用 %d 个工具%s" % (result.elapsed_s, result.tool_calls, self._model_note(result.model))
            if result.timed_out:
                self.log("建模第 %d 轮到了单轮时限，代理已停下（%s）。要接着做，在提示词框写“继续”再点“按参考图建模”；"
                         "也可以在设置页调大单轮超时" % (turn, spent))
            elif result.stopped:
                self.log("建模第 %d 轮已停止（%s）。场景里可能留着做了一半的部分，可以按 Ctrl+Z 撤销，"
                         "或在设置页打开这一轮之前的备份" % (turn, spent))
            else:
                self.log("建模第 %d 轮完成（%s）。可以点“捕捉渲染视图”把模型放进参考图，再生图看效果" % (turn, spent))
        elif result is not None:
            self._note_engine_down(self.chat_engine, result.error)
            self.log("建模第 %d 轮未完成：%s" % (turn, result.error))
        if result is not None:
            self._warn_model(self.model_requested, result.model)
        self._set_status(self.engine_status)

    def _backup_dir(self):
        return os.path.join(self.output_dir(), "backups")

    def _backup(self):
        started = time.perf_counter()
        try:
            self.last_backup = scene_backup.backup_document(c4d.documents.GetActiveDocument(), self._backup_dir(),
                                                            int(self.settings["backup_keep"]))
        except Exception as exc:
            self.log("⚠ 场景备份失败：%s。建模照常进行" % exc)
            return
        self.log("已备份当前场景：%s（%.1f 秒）" % (os.path.basename(self.last_backup), time.perf_counter() - started))

    def _latest_backup(self):
        if self.last_backup and os.path.isfile(self.last_backup):
            return self.last_backup
        return store.latest_backup(self._backup_dir())

    def _on_open_backup(self):
        path = self._latest_backup()
        if path is None:
            self.log("还没有场景备份")
            return
        try:
            doc = scene_backup.open_backup(path)
        except OSError as exc:
            self.log("打开备份失败：%s" % exc)
            return
        where = doc.GetDocumentPath()
        self.log("已在新标签页打开备份 %s 的副本“%s”（当前场景没有改动）。副本还没有存盘；%s" % (
            os.path.basename(path), doc.GetDocumentName(),
            "它的保存位置是原场景所在的文件夹，不会写进备份目录，也不会覆盖原场景" if where
            else "原场景没有保存过，保存时会问你存到哪里"))

    def _on_open_backup_dir(self):
        folder = self._backup_dir()
        os.makedirs(folder, exist_ok=True)
        os.startfile(folder)

    # ------------------------------------------------------------------ settings tab

    def _on_pick_output_dir(self):
        if self._busy():
            self.log("任务进行中，结束后再更改输出目录")
            return
        folder = c4d.storage.LoadDialog(flags=c4d.FILESELECT_DIRECTORY, title="选择输出目录", def_path=self.output_dir())
        if not folder:
            return
        self.refs.clear()
        self.thumbs.clear()
        self._set("output_dir", folder)
        self._open_folders()
        self.preview_path = None
        self.SetString(ID_SET_OUTDIR, self.output_dir())
        self._refresh_refs()
        self._show_gallery()
        self.log("输出目录已改为：%s" % self.output_dir())
