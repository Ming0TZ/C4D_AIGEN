"""Image engine that runs the Codex desktop app's command-line Codex and its built-in image tool."""
import os
import re
import shutil
import time

from .. import codex_cli, prompts, store
from .base import Capabilities, Engine, EngineStatus, GenerateResult

NOT_INSTALLED = "找不到 Codex，请先安装 Codex 桌面版"
NOT_LOGGED_IN = "Codex 没有登录，请先在 Codex 里登录"
POLL_S = 0.2


class CodexEngine(Engine):
    def __init__(self, command=None, codex_home=None, local_appdata=None, clock=time.monotonic):
        """command: how to start codex, for example [path to codex.exe]; None finds the desktop app's codex.exe."""
        self._command = list(command) if command else None
        self.codex_home = codex_home or codex_cli.default_home()
        self._local_appdata = local_appdata
        self._clock = clock

    def capabilities(self):
        return Capabilities("Codex", prompts.SUPPORTED_RATIOS, 5, ("自动",))

    def _codex(self):
        if self._command:
            return self._command
        exe = codex_cli.find_codex(self._local_appdata)
        return [exe] if exe else None

    def check(self):
        command = self._codex()
        if command is None:
            return EngineStatus(False, NOT_INSTALLED)
        code, version = codex_cli.run_quick(command, ["--version"], self.codex_home)
        if code != 0:
            return EngineStatus(False, "Codex 运行出错：" + (version.strip()[:200] or "退出码 %d" % code))
        code, output = codex_cli.run_quick(command, ["login", "status"], self.codex_home)
        if code != 0:
            if re.search(r"\bnot logged in\b", output, re.IGNORECASE):
                return EngineStatus(False, NOT_LOGGED_IN)
            return EngineStatus(False, "Codex 查不到登录状态：" + (output.strip()[:200] or "退出码 %d" % code))
        match = re.search(r"(\d+\.\d+)", version)
        return EngineStatus(True, "已就绪 · Codex %s" % (match.group(1) if match else "?"))

    def generate(self, request, log, cancel):
        started, since = self._clock(), time.time()

        def finish(ok, **fields):
            return GenerateResult(ok, elapsed_s=self._clock() - started, **fields)

        command = self._codex()
        if command is None:
            return finish(False, error=NOT_INSTALLED)
        work = os.path.join(os.path.dirname(os.path.abspath(request.output_dir)), "codex_work")
        os.makedirs(work, exist_ok=True)
        args = (["exec", "--json", "--skip-git-repo-check", "-C", work] + codex_cli.model_args(request.model)
                + codex_cli.LOCKED_DOWN + codex_cli.only_tools(self.codex_home) + ["-"])
        prompt = prompts.build_codex_image_prompt(request.image_prompt, request.aspect_ratio, request.reference_paths)
        run = codex_cli.CodexRun(command, args, prompt, work, self.codex_home)
        thread_id, failure, last_words, stopped, timed_out = None, "", "", False, False
        try:
            while True:
                if cancel.is_set():
                    run.kill()
                    stopped = True
                    break
                if self._clock() - started >= request.timeout_s:
                    run.kill()
                    timed_out = True
                    break
                event = run.next_event(POLL_S)
                if event is codex_cli.EOF:
                    break
                kind = event.get("type") if event else None
                if kind == "thread.started":
                    thread_id = event.get("thread_id")
                    log("已交给 Codex（会话 %s），等待出图" % (thread_id or "")[:8])
                elif kind == "item.completed" and (event.get("item") or {}).get("type") == "agent_message":
                    last_words = (event["item"].get("text") or "").strip()
                    if last_words:
                        log("Codex：" + last_words)
                elif kind == "turn.failed":
                    failure = (event.get("error") or {}).get("message") or "这一轮没有完成"
                    break
                elif kind == "error":
                    failure = event.get("message") or failure
                elif kind == "turn.completed":
                    break
        finally:
            run.finish()
        # Read before archiving: the archive moves the session's record.
        model = codex_cli.actual_model(self.codex_home, thread_id) if thread_id else ""
        if request.archive and thread_id:
            problem = codex_cli.archive(command, self.codex_home, thread_id)
            if problem:
                log("归档 Codex 会话失败：%s" % problem)
        if stopped:
            return finish(False, error="已停止", stopped=True, conversation_id=thread_id or "")
        image = codex_cli.find_new_image(self.codex_home, thread_id, since)
        if timed_out:
            # Codex was ended, perhaps while it was writing the image, so only a whole file counts.
            if image is None or not store.image_complete(image):
                return finish(False, error="等待超时（%d 秒），已结束 Codex" % request.timeout_s,
                              conversation_id=thread_id or "")
            log("等待超时（%d 秒），已结束 Codex；图片在这之前已经生成，照常取回" % request.timeout_s)
        if image is None:
            if failure:
                detail = "Codex 报错：" + failure
            elif thread_id is None:
                detail = "Codex 没能开始：" + (run.error_output() or "没有输出")
            else:
                detail = "Codex 没有生成图片" + ("：" + last_words if last_words else "")
            return finish(False, error=detail, conversation_id=thread_id or "")
        os.makedirs(request.output_dir, exist_ok=True)
        target = store.unique_path(request.output_dir, time.strftime("cx_%Y%m%d_%H%M%S"),
                                   os.path.splitext(image)[1].lower())
        shutil.copyfile(image, target)
        return finish(True, image_path=target, conversation_id=thread_id, model=model)
