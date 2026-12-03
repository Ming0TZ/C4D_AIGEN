"""Running the command-line Codex that ships with the Codex desktop app: finding it, starting it, reading its events."""
import glob
import json
import os
import queue
import re
import subprocess
import threading
import tomllib

from . import proc

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
CREATE_NO_WINDOW = proc.CREATE_NO_WINDOW
EOF = object()
# Codex has saved the session by the time it reports the end of a turn, yet it took another 5–7 s to exit; past this
# grace the rest of it is ended.
EXIT_GRACE_S = 2.0
# Read-only sandbox and no approval prompts: nobody is there to click "allow", so whatever needs approval fails.
LOCKED_DOWN = ["-c", 'sandbox_mode="read-only"', "-c", 'approval_policy="never"']


def default_home():
    """Where Codex keeps its data: the CODEX_HOME variable when set, as Codex itself does, else ~\\.codex."""
    return os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")


def model_args(model_id):
    """`-m` and `-c` arguments for a "model:effort" choice such as "gpt-6.2-sol:medium"."""
    model, _sep, effort = (model_id or "").partition(":")
    args = ["-m", model] if model else []
    if effort:
        args += ["-c", 'model_reasoning_effort="%s"' % effort]
    return args


def _key(name):
    return name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else '"%s"' % name.replace('"', '\\"')


def read_config(codex_home):
    try:
        with open(os.path.join(codex_home, "config.toml"), "rb") as f:
            return tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def only_tools(codex_home, keep=()):
    """`-c` arguments that switch off, for this run only, every MCP server not in `keep` and every enabled plugin.

    Plugins bring their own MCP servers and tools (browser, computer use, …), which the panel's runs never need.
    """
    config = read_config(codex_home)
    args = []
    for name in sorted(config.get("mcp_servers") or {}):
        if name not in keep:
            args += ["-c", "mcp_servers.%s.enabled=false" % _key(name)]
    for name, plugin in sorted((config.get("plugins") or {}).items()):
        if isinstance(plugin, dict) and plugin.get("enabled", True):
            args += ["-c", 'plugins."%s".enabled=false' % name.replace('"', '\\"')]
    return args


def approve_tools(server):
    """`-c` arguments that let every tool of one MCP server run without approval, for this run only.

    With approval_policy "never", Codex refuses MCP tools that may change things unless their server says so; the
    sandbox stays read-only, so this opens nothing else.
    """
    return ["-c", 'mcp_servers.%s.default_tools_approval_mode="approve"' % _key(server)]


def find_codex(local_appdata=None):
    """The codex.exe the Codex desktop app installed, or None.

    The app keeps it in a folder named after its build, `<LocalAppData>\\OpenAI\\Codex\\bin\\<build>\\codex.exe`, and an
    upgrade adds a new folder, so the newest codex.exe wins. Folders that hold only helper tools do not count.
    """
    root = local_appdata or os.environ.get("LOCALAPPDATA", "")
    candidates = glob.glob(os.path.join(root, "OpenAI", "Codex", "bin", "*", "codex.exe"))
    return max(candidates, key=os.path.getmtime) if candidates else None


