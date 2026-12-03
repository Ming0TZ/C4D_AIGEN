"""Prompt templates and the text sent to the image engine."""
import json
import math
import os
import re
import time

# The ratios the panel offers. An engine whose image tool lacks one of them makes the nearest it has and crops.
SUPPORTED_RATIOS = ("1:1", "2:3", "3:2", "3:4", "4:3", "9:16", "16:9", "21:9")

DEFAULT_TEMPLATES = [
    ["自由描述（不使用模板）", ""],
    ["产品渲染", "超写实产品渲染，摄影棚柔光，干净背景，材质细节清晰，影视级光影"],
    ["汽车", "汽车广告级渲染，真实车漆与内饰材质，电影感布光，高细节"],
    ["室内建筑", "建筑可视化，真实材质与自然光，照片级渲染"],
    ["电商主图", "电商主图风格，纯净背景，主体突出，柔和阴影"],
    ["概念设计", "概念设计图，氛围感强，戏剧性光影"],
]

LOCK_TEXT = (
    "Use the reference image (图1) as the exact 3D layout. Keep the camera angle, perspective and framing, and keep "
    "the position, size and shape of every object exactly as in the reference; do not add, remove or move objects. "
    "Only change materials, lighting and rendering quality."
)
REFERENCE_TEXT = "Use the reference image (图1) as visual reference."
MULTI_REFERENCE_TEXT = (
    "There are %(count)d reference images, numbered in the order they are passed: %(names)s (图1 is the first). "
    "The request below refers to them by these numbers."
)
MULTI_LOCK_TEXT = (
    "Use 图1 as the exact 3D layout: keep its camera angle, perspective and framing, and the position, size and shape "
    "of its objects. Use %(others)s as the request describes, for example for materials, style or objects to add; "
    "where it does not say how, take only their style, materials and lighting."
)
MULTI_FREE_TEXT = (
    "Use the reference images as the request describes; where it does not say how, combine their subjects and style "
    "into one coherent image."
)

AGENT_HEADER = (
    "[Automated, non-interactive request from a Cinema 4D plugin]\n"
    "Generate exactly one image with the built-in image generation capability (the image-generator subagent / "
    "built-in generate_image tool that takes Prompt, ImageName, AspectRatio and ImagePaths). Do NOT use any MCP "
    "server tools (for example blender or cinema4d). Pass the arguments below unchanged. Then reply with only the "
    "absolute path of the saved image. Do not run terminal commands, do not create or edit other files, do not ask "
    "questions, and do not generate more than one image."
)


def _valid_templates(data):
    return isinstance(data, list) and bool(data) and all(
        isinstance(item, list) and len(item) == 2 and all(isinstance(part, str) for part in item) for item in data
    )


