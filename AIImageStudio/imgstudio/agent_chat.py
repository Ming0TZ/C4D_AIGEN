"""Multi-turn modeling chat: the local Antigravity agent drives Cinema 4D through its cinema4d MCP server.

Follow-up messages go through Antigravity's `agentapi send-message` command, and progress is read from the
conversation's transcript file. Neither is documented by Antigravity, so both are kept in this file only.
"""
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass

from . import modeling, proc, settings
from .engines.antigravity import (BUSY_STATES, MAX_STATUS_ERRORS, NOT_RUNNING, POLL_TIMEOUT_S, WARN_STATUS_ERRORS,
                                  AntigravityError, ConversationClient, find_hub, run_state)
from .engines.base import EngineStatus
from .modeling import MCP_SERVER, TurnResult, plain_text, summary

TAG = "c4d-modeling"
AGENTAPI_TIMEOUT_S = 30
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff")
WRITE_TOOLS = {"run_command", "send_command_input", "write_to_file", "replace_file_content",
               "multi_replace_file_content", "edit_file", "write_file", "create_file", "delete_file"}

RULES = modeling.rules(
    tools="Use only the cinema4d MCP tools. Do not run terminal commands, do not create or edit files, and do not use "
          "other MCP servers (for example blender).",
    references="Reference images are listed as 图1, 图2, … – the names the user uses for them. Look at each one that is "
               "not marked as already shown with read_file before you start, and match their proportions and layout.")

STOP_TEXT = "[来自用户，经 C4D 插件转发] 请立即停止：不要再调用任何工具，直接用一句中文回复“已停止”，并说明停在了哪一步。"


@dataclass
class ChatEvent:
    kind: str  # tool, say, reply, warn, error
    text: str


@dataclass
class _Sent:
    ok: bool
    error: str = ""


# ---------------------------------------------------------------------------------------------- transcript


class TranscriptReader:
    """Yields transcript steps that were appended since the previous call, each step at most once."""

    def __init__(self, path):
        self.path = path
        self.last_index = -1
        self._offset = 0
        self._partial = b""

    def read_new(self):
        try:
            size = os.path.getsize(self.path)
            if size < self._offset:
                self._offset, self._partial = 0, b""
            with open(self.path, "rb") as f:
                f.seek(self._offset)
                data = f.read()
        except OSError:
            return []
        self._offset += len(data)
        lines = (self._partial + data).split(b"\n")
        self._partial = lines.pop()
        steps = []
        for raw in lines:
            try:
                record = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            if not isinstance(record, dict):
                continue
            index = record.get("step_index")
            if isinstance(index, int):
                if index <= self.last_index:
                    continue
                self.last_index = index
            steps.append(record)
        return steps


def _decode(value):
    """Tool arguments in the transcript are JSON text, sometimes nested once more."""
    for _attempt in range(2):
        if not isinstance(value, str) or value[:1] not in ('"', "{", "["):
            break
        try:
            value = json.loads(value)
        except ValueError:
            break
    return value


def _describe_call(call):
    name = call.get("name") or "?"
    args = {key: _decode(value) for key, value in (call.get("args") or {}).items()}
    if name == "call_mcp_tool":
        server, tool = args.get("ServerName"), args.get("ToolName")
        if server != MCP_SERVER:
            return ChatEvent("warn", "代理调用了 %s 服务的 %s（不在允许范围内）" % (server, tool))
        summary_text = summary(args.get("Arguments"))
        return ChatEvent("tool", tool + ("  " + summary_text if summary_text else ""))
    if name == "read_file":
        path = str(args.get("Path") or "")
        normalized = path.replace("/", "\\").lower()
        if "\\.gemini\\antigravity\\mcp\\" in normalized:
            return None
        if normalized.endswith(IMAGE_EXTS):
            return ChatEvent("tool", "查看参考图 " + os.path.basename(path))
        return ChatEvent("tool", "读取文件 " + os.path.basename(path))
    if name in WRITE_TOOLS:
        return ChatEvent("warn", "代理使用了 %s（不在允许范围内）" % name)
    if name == "invoke_subagent":
        kind = args.get("TypeName")
        return ChatEvent("tool", "启动子代理" + (" " + kind if kind else ""))
    return ChatEvent("tool", name)


