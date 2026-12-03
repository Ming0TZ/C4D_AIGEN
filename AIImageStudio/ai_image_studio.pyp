"""AI 生图工作台: generate images from Cinema 4D views with the local Antigravity or Codex, and let it model in the
scene from the result."""
import os
import sys

import c4d

# Maxon's reserved test id; replace with a registered id before giving the plugin to anyone else.
PLUGIN_ID = 1000007
PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))

if PLUGIN_DIR not in sys.path:
    sys.path.insert(0, PLUGIN_DIR)
# Drop cached modules so "Reload Python Plugins" picks up code changes.
for _name in [n for n in sys.modules if n == "imgstudio" or n.startswith("imgstudio.")]:
    del sys.modules[_name]

from imgstudio import ui_dialog  # noqa: E402


class StudioCommand(c4d.plugins.CommandData):
    dialog = None

    def _dialog(self):
        if self.dialog is None:
            self.dialog = ui_dialog.StudioDialog()
        return self.dialog

    def Execute(self, doc):
        # Width 0 opens the panel as narrow as its layout allows.
        return self._dialog().Open(c4d.DLG_TYPE_ASYNC, PLUGIN_ID, -1, -1, 0, 980)

    def RestoreLayout(self, sec_ref):
        return self._dialog().Restore(PLUGIN_ID, sec_ref)


if __name__ == "__main__":
    if c4d.plugins.FindPlugin(PLUGIN_ID) is None:
        c4d.plugins.RegisterCommandPlugin(PLUGIN_ID, "AI 生图工作台", 0, None,
                                          "用本机的 Antigravity 或 Codex 在后台生图、照图建模", StudioCommand())
    else:
        print("[AIImageStudio] 插件 ID %d 已被其他插件占用，未注册" % PLUGIN_ID)