def load_templates(path, warn=None):
    """The templates in `path` as [name, text] pairs; a missing file is created with the defaults. A file that cannot
    be used gives the defaults and is left as it is, and `warn` is told what is wrong with it."""
    problem = None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if _valid_templates(data):
            return data
        problem = '内容应是 [["名称", "提示词"], …] 这样的列表'
    except FileNotFoundError:
        try:
            folder = os.path.dirname(path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(DEFAULT_TEMPLATES, f, ensure_ascii=False, indent=2)
        except OSError:
            pass
    except json.JSONDecodeError as exc:
        problem = "第 %d 行第 %d 列附近不是有效的 JSON" % (exc.lineno, exc.colno)
    except UnicodeDecodeError:
        problem = "不是 UTF-8 编码的文本"
    except (OSError, ValueError) as exc:
        problem = "读不了：%s" % exc
    if problem and warn is not None:
        warn("模板文件有误（%s），这次先用默认模板。文件没有改动，改好后重启 C4D 生效：%s" % (problem, path))
    return [list(item) for item in DEFAULT_TEMPLATES]


def ratio_value(ratio):
    """Width divided by height of a ratio such as "21:9"."""
    w, h = ratio.split(":")
    return float(w) / float(h)


def closest_ratio(width, height, supported=SUPPORTED_RATIOS):
    if not width or not height or width <= 0 or height <= 0:
        return "1:1" if "1:1" in supported else supported[0]
    target = math.log(float(width) / float(height))
    return min(supported, key=lambda r: abs(math.log(ratio_value(r)) - target))


CROP_HINT = (
    "The picture will be cut to %(wanted)s afterwards by removing a strip from %(where)s (about %(share)d%% of the "
    "%(side)s each). Compose it for the part that stays: keep the subject and everything that matters inside it, and "
    "let only background run into the strips. If a reference image has the final %(wanted)s shape, fit all of it "
    "into the part that stays and continue its scene into the strips."
)


def crop_hint(made, wanted):
    """What to add to the prompt for an image tool that can only make the shape `made`, when the picture is cut to
    `wanted` afterwards (see imaging.crop_to_ratio)."""
    if ratio_value(wanted) > ratio_value(made):
        where, side, kept = "the top and the bottom", "height", ratio_value(made) / ratio_value(wanted)
    else:
        where, side, kept = "the left and the right", "width", ratio_value(wanted) / ratio_value(made)
    return CROP_HINT % {"wanted": wanted, "where": where, "side": side, "share": round((1 - kept) * 50)}


def _numbers(first, last):
    names = ["图%d" % n for n in range(first, last + 1)]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _one_line(text):
    # The agent reads one argument per line, so the image prompt must not contain line breaks.
    return re.sub(r"\s*[\r\n]+\s*", " ", text or "").strip()


def build_image_prompt(user_text, template_text="", negative="", ref_count=0, lock=False):
    """`ref_count` reference images go along as 图1, 图2, … in the order they are passed."""
    parts = []
    if ref_count == 1:
        parts.append(LOCK_TEXT if lock else REFERENCE_TEXT)
    elif ref_count > 1:
        parts.append(MULTI_REFERENCE_TEXT % {"count": ref_count, "names": _numbers(1, ref_count)})
        parts.append(MULTI_LOCK_TEXT % {"others": _numbers(2, ref_count)} if lock else MULTI_FREE_TEXT)
    for text in (template_text, user_text):
        text = _one_line(text)
        if text:
            parts.append(text)
    negative = _one_line(negative)
    if negative:
        parts.append("Do not include: " + negative)
    return " ".join(parts)


def build_agent_prompt(image_prompt, image_name, aspect_ratio, reference_paths):
    lines = [
        AGENT_HEADER,
        "",
        "Prompt: " + _one_line(image_prompt),
        "ImageName: " + image_name,
        "AspectRatio: " + aspect_ratio,
    ]
    if reference_paths:
        lines.append("ImagePaths: " + json.dumps([os.path.abspath(p) for p in reference_paths], ensure_ascii=False))
    return "\n".join(lines) + "\n"


CODEX_IMAGE_HEADER = (
    "[Automated, non-interactive request from a Cinema 4D plugin]\n"
    "Generate exactly one image: call the built-in image_gen tool exactly once, with the arguments below. The tool "
    "reads the reference images from their paths by itself; if you must have seen them before that call, look at "
    "exactly those files with view_image first. Apart from that do not read or view any other file, do not run "
    "commands, do not use any other tool or MCP server, do not ask questions, and do not copy, move or rename the "
    "image. When it is saved, reply with one short sentence in Chinese."
)


def build_codex_image_prompt(image_prompt, aspect_ratio, reference_paths):
    """The request for Codex. Its image tool has no size argument, so the aspect ratio goes into the prompt itself."""
    prompt = "%s Aspect ratio %s (width:height)." % (_one_line(image_prompt), aspect_ratio)
    lines = [CODEX_IMAGE_HEADER, "", "prompt: " + prompt.strip()]
    if reference_paths:
        paths = json.dumps([os.path.abspath(p) for p in reference_paths], ensure_ascii=False)
        lines.append("referenced_image_paths (exactly these, in this order; the prompt calls them 图1, 图2, …): "
                     + paths)
    lines.append("transparent_background: false")
    return "\n".join(lines) + "\n"


def new_image_name(now=None):
    return time.strftime("c4d_gen_%H%M%S", now or time.localtime())


DEFAULT_MODEL_INSTRUCTION = "照参考图把画面里的主体建出来，比例尽量与图一致。"
DEFAULT_REVISE_INSTRUCTION = "参考新发的图，继续调整场景里已经建好的模型，让它更接近图里的样子。"


def build_model_instruction(text, source_prompt=None, revise=False):
    """The prompt box text as a modeling instruction, with the reference image's own prompt as background.

    Text that only repeats that prompt counts as no instruction; `revise` picks the default for a follow-up turn.
    """
    text = (text or "").strip()
    source = (source_prompt or "").strip()
    if text == source:
        text = ""
    instruction = text or (DEFAULT_REVISE_INSTRUCTION if revise else DEFAULT_MODEL_INSTRUCTION)
    if source:
        instruction += "\n（这张参考图是用以下提示词生成的：%s）" % _one_line(source)
    return instruction