class CodexRun:
    """One running `codex` process, fed `prompt` on stdin; its JSON events arrive one line at a time.

    Codex and everything it starts (MCP servers, tools) live in one job object: `kill` ends them all, and so does
    `close` for anything still running, and so does Windows when Cinema 4D exits. Processes Codex starts inherit its
    output pipe, so the end of its output is no sign that it finished; its turn events are.
    """

    def __init__(self, command, args, prompt, cwd, codex_home):
        env = dict(os.environ, CODEX_HOME=codex_home)
        self._proc = subprocess.Popen(list(command) + list(args), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, cwd=cwd, env=env, creationflags=CREATE_NO_WINDOW)
        self._job = proc.job_for(self._proc.pid)
        self._events = queue.Queue()
        self._stderr = []
        self._events_reader = threading.Thread(target=self._read_events, daemon=True)
        self._events_reader.start()
        self._stderr_reader = threading.Thread(target=self._read_stderr, daemon=True)
        self._stderr_reader.start()
        try:
            self._proc.stdin.write(prompt.encode("utf-8"))
            self._proc.stdin.close()
        except OSError:
            pass

    def _read_events(self):
        for raw in self._proc.stdout:
            try:
                event = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            if isinstance(event, dict):
                self._events.put(event)
        self._events.put(EOF)

    def _read_stderr(self):
        for raw in self._proc.stderr:
            self._stderr.append(raw.decode("utf-8", "replace").rstrip())
            del self._stderr[:-20]

    def next_event(self, timeout):
        """The next event, None when none arrived within `timeout` seconds, or EOF once Codex closed its output."""
        try:
            return self._events.get(timeout=timeout)
        except queue.Empty:
            return None

    def finish(self, grace_s=EXIT_GRACE_S):
        """Lets Codex exit on its own for up to `grace_s` seconds, then ends whatever is left of it."""
        try:
            self._proc.wait(grace_s)
        except subprocess.TimeoutExpired:
            pass
        self.close()

    def kill(self):
        if self._job:
            proc.end_job(self._job)
        else:
            # Without a job, end the process tree by its id.
            subprocess.run(["taskkill", "/PID", str(self._proc.pid), "/T", "/F"], capture_output=True,
                           creationflags=CREATE_NO_WINDOW)
        try:
            self._proc.wait(5)
        except subprocess.TimeoutExpired:
            pass
        self.close()

    def close(self):
        """Ends anything Codex left running (closing the job object does that), then lets go of its pipes."""
        if self._job:
            proc.close_job(self._job)
            self._job = None
        elif self._proc.poll() is None:
            self._proc.kill()
        try:
            self._proc.wait(5)
        except subprocess.TimeoutExpired:
            pass
        for pipe, reader in ((self._proc.stdin, None), (self._proc.stdout, self._events_reader),
                             (self._proc.stderr, self._stderr_reader)):
            if reader is not None:
                reader.join(1.0)
                if reader.is_alive():
                    # A process outside the job still holds the pipe; closing it under the reader could block.
                    continue
            try:
                pipe.close()
            except OSError:
                pass

    def error_output(self):
        """The last lines Codex wrote to stderr, on one line; call it after the run finished."""
        self._stderr_reader.join(1.0)
        return " ".join(" ".join(self._stderr).split())[-300:]


def find_new_image(codex_home, thread_id, since):
    """The newest image Codex saved for this session at or after `since` (a time.time() value), or None."""
    folder = os.path.join(codex_home, "generated_images", thread_id or "")
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    paths = [os.path.join(folder, n) for n in names if n.lower().endswith(IMAGE_EXTS)]
    # A second of slack for file systems that store coarse modification times.
    fresh = [p for p in paths if os.path.getmtime(p) >= since - 1.0]
    return max(fresh, key=os.path.getmtime) if fresh else None


def rollout_path(codex_home, thread_id):
    """The session's record file, or None: `sessions/<yyyy>/<mm>/<dd>/rollout-<time>-<id>.jsonl`, or for an archived
    session `archived_sessions/rollout-<time>-<id>.jsonl` (older archives are compressed, and are not found)."""
    if not thread_id:
        return None
    name = "rollout-*-%s.jsonl" % glob.escape(thread_id)
    paths = (glob.glob(os.path.join(codex_home, "sessions", "*", "*", "*", name))
             + glob.glob(os.path.join(codex_home, "archived_sessions", name)))
    return max(paths, key=os.path.getmtime) if paths else None


def actual_model(codex_home, thread_id):
    """"model:effort" of the session's latest turn as Codex recorded it, "" when unknown."""
    path = rollout_path(codex_home, thread_id)
    model = ""
    try:
        with open(path or "", encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"turn_context"' not in line:
                    continue
                try:
                    payload = json.loads(line).get("payload") or {}
                except ValueError:
                    continue
                if payload.get("model"):
                    model = payload["model"] + (":" + payload["effort"] if payload.get("effort") else "")
    except OSError:
        return ""
    return model


def run_quick(command, args, codex_home, timeout=30):
    """Runs a short codex command such as `archive <id>`; returns (exit code, its output).

    Whatever the command leaves running ends with it; past `timeout` seconds the command ends too (exit code -1)."""
    try:
        code, stdout, stderr = proc.run(list(command) + list(args), timeout,
                                        env=dict(os.environ, CODEX_HOME=codex_home))
    except subprocess.TimeoutExpired:
        return -1, "超过 %d 秒没有结束，已结束它" % timeout
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, str(exc)
    output = stdout + b"\n" + stderr
    return code, " ".join(output.decode("utf-8", "replace").split())


def archive(command, codex_home, thread_id):
    """Archives the session in Codex; "" when it worked, otherwise what went wrong."""
    code, output = run_quick(command, ["archive", thread_id], codex_home)
    return "" if code == 0 else (output[:200] or "退出码 %d" % code)
