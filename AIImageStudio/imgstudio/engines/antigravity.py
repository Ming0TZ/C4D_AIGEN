"""Antigravity engine: asks the locally running Antigravity agent to generate one image in the background.

The ConversationService calls are documented by Antigravity. The daemon and brain folder layouts used to find the
service and the generated file are not documented and may change between Antigravity versions; they live only here.
"""
import ctypes
import glob
import json
import os
import shutil
import time
import urllib.error
import urllib.request
from ctypes import wintypes
from dataclasses import dataclass

from .. import imaging, prompts, store
from .base import Capabilities, Engine, EngineStatus, GenerateResult

SERVICE_PATH = "/product.v1.ConversationService/"
# Antigravity's internal service behind its own stop button; not part of the documented ConversationService.
LS_SERVICE_PATH = "/exa.language_server_pb.LanguageServerService/"
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")
# The ratios Antigravity's generate_image tool takes (read from its tool description). Any other ratio is made as
# the nearest of these and cut to shape afterwards.
NATIVE_RATIOS = ("1:1", "2:3", "3:2", "3:4", "4:3", "9:16", "16:9")
BUSY_STATES = ("RUN_STATE_RUNNING", "RUN_STATE_CANCELLING")
TAG = "c4d-imagegen"
MAX_STATUS_ERRORS = 8
# Status queries that fail in a row before the log mentions it: right after it was given a task Antigravity can take
# longer than a query waits, which is no cause for alarm.
WARN_STATUS_ERRORS = 3
# A status query is small: one that takes longer means Antigravity is not answering, and waiting on it would hold up
# a stop.
POLL_TIMEOUT_S = 5.0
NOT_RUNNING = "找不到 Antigravity，请先启动 Antigravity"

# Never route localhost calls through a system proxy.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
_kernel32.GetExitCodeProcess.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
_kernel32.CloseHandle.restype = wintypes.BOOL
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259


class AntigravityError(Exception):
    def __init__(self, message, status=None, refused=False):
        super().__init__(message)
        self.status = status
        self.refused = refused

    @property
    def stale_service(self):
        """The cached service is gone or has a new token, so looking it up again may help."""
        return self.refused or self.status in (401, 403)


@dataclass
class Hub:
    pid: int
    http_port: int
    csrf_token: str
    version: str


def pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        if not _kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == _STILL_ACTIVE
    finally:
        _kernel32.CloseHandle(handle)


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def read_hub(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return Hub(int(data["pid"]), int(data["httpPort"]), str(data["csrfToken"]), str(data.get("lsVersion", "")))


def find_hub(daemon_dir, timeout=3.0):
    """Newest hub file whose process is alive and whose service answers. Most hub files are left over from old runs."""
    paths = sorted(glob.glob(os.path.join(daemon_dir, "hub_*.json")), key=_mtime, reverse=True)
    for path in paths:
        try:
            hub = read_hub(path)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if not pid_alive(hub.pid):
            continue
        try:
            ConversationClient(hub, timeout=timeout).ping()
        except AntigravityError:
            continue
        return hub
    return None


class ConversationClient:
    def __init__(self, hub, timeout=30.0):
        self.hub = hub
        self.timeout = timeout

    def call(self, method, body, service=SERVICE_PATH, timeout=None):
        """`timeout`: seconds to wait for the answer, this client's default when None."""
        request = urllib.request.Request(
            "http://127.0.0.1:%d%s%s" % (self.hub.http_port, service, method),
            data=json.dumps(body).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": self.hub.csrf_token,
            },
        )
        try:
            with _OPENER.open(request, timeout=self.timeout if timeout is None else timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode("utf-8", "replace")
            raise AntigravityError("%s 失败（HTTP %d）%s" % (method, exc.code, detail), status=exc.code) from None
        except urllib.error.URLError as exc:
            refused = isinstance(exc.reason, ConnectionRefusedError)
            raise AntigravityError("无法连接 Antigravity：%s" % exc.reason, refused=refused) from None
        except OSError as exc:
            raise AntigravityError("与 Antigravity 通信出错：%s" % exc,
                                   refused=isinstance(exc, ConnectionRefusedError)) from None
        try:
            return json.loads(raw.decode("utf-8")) if raw.strip() else {}
        except ValueError:
            raise AntigravityError("%s 返回的内容无法解析" % method) from None

    def ping(self):
        self.call("ListConversations", {"pageSize": 1})

    def create(self, title, model, tags, prompt_text):
        reply = self.call("CreateConversation", {"title": title, "model": model, "tags": list(tags),
                                                 "prompt": [{"text": prompt_text}]})
        conversation = reply.get("conversation", reply)
        if not conversation.get("id"):
            raise AntigravityError("Antigravity 没有返回对话 ID")
        return conversation

    def get(self, conversation_id, timeout=None):
        reply = self.call("GetConversation", {"conversationId": conversation_id}, timeout=timeout)
        return reply.get("conversation", reply)

    def list_children(self, conversation_id, timeout=None):
        reply = self.call("ListConversations", {"parentConversationId": conversation_id, "pageSize": 20,
                                                "includeArchived": True}, timeout=timeout)
        return reply.get("conversations", [])

    def archive(self, conversation_id):
        self.call("UpdateConversation", {"conversationId": conversation_id, "annotations": {"archived": True}})

    def force_stop(self, conversation_id):
        """Stops the conversation and the sub-agents it started, like Antigravity's own stop button."""
        reply = self.call("ForceStopCascadeTree", {"conversationId": conversation_id}, service=LS_SERVICE_PATH)
        return reply.get("stoppedConversationIds", [])


def run_state(conversation):
    return (conversation.get("state") or {}).get("runState", "")


def _find_image(folder, prefix):
    """Oldest top-level image whose name starts with `prefix`; sub-folders hold logs, not results."""
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    hits = [n for n in names if n.lower().startswith(prefix) and n.lower().endswith(IMAGE_EXTS)
            and os.path.isfile(os.path.join(folder, n))]
    if not hits:
        return None
    hits.sort(key=lambda n: (_mtime(os.path.join(folder, n)), n))
    return os.path.join(folder, hits[0])


def _file_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return -1


def _planner_records(folder):
    path = os.path.join(folder, ".system_generated", "logs", "transcript.jsonl")
    records = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict) and record.get("type") == "PLANNER_RESPONSE":
                    records.append(record)
    except OSError:
        pass
    return records