def _result_error(content):
    body = "\n".join(line for line in content.splitlines()
                     if not line.startswith(("Created At:", "Completed At:"))).strip()
    if "Traceback (most recent call last)" in body:
        lines = [line.strip() for line in body.splitlines() if line.strip()]
        return lines[-1][:120]
    if re.search(r'^\s*(error|Error|ERROR)\b|"(error|isError)"\s*:\s*(true|")', body):
        return " ".join(body.split())[:120]
    return None


def describe_step(step):
    kind = step.get("type")
    content = (step.get("content") or "").strip() if isinstance(step.get("content"), str) else ""
    if kind == "PLANNER_RESPONSE":
        calls = step.get("tool_calls") or []
        events = []
        if content:
            events.append(ChatEvent("say" if calls else "reply", plain_text(content)))
        for call in calls:
            event = _describe_call(call)
            if event is not None:
                events.append(event)
        return events
    if kind == "GENERIC" and content:
        error = _result_error(content)
        return [ChatEvent("error", error)] if error else []
    return []


# ---------------------------------------------------------------------------------------------- messages


def build_first_message(instruction, references):
    return modeling.opening_message(RULES, instruction, modeling.references_block(references))


def build_follow_up(instruction, references, seen=()):
    return modeling.follow_up_message(instruction, modeling.references_block(references, seen))


def build_recovery_message(instruction, references, history):
    """A new conversation that continues where a lost one stopped; the scene itself still holds the work."""
    return modeling.opening_message(RULES, instruction, modeling.references_block(references), history)


def find_agentapi(bin_dir):
    try:
        with open(os.path.join(bin_dir, "agentapi.bat"), encoding="utf-8", errors="replace") as f:
            match = re.search(r'"([^"]+\.exe)"\s+agentapi', f.read())
        if match and os.path.isfile(match.group(1)):
            return match.group(1)
    except OSError:
        pass
    fallback = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "antigravity", "resources", "bin",
                            "language_server.exe")
    return fallback if os.path.isfile(fallback) else None


def _run(args, env):
    """`args` run to their end as a CompletedProcess with text output; whatever they leave running ends with them."""
    try:
        code, stdout, stderr = proc.run(args, AGENTAPI_TIMEOUT_S, env=env)
    except subprocess.TimeoutExpired:
        raise subprocess.SubprocessError("agentapi 超过 %d 秒没有结束，已结束它" % AGENTAPI_TIMEOUT_S) from None
    return subprocess.CompletedProcess(args, code, stdout.decode("utf-8", "replace"), stderr.decode("utf-8", "replace"))


# ---------------------------------------------------------------------------------------------- chat


