"""What the two modeling agents, Antigravity and Codex, have in common: the turn result, the rules, how references are
numbered for the user, and the messages that start, continue and carry on a modeling conversation."""
import json
import os
import re
from dataclasses import dataclass

MCP_SERVER = "cinema4d"
FOLLOW_HEADER = "[来自用户的新指令，经 C4D 插件转发；之前的规则继续有效]"
SEEN_MARK = " (already shown earlier in this conversation)"

_RULES = """[Cinema 4D plugin "AI 生图工作台" · modeling assistant]
You are operating the user's running Cinema 4D 2026 through the tools of the cinema4d MCP server.
Work directly in the active document; the plugin saved a backup copy before this request.
Rules:
- {tools}
- Prefer the typed tools over exec_python. If you need exec_python, pass undo=true and call add_undo_change before each change so the user can undo with Ctrl+Z.
- Do not save, close, reset or open documents and do not change render settings unless asked.
- Leave objects you did not create in this conversation alone (do not delete, move or edit them) unless the user asks.
- Give new objects clear names and put the parts of one model under a null named after it. Use realistic real-world sizes in the document's unit.
- Keep the renderer the document already uses; create materials with create_entity.
- {references}
- When modeling from a reference image, build its main subject as clean geometry (primitives, generators such as extrude, lathe and sweep, and subdivision where useful), match the proportions and layout you see, and give each part a simple material with a matching base color. Do not try to model the background.
- When the result is not obvious, verify once with list_entities or a small render_preview_image (renderer hardware). Avoid capture_viewport on heavy scenes.
- Reply in Chinese plain text without Markdown, briefly: what you built or changed and what the user should check."""


@dataclass
class TurnResult:
    ok: bool
    reply: str = ""
    error: str = ""
    elapsed_s: float = 0.0
    tool_calls: int = 0
    conversation_id: str = ""
    stopped: bool = False
    timed_out: bool = False
    model: str = ""  # the model the agent actually ran on, as the agent recorded it


def rules(tools, references):
    """The rules a modeling conversation starts with; each agent words the rule on its tools and on references."""
    return _RULES.format(tools=tools, references=references)


def references_block(references, seen=()):
    """The references numbered as the user sees them in the panel, marking the ones the agent has already seen."""
    if not references:
        return []
    lines = ["Reference images (the user calls them 图1, 图2, … in this order):"]
    for number, path in enumerate(references, 1):
        path = os.path.abspath(path)
        lines.append("图%d: %s%s" % (number, path, SEEN_MARK if path in seen else ""))
    return lines


def opening_message(rules_text, instruction, reference_lines, history=None):
    """The first message of a conversation. With `history` it carries on the work of an earlier conversation, which the
    scene itself still holds."""
    lines = [rules_text]
    if history:
        lines.append("Earlier in this session (for context only; the scene already contains that work):")
        for asked, answered in history[-3:]:
            lines.append("- User: " + " ".join(asked.split()))
            lines.append("  You replied: " + " ".join((answered or "(no reply)").split()))
    lines += ["User request:", instruction.strip()] + list(reference_lines)
    return "\n".join(lines)


def follow_up_message(instruction, reference_lines):
    return "\n".join([FOLLOW_HEADER, instruction.strip()] + list(reference_lines))


def summary(arguments, limit=90):
    """Tool arguments on one short line for the log."""
    if isinstance(arguments, dict):
        parts = []
        for key, value in arguments.items():
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            parts.append("%s=%s" % (key, value))
        text = ", ".join(parts)
    else:
        text = "" if arguments in (None, "") else str(arguments)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def plain_text(text):
    """Drops the Markdown emphasis, code marks and heading signs agents like to use; the panel shows plain text."""
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)
    text = text.replace("`", "")
    return re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", text)