def _last_words(folder, limit=300):
    """The agent's last reply, which usually explains why no image was made (for example a quota error)."""
    replies = [str(r["content"]) for r in _planner_records(folder) if r.get("content")]
    return " ".join(replies[-1].split())[:limit] if replies else ""


def _planner_model(folder):
    """The model the agent ran on; Antigravity silently falls back to its default for a model it does not offer."""
    models = [str(r["model"]) for r in _planner_records(folder) if r.get("model")]
    return models[-1] if models else ""


class AntigravityEngine(Engine):
    def __init__(self, home=None, clock=time.monotonic, sleep=None, poll_interval=1.5, idle_grace=15.0,
                 poll_timeout=POLL_TIMEOUT_S):
        root = os.path.join(home or os.path.expanduser("~"), ".gemini", "antigravity")
        self.daemon_dir = os.path.join(root, "daemon")
        self.brain_dir = os.path.join(root, "brain")
        self.poll_interval = poll_interval
        self.poll_timeout = poll_timeout
        self.idle_grace = idle_grace
        self._clock = clock
        self._sleep = sleep
        self._hub = None

    def capabilities(self):
        return Capabilities("Antigravity", prompts.SUPPORTED_RATIOS, 3, ("1K",))

    def _connect(self, refresh=False):
        if refresh or self._hub is None:
            self._hub = find_hub(self.daemon_dir)
        return ConversationClient(self._hub) if self._hub else None

    def check(self):
        if self._connect(refresh=True) is None:
            return EngineStatus(False, "未连接，请先启动 Antigravity")
        return EngineStatus(True, "已连接 · Antigravity %s" % self._hub.version)

    def generate(self, request, log, cancel):
        started = self._clock()

        def finish(ok, **fields):
            return GenerateResult(ok, elapsed_s=self._clock() - started, **fields)

        client = self._connect()
        if client is None:
            return finish(False, error=NOT_RUNNING)
        title = "C4D 生图 · " + time.strftime("%H:%M:%S")
        wanted, image_prompt = request.aspect_ratio, request.image_prompt
        made = wanted if wanted in NATIVE_RATIOS else prompts.closest_ratio(prompts.ratio_value(wanted), 1.0,
                                                                         NATIVE_RATIOS)
        if made != wanted:
            image_prompt += " " + prompts.crop_hint(made, wanted)
            log("Antigravity 的生图工具没有 %s，先出 %s 再裁掉%s" % (
                wanted, made, "上下" if prompts.ratio_value(wanted) > prompts.ratio_value(made) else "左右"))
        text = prompts.build_agent_prompt(image_prompt, request.image_name, made, request.reference_paths)
        try:
            conversation = client.create(title, request.model, [TAG], text)
        except AntigravityError as exc:
            if not exc.stale_service:
                return finish(False, error=str(exc))
            log("Antigravity 连接已失效，重新查找服务")
            client = self._connect(refresh=True)
            if client is None:
                return finish(False, error=NOT_RUNNING)
            try:
                conversation = client.create(title, request.model, [TAG], text)
            except AntigravityError as retry_exc:
                return finish(False, error=str(retry_exc))

        cid = conversation["id"]
        log("已提交给 Antigravity（对话 %s），等待出图" % cid[:8])
        stopped = False
        try:
            outcome, detail = self._wait(client, cid, request, log, cancel, started)
            ok = outcome == "done"
            if ok:
                try:
                    detail = self._deliver(detail, request.output_dir)
                except OSError as exc:
                    ok, detail = False, "图片已生成，但复制到输出目录失败：%s" % exc
                else:
                    if made != wanted:
                        self._cut(detail, made, wanted, log)
            elif outcome == "timeout" or cancel.is_set():
                # Nobody waits for the image any more; left alone, the task would still finish and spend the quota.
                stopped = cancel.is_set()
                self._stop_task(client, cid, log)
        finally:
            if request.archive:
                try:
                    client.archive(cid)
                except AntigravityError as exc:
                    log("归档 Antigravity 对话失败：%s" % exc)
        model = _planner_model(os.path.join(self.brain_dir, cid))
        if ok:
            return finish(True, image_path=detail, conversation_id=cid, model=model)
        return finish(False, error=detail, conversation_id=cid, model=model, stopped=stopped)

    @staticmethod
    def _cut(path, made, wanted, log):
        """Cuts the delivered image to the ratio the user chose; an image that cannot be cut stays as it was made."""
        try:
            width, height = imaging.crop_to_ratio(path, wanted)
        except OSError as exc:
            log("没能裁成 %s（%s），这张图保持 %s" % (wanted, exc, made))
        else:
            log("已裁成 %s（%d×%d）" % (wanted, width, height))

    @staticmethod
    def _stop_task(client, cid, log):
        try:
            client.force_stop(cid)
        except AntigravityError as exc:
            log("没能停止 Antigravity 里的生图任务（%s）。它可能仍会把这张图生成完，但插件不会再取回" % exc)
        else:
            log("已在 Antigravity 里停止这次生图")

    def _status(self, client, cid):
        children = client.list_children(cid, timeout=self.poll_timeout)
        states = [run_state(client.get(cid, timeout=self.poll_timeout))] + [run_state(c) for c in children]
        return any(state in BUSY_STATES for state in states), len(children)

    def _pause(self, cancel):
        if self._sleep is not None:
            self._sleep(self.poll_interval)
        else:
            cancel.wait(self.poll_interval)

    def _wait(self, client, cid, request, log, cancel, started):
        """("done", image path), or ("stopped" | "timeout" | "failed", what to tell the user)."""
        folder = os.path.join(self.brain_dir, cid)
        prefix = request.image_name.lower() + "_"
        seen = None
        idle_since = None
        errors = 0
        subagent_reported = False
        while True:
            if cancel.is_set():
                return "stopped", "已停止"
            image = _find_image(folder, prefix)
            if image:
                size = _file_size(image)
                if seen == (image, size) and size > 0:
                    return "done", image
                if seen is None:
                    log("检测到图片，等待写入完成")
                seen = (image, size)
            try:
                busy, child_count = self._status(client, cid)
            except AntigravityError as exc:
                errors += 1
                if errors == WARN_STATUS_ERRORS:
                    log("查询 Antigravity 状态失败，继续重试：%s" % exc)
                if errors >= MAX_STATUS_ERRORS:
                    return "failed", "与 Antigravity 的连接中断：%s" % exc
            else:
                errors = 0
                if child_count and not subagent_reported:
                    subagent_reported = True
                    log("Antigravity 已开始生成图片")
                now = self._clock()
                if busy:
                    idle_since = None
                elif idle_since is None:
                    idle_since = now
                elif now - idle_since >= self.idle_grace and seen is None:
                    other = _find_image(folder, "")
                    if other:
                        log("图片文件名与预期不同，仍然取回：%s" % os.path.basename(other))
                        return "done", other
                    words = _last_words(folder)
                    return "failed", "Antigravity 没有生成图片" + ("：" + words if words else "")
            if self._clock() - started >= request.timeout_s:
                return "timeout", "等待超时（%d 秒）" % request.timeout_s
            self._pause(cancel)

    @staticmethod
    def _deliver(source, output_dir):
        os.makedirs(output_dir, exist_ok=True)
        ext = os.path.splitext(source)[1].lower() or ".png"
        target = store.unique_path(output_dir, time.strftime("ag_%Y%m%d_%H%M%S"), ext)
        shutil.copyfile(source, target)
        return target
