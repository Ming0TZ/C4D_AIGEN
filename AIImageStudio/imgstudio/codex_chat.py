"""Modeling with Codex: used like agent_chat.ModelingChat, but the agent is the command-line Codex.

The first turn starts a Codex session with `codex exec`, later turns continue it with `codex exec resume <id>`.
"""
import os
import time

from . import codex_cli, modeling, settings
from .engines.base import EngineStatus
from .engines.codex import NOT_INSTALLED, CodexEngine
from .modeling import MCP_SERVER, TurnResult, plain_text, summary

POLL_S = 0.2
NO_MCP = ("Codex 里没有配置 cinema4d 的 MCP，没法操作 C4D。请在 Codex 的设置里添加 MCP 服务器 cinema4d"
          "（和 Antigravity 用的是同一个），再试一次")

RULES = modeling.rules(
    tools="Use only the cinema4d MCP tools. Do not run shell commands and do not create or edit files (the sandbox is "
          "read-only). Work alone; do not start sub-agents.",
    references="Reference images are attached to the message that lists them and named 图1, 图2, … – the names the "
               "user uses for them. Match their proportions and layout.")


def _references(references, attached, seen=()):
    """The numbered references, then which of them are attached to this message."""
    lines = modeling.references_block(references, seen)
    names = ["图%d" % n for n, path in enumerate(references, 1) if path in attached]
    return lines + (["Attached to this message, in this order: " + ", ".join(names)] if names else [])


def build_first_message(instruction, references):
    return modeling.opening_message(RULES, instruction, _references(references, references))


def build_follow_up(instruction, references, attached, seen):
    return modeling.follow_up_message(instruction, _references(references, attached, seen))


def build_recovery_message(instruction, references, history):
    """A new session that continues the work of an earlier one; the scene itself still holds that work."""
    return modeling.opening_message(RULES, instruction, _references(references, references), history)


def _result_text(result):
    """The text an MCP tool sent back, which is where a tool that fails by itself explains why."""
    blocks = (result or {}).get("content") or []
    return " ".join(block.get("text") or "" for block in blocks
                    if isinstance(block, dict) and block.get("type") == "text").strip()


def describe_item(item):
    """The log lines for one finished item of a Codex turn, as (kind, text) pairs."""
    kind = item.get("type")
    if kind == "agent_message":
        text = plain_text((item.get("text") or "").strip())
        return [("say", text)] if text else []
    if kind == "mcp_tool_call":
        server, tool = item.get("server"), item.get("tool") or "?"
        if server != MCP_SERVER:
            return [("warn", "Codex 调用了 %s 服务的 %s（不在允许范围内）" % (server, tool))]
        summary_text = summary(item.get("arguments"))
        events = [("tool", tool + ("  " + summary_text if summary_text else ""))]
        error = (item.get("error") or {}).get("message")
        if error or item.get("status") == "failed":
            error = error or _result_text(item.get("result")) or "没有说明原因"
            events.append(("error", "%s 失败：%s" % (tool, " ".join(error.split())[:200])))
        return events
    if kind == "command_execution":
        command = item.get("command")
        command = " ".join(command) if isinstance(command, list) else str(command or "")
        return [("warn", "Codex 运行了命令（不在允许范围内）：" + " ".join(command.split())[:200])]
    if kind == "file_change":
        paths = [str(change.get("path")) for change in item.get("changes") or [] if isinstance(change, dict)]
        return [("warn", "Codex 试图修改文件（不在允许范围内）：" + "、".join(paths))]
    return []