class ModelingChat:
    def __init__(self, home=None, runner=None, clock=time.monotonic, sleep=None, poll_interval=1.5, idle_grace=20.0,
                 no_response_s=60.0, stop_wait_s=60.0, agentapi=None, poll_timeout=POLL_TIMEOUT_S):
        root = os.path.join(home or os.path.expanduser("~"), ".gemini", "antigravity")
        self.daemon_dir = os.path.join(root, "daemon")
        self.brain_dir = os.path.join(root, "brain")
        self.bin_dir = os.path.join(root, "bin")
        self.poll_interval = poll_interval
        self.poll_timeout = poll_timeout
        self.idle_grace = idle_grace
        self.no_response_s = no_response_s
        self.stop_wait_s = stop_wait_s
        self._runner = runner or _run
        self._agentapi = agentapi
        self._clock = clock
        self._sleep = sleep
        self._hub = None
        self._reader = None
        self._sent_references = set()
        self.conversation_id = None
        self.model = None
        self.history = []

    def unsent(self, references):
        """The references this conversation has not been given yet, in order."""
        return [path for path in references if os.path.abspath(path) not in self._sent_references]

    def _remember(self, references):
        self._sent_references.update(os.path.abspath(path) for path in references)

    def _client(self, refresh=False):
        if refresh or self._hub is None:
            self._hub = find_hub(self.daemon_dir)
        return ConversationClient(self._hub) if self._hub else None

    def check(self):
        """Whether Antigravity is there to model now. It asks Antigravity's service, so call it from a worker thread."""
        if self._client(refresh=True) is None:
            return EngineStatus(False, NOT_RUNNING)
        return EngineStatus(True, "已连接 · Antigravity %s" % self._hub.version)

    def _open(self, cid):
        self.conversation_id = cid
        self._sent_references = set()
        self._reader = TranscriptReader(os.path.join(self.brain_dir, cid, ".system_generated", "logs",
                                                     "transcript.jsonl"))

    def _create(self, client, text, model):
        title = "C4D 建模 · " + time.strftime("%m-%d %H:%M")
        try:
            conversation = client.create(title, model, [TAG], text)
        except AntigravityError as exc:
            if not exc.stale_service:
                raise
            client = self._client(refresh=True)
            if client is None:
                raise AntigravityError(NOT_RUNNING) from None
            conversation = client.create(title, model, [TAG], text)
        self._open(conversation["id"])
        self.model = model
        return client

    def _send(self, cid, text):
        exe = self._agentapi or find_agentapi(self.bin_dir)
        if not exe:
            return _Sent(False, "找不到 Antigravity 的 agentapi")
        env = dict(os.environ, ANTIGRAVITY_LS_ADDRESS="127.0.0.1:%d" % self._hub.http_port,
                   ANTIGRAVITY_CSRF_TOKEN=self._hub.csrf_token)
        try:
            proc = self._runner([exe, "agentapi", "send-message", cid, text], env)
        except (OSError, subprocess.SubprocessError) as exc:
            return _Sent(False, str(exc))
        if proc.returncode != 0:
            detail = " ".join(((proc.stderr or "") + " " + (proc.stdout or "")).split())[:200]
            return _Sent(False, detail or "退出码 %d" % proc.returncode)
        return _Sent(True)

    def _busy(self, client, cid):
        states = ([run_state(client.get(cid, timeout=self.poll_timeout))]
                  + [run_state(c) for c in client.list_children(cid, timeout=self.poll_timeout)])
        return any(state in BUSY_STATES for state in states)

    def _pause(self, cancel):
        if self._sleep is not None:
            self._sleep(self.poll_interval)
        elif cancel.is_set():
            time.sleep(self.poll_interval)
        else:
            cancel.wait(self.poll_interval)

    def close(self, archive):
        cid, self.conversation_id, self._reader, self.history = self.conversation_id, None, None, []
        self.model = None
        self._sent_references = set()
        if cid and archive:
            client = self._client()
            if client is not None:
                client.archive(cid)

    def run_turn(self, instruction, references, model, timeout_s, emit, cancel):
        """Blocking; runs on a worker thread. `emit(kind, text)` receives progress, `cancel` requests a stop.

        `references` are numbered 图1, 图2, … in this order; follow-ups mark the ones the agent has already seen.
        """
        started = self._clock()

        def finish(ok, **fields):
            fields.setdefault("stopped", cancel.is_set())
            return TurnResult(ok, elapsed_s=self._clock() - started, conversation_id=self.conversation_id or "",
                              **fields)

        try:
            client = self._client()
            if client is None:
                return finish(False, error=NOT_RUNNING)
            if self.conversation_id is None:
                first = (build_recovery_message(instruction, references, self.history) if self.history
                         else build_first_message(instruction, references))
                client = self._create(client, first, model)
                self._remember(references)
            elif model != self.model:
                # A conversation keeps the model it was created with, so a new model needs a new conversation.
                emit("info", "模型已换成 %s，开一条新对话接着做（已经建好的内容都在场景里）" % settings.model_label(model))
                client = self._create(client, build_recovery_message(instruction, references, self.history), model)
                self._remember(references)
            else:
                self._reader.read_new()
                message = build_follow_up(instruction, references, self._sent_references)
                sent = self._send(self.conversation_id, message)
                if sent.ok:
                    self._remember(references)
                else:
                    emit("warn", "追加消息失败（%s），改为新建对话继续" % sent.error)
                    client = self._create(client, build_recovery_message(instruction, references, self.history),
                                          model)
                    self._remember(references)
        except AntigravityError as exc:
            return finish(False, error=str(exc))
        result = self._wait(client, instruction, timeout_s, emit, cancel, started, finish)
        if result.ok:
            self.history.append((instruction, result.reply))
        return result

    def _wait(self, client, instruction, timeout_s, emit, cancel, started, finish):
        """Follows the turn until the agent is done. A stop request, or the timeout, stops the agent first: through
        Antigravity's own stop when it is available, otherwise by asking the agent in a message."""
        cid = self.conversation_id
        marker = self._reader.last_index
        final_reply = None
        saw_activity = False
        idle_since = None
        errors = 0
        tool_calls = 0
        stop_sent_at = None
        force_stopped = False
        timed_out = False
        model = ""

        def done(ok, **fields):
            return finish(ok, tool_calls=tool_calls, stopped=stop_sent_at is not None or cancel.is_set(),
                          timed_out=timed_out, model=model, **fields)

        while True:
            for step in self._reader.read_new():
                index = step.get("step_index")
                if isinstance(index, int) and index > marker:
                    saw_activity = True
                if step.get("type") == "PLANNER_RESPONSE" and step.get("model"):
                    model = str(step["model"])
                for event in describe_step(step):
                    if event.kind == "tool":
                        tool_calls += 1
                        final_reply = None
                    elif event.kind == "reply":
                        final_reply = event.text
                    emit(event.kind, event.text)
            try:
                busy = self._busy(client, cid)
            except AntigravityError as exc:
                errors += 1
                if errors == WARN_STATUS_ERRORS:
                    emit("warn", "查询 Antigravity 状态失败，继续重试：%s" % exc)
                if errors >= MAX_STATUS_ERRORS:
                    return done(False, error="与 Antigravity 的连接中断：%s" % exc)
                busy = None
            else:
                errors = 0
            now = self._clock()
            if busy:
                saw_activity = True
                idle_since = None
            elif busy is False:
                if idle_since is None:
                    idle_since = now
                idle_for = now - idle_since
                if force_stopped:
                    return done(True, reply=final_reply or "")
                if final_reply is not None and idle_for >= self.poll_interval:
                    return done(True, reply=final_reply)
                if saw_activity and idle_for >= self.idle_grace:
                    return done(True, reply=final_reply or "")
                if not saw_activity and now - started >= self.no_response_s:
                    return done(False, error="Antigravity 没有响应这条指令")
            if stop_sent_at is None and (cancel.is_set() or now - started >= timeout_s):
                timed_out = not cancel.is_set()
                stop_sent_at = now
                force_stopped = self._force_stop(client, cid, emit, timeout_s if timed_out else None)
                if not force_stopped:
                    sent = self._send(cid, STOP_TEXT)
                    if timed_out and not sent.ok:
                        return done(False, error="本轮超过 %d 秒仍未完成，停止请求也没有发出去（%s）。代理可能还在操作，"
                                    "请在 Antigravity 里查看这条对话" % (timeout_s, sent.error))
                    if timed_out:
                        emit("warn", "本轮超过 %d 秒，已请代理停下" % timeout_s)
                    else:
                        emit("warn", "已请求停止，等待代理停下" if sent.ok else "发送停止请求失败：%s" % sent.error)
            if stop_sent_at is not None and now - stop_sent_at >= self.stop_wait_s:
                return done(False, error="已请求停止，但代理在 %d 秒内没有停下，请在 Antigravity 里查看这条对话"
                            % self.stop_wait_s)
            self._pause(cancel)

    @staticmethod
    def _force_stop(client, cid, emit, timeout_s):
        """Antigravity's own stop; False when it is not available, so the caller can ask the agent instead."""
        try:
            client.force_stop(cid)
        except AntigravityError as exc:
            emit("warn", "没能直接停止 Antigravity 里的任务（%s），改为发消息请代理停下" % exc)
            return False
        if timeout_s is None:
            emit("info", "已在 Antigravity 里停止")
        else:
            emit("warn", "本轮超过 %d 秒，已在 Antigravity 里停止" % timeout_s)
        return True
