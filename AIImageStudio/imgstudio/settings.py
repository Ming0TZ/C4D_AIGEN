"""Plugin settings stored as a small JSON file."""
import ctypes
import json
import os

# Antigravity model IDs as its model picker shows them. An ID Antigravity no longer offers is not an error there:
# it silently runs on its default model, so the panel compares this with the model each conversation actually used.
MODELS = (
    ("gemini-4-neon-high", "Gemini 4 Neon（High）"),
    ("gemini-4-hydrogen-medium", "Gemini 4 Hydrogen（Medium）"),
)
MODEL_IDS = tuple(model_id for model_id, _label in MODELS)

ENGINES = ("antigravity", "codex")
# Codex models as "model:reasoning effort"; the engine passes them as `-m <model> -c model_reasoning_effort=<effort>`.
CODEX_MODELS = (
    ("gpt-6.2-sol:low", "GPT-6.2-Sol（Low）"),
    ("gpt-6.2-sol:medium", "GPT-6.2-Sol（Medium）"),
    ("gpt-6.2-astra:high", "GPT-6.2-Astra（High）"),
)
CODEX_MODEL_IDS = tuple(model_id for model_id, _label in CODEX_MODELS)

DEFAULTS = {
    "engine": "antigravity",
    "model": "gemini-4-hydrogen-medium",
    "codex_model": "gpt-6.2-sol:medium",
    "timeout_s": 180,
    "archive": True,
    "output_dir": "",
    "auto_capture_render": True,
    "attach_references": True,
    "lock_composition": True,
    "aspect": "auto",
    "template": 0,
    "chat_engine": "antigravity",
    "chat_model": "gemini-4-neon-high",
    "codex_chat_model": "gpt-6.2-sol:medium",
    "chat_timeout_s": 600,
    "chat_backup": True,
    "chat_archive_on_new": True,
    "backup_keep": 20,
}
CHOICES = {"model": MODEL_IDS, "chat_model": MODEL_IDS, "engine": ENGINES, "chat_engine": ENGINES,
           "codex_model": CODEX_MODEL_IDS, "codex_chat_model": CODEX_MODEL_IDS}
# What the settings tab allows for each number, as (lowest, highest, step); loading brings stored numbers into it.
RANGES = {"timeout_s": (30, 900, 10), "chat_timeout_s": (60, 3600, 30), "backup_keep": (1, 200, 1)}


def model_label(model_id):
    return dict(MODELS + CODEX_MODELS).get(model_id, model_id)


def engine_label(model_id):
    return "Codex" if model_id in CODEX_MODEL_IDS else "Antigravity"


def model_mismatch(requested, actual):
    """A warning when the engine ran another model than the chosen one; "" when it matches or is unknown."""
    if not actual or actual == requested:
        return ""
    return "%s 实际用的是 %s，不是所选的 %s。这个模型可能已下线或改名，请在设置页换一个" % (
        engine_label(requested), model_label(actual), model_label(requested))


def _compatible(default, value):
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, (int, float)):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, type(default))


def load(path):
    data = dict(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as f:
            stored = json.load(f)
    except (OSError, ValueError):
        return data
    if isinstance(stored, dict):
        for key, default in DEFAULTS.items():
            if key in stored and _compatible(default, stored[key]) and stored[key] in CHOICES.get(key, (stored[key],)):
                data[key] = stored[key]
    for key, (lowest, highest, _step) in RANGES.items():
        data[key] = min(highest, max(lowest, data[key]))
    return data


def save(path, data):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    clean = {key: data.get(key, default) for key, default in DEFAULTS.items()}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(clean, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _documents_dir():
    try:
        buf = ctypes.create_unicode_buffer(260)
        # CSIDL_PERSONAL = 5: the user's Documents folder, even when it has been moved.
        if ctypes.WinDLL("shell32").SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
            return buf.value
    except (AttributeError, OSError):
        pass
    return os.path.join(os.path.expanduser("~"), "Documents")


def default_output_dir():
    return os.path.join(_documents_dir(), "AIImageStudio")