class CodexModelingChat:
    def __init__(self, command=None, codex_home=None, local_appdata=None, work_dir=None, clock=time.monotonic):
        self._command = list(command) if command else None
        self.codex_home = codex_home or codex_cli.default_home()
        self._local_appdata = local_appdata
        self.work_dir = work_dir or os.path.join(settings.default_output_dir(), "codex_work")
        self._clock = clock
        self._sent = set()
        self.conversation_id = None
        self.model = None
        self.history = []

    def unsent(self, references):
        """The references this conversation has not been given yet, in order."""
        return [path for path in references if os.path.abspath(path) not in self._sent]

    def _codex(self):
        if self._command:
            return self._command
        exe = codex_cli.find_codex(self._local_appdata)
        return [exe] if exe else None

    def close(self, archive):
        cid, self.conversation_id, self.model, self.history, self._sent = self.conversation_id, None, None, [], set()
        command = self._codex() if cid and archive else None
        if command:
            codex_cli.archive(command, self.codex_home, cid)

    def _has_mcp(self):
        return MCP_SERVER in (codex_cli.read_config(self.codex_home).get("mcp_servers") or {})

    def check(self):
        """Whether Codex can model now: installed, logged in and given the cinema4d MCP. It runs Codex, so call it
        from a worker thread."""
        status = CodexEngine(command=self._command, codex_home=self.codex_home,
                             local_appdata=self._local_appdata).check()
        if status.ok and not self._has_mcp():
            return EngineStatus(False, NO_MCP)
        return status

    def _opening(self, instruction, references):
        """The first message of a new session; one that follows earlier work in this chat says what was done."""
        return (build_recovery_message(instruction, references, self.history) if self.history
                else build_first_message(instruction, references))

    def run_turn(self, instruction, references, model, timeout_s, emit, cancel):
        """Blocking; runs on a worker thread. `emit(kind, text)` receives progress, `cancel` requests a stop."""
        started = self._clock()
        tool_calls = 0

        def finish(ok, **fields):
            return TurnResult(ok, elapsed_s=self._clock() - started, tool_calls=tool_calls,
                              conversation_id=self.conversation_id or "", **fields)

        command = self._codex()
        if command is None:
            return finish(False, error=NOT_INSTALLED)
        if not self._has_mcp():
            return finish(False, error=NO_MCP)
        os.makedirs(self.work_dir, exist_ok=True)
        references = [os.path.abspath(path) for path in references]
        if self.conversation_id is not None and model != self.model:
            # A session keeps the model it started with, so a new model needs a new session.
            emit("info", "模型已换成 %s，开一个新的 Codex 会话接着做（已经建好的内容都在场景里）"
                 % settings.model_label(model))
            self.conversation_id, self._sent = None, set()

        def run(start, attached, message):
            return self._run(command, start, attached, message, model, started, timeout_s, emit, cancel)

        if self.conversation_id is None:
            attached = references
            outcome = run(["exec"], attached, self._opening(instruction, references))
        else:
            attached = self.unsent(references)
            outcome = run(["exec", "resume", self.conversation_id], attached,
                          build_follow_up(instruction, references, attached, self._sent))
            if outcome.never_began():
                # Nothing reached the model, so starting over costs nothing extra.
                emit("warn", "接不上之前的 Codex 会话（%s），开一个新会话接着做（已经建好的内容都在场景里）"
                     % (outcome.reason() or "没有说明原因"))
                previous = self.conversation_id, self._sent
                self.conversation_id, self._sent = None, set()
                attached = references
                outcome = run(["exec"], attached, self._opening(instruction, references))
                if outcome.never_began():
                    # Codex does not start at all, so the old session may be fine: the next turn tries it again.
                    self.conversation_id, self._sent = previous
        tool_calls = outcome.tool_calls
        if outcome.failure is not None:
            return finish(False, error="Codex 报错：" + outcome.failure)
        if outcome.never_began():
            return finish(False, error="Codex 没能开始：" + (outcome.reason() or "没有输出"))
        if not (outcome.ended or outcome.stopped or outcome.timed_out):
            return finish(False, error="Codex 中途退出：" + (outcome.reason() or "没有说明原因"))
        if outcome.began:
            # A turn stopped before its session opened gave Codex neither the request nor the images.
            self._sent.update(attached)
            self.history.append((instruction, outcome.reply))
        return finish(True, reply=outcome.reply, stopped=outcome.stopped, timed_out=outcome.timed_out,
                      model=codex_cli.actual_model(self.codex_home, self.conversation_id))

    def _run(self, command, start, attached, message, model, started, timeout_s, emit, cancel):
        """One codex process of the turn that began at `started`: `start` is ["exec"] or ["exec", "resume", <id>]."""
        # Each attached file gets its own -i, and other options follow, so codex never takes the "-" for an image.
        args = (start + [arg for path in attached for arg in ("-i", path)] + ["--json", "--skip-git-repo-check"]
                + (["-C", self.work_dir] if len(start) == 1 else []) + codex_cli.model_args(model)
                + codex_cli.LOCKED_DOWN + codex_cli.only_tools(self.codex_home, keep=(MCP_SERVER,))
                + codex_cli.approve_tools(MCP_SERVER) + ["-"])
        process = codex_cli.CodexRun(command, args, message, self.work_dir, self.codex_home)
        outcome = _Outcome(process)
        try:
            while True:
                if cancel.is_set():
                    process.kill()
                    outcome.stopped = True
                    emit("info", "已停止 Codex")
                    break
                if self._clock() - started >= timeout_s:
                    process.kill()
                    outcome.timed_out = True
                    emit("warn", "本轮超过 %d 秒，已结束 Codex" % timeout_s)
                    break
                event = process.next_event(POLL_S)
                if event is codex_cli.EOF:
                    break
                kind = event.get("type") if event else None
                item = (event or {}).get("item") or {}
                if kind == "thread.started":
                    outcome.began = True
                    self.conversation_id, self.model = event.get("thread_id"), model
                elif kind == "item.completed":
                    for event_kind, text in describe_item(item):
                        if event_kind == "tool":
                            outcome.tool_calls += 1
                        elif event_kind == "say":
                            outcome.reply = text
                        emit(event_kind, text)
                elif kind == "error":
                    # Codex goes on after some errors (it retries a dropped stream), so this alone ends nothing.
                    text = " ".join(str(event.get("message") or "").split())[:300]
                    if text:
                        outcome.last_error = text
                        emit("warn", "Codex：" + text)
                elif kind == "turn.failed":
                    outcome.failure = (event.get("error") or {}).get("message") or "这一轮没有完成"
                    break
                elif kind == "turn.completed":
                    outcome.ended = True
                    break
        finally:
            process.finish()
        return outcome


class _Outcome:
    """What one codex process did during a turn."""

    def __init__(self, process):
        self._process = process
        self.began = self.ended = self.stopped = self.timed_out = False
        self.failure = None
        self.last_error = ""
        self.reply = ""
        self.tool_calls = 0

    def never_began(self):
        """Codex quit before it opened the session, so nothing reached the model."""
        return not (self.began or self.stopped or self.timed_out) and self.failure is None

    def reason(self):
        """Why it went wrong: Codex's last error, else the last lines it wrote to stderr."""
        return self.last_error or self._process.error_output()
