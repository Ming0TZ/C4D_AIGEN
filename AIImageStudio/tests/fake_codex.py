"""Stands in for codex.exe in the tests: replays scripted runs and records how it was called.

Run as `python fake_codex.py <codex arguments>`. FAKE_CODEX_SCRIPT names a JSON file:
    {"version": "codex-cli 0.171.0", "logged_in": true, "runs": [run, ...]}
"login_output" replaces what `login status` prints when not logged in; "broken": {"exit": 3, "stderr": ...} makes
every call fail that way.
Each `exec` call (including `exec resume`) takes the next run. A run is {"thread_id": ..., "steps": [...], "exit": 0}:
    {"event": {...}}                            print one JSON event line
    {"sleep": seconds}
    {"image": "name.png"}                       write a tiny PNG to $CODEX_HOME/generated_images/<thread_id>/
    {"partial_image": "name.png"}               the same, but only the first half of the file, as if cut off
    {"rollout": {"model": ..., "effort": ...}}  append a turn_context record to the session's rollout file
    {"child": seconds}                          start a child process that sleeps that long
    {"stderr": "text"}
Every call appends {"argv", "stdin", "cwd", "codex_home", "pid"} to FAKE_CODEX_LOG, and {"child_pid"} for each child.
"""
import json
import os
import struct
import subprocess
import sys
import time
import zlib


def tiny_png(rgb=(200, 120, 40)):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"\x00" + bytes(rgb)))
            + chunk(b"IEND", b""))


def _record(entry):
    with open(os.environ["FAKE_CODEX_LOG"], "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _next_run(script):
    counter = os.environ["FAKE_CODEX_SCRIPT"] + ".n"
    taken = int(open(counter).read()) if os.path.exists(counter) else 0
    with open(counter, "w") as f:
        f.write(str(taken + 1))
    runs = script.get("runs", [])
    return runs[taken] if taken < len(runs) else {"steps": [], "exit": 1}


def _rollout_path(codex_home, thread_id):
    day = time.strftime("%Y/%m/%d").split("/")
    folder = os.path.join(codex_home, "sessions", *day)
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "rollout-%s-%s.jsonl" % (time.strftime("%Y-%m-%dT%H-%M-%S"), thread_id))


def _play(run, codex_home):
    thread_id = run.get("thread_id", "")
    for step in run.get("steps", []):
        if "event" in step:
            # Codex writes UTF-8 whatever the console code page is.
            sys.stdout.buffer.write((json.dumps(step["event"], ensure_ascii=False) + "\n").encode("utf-8"))
            sys.stdout.flush()
        elif "sleep" in step:
            time.sleep(step["sleep"])
        elif "image" in step or "partial_image" in step:
            folder = os.path.join(codex_home, "generated_images", thread_id)
            os.makedirs(folder, exist_ok=True)
            data = tiny_png()
            with open(os.path.join(folder, step.get("image") or step["partial_image"]), "wb") as f:
                f.write(data if "image" in step else data[:len(data) // 2])
        elif "rollout" in step:
            existing = [n for n in os.listdir(os.path.dirname(_rollout_path(codex_home, thread_id)))
                        if n.endswith(thread_id + ".jsonl")]
            path = (os.path.join(os.path.dirname(_rollout_path(codex_home, thread_id)), existing[0]) if existing
                    else _rollout_path(codex_home, thread_id))
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"type": "session_meta", "payload": {"id": thread_id}}) + "\n")
                f.write(json.dumps({"type": "turn_context", "payload": dict(step["rollout"])}) + "\n")
        elif "child" in step:
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(%f)" % step["child"]])
            _record({"child_pid": child.pid})
        elif "stderr" in step:
            sys.stderr.buffer.write((step["stderr"] + "\n").encode("utf-8"))
            sys.stderr.flush()
    return int(run.get("exit", 0))


def main(argv):
    with open(os.environ["FAKE_CODEX_SCRIPT"], encoding="utf-8") as f:
        script = json.load(f)
    codex_home = os.environ.get("CODEX_HOME", "")
    stdin = sys.stdin.buffer.read().decode("utf-8") if argv and argv[-1] == "-" else ""
    _record({"argv": argv, "stdin": stdin, "cwd": os.getcwd(), "codex_home": codex_home, "pid": os.getpid()})
    broken = script.get("broken")
    if broken:
        # Every call fails the same way, as a damaged install would.
        sys.stderr.buffer.write((broken.get("stderr", "") + "\n").encode("utf-8"))
        return int(broken.get("exit", 3))
    if argv[:1] == ["--version"]:
        print(script.get("version", "codex-cli 0.171.0-alpha.13.2"))
        return 0
    if argv[:2] == ["login", "status"]:
        if script.get("logged_in", True):
            print("Logged in using ChatGPT")
            return 0
        print(script.get("login_output", "Not logged in"))
        return 1
    if argv[:1] == ["archive"]:
        # Like Codex: the session's record moves from sessions/<yyyy>/<mm>/<dd>/ to archived_sessions/.
        thread_id = argv[1] if len(argv) > 1 else ""
        sessions = os.path.join(codex_home, "sessions")
        for folder, _dirs, names in os.walk(sessions):
            for name in names:
                if thread_id and name.endswith("-%s.jsonl" % thread_id):
                    archived = os.path.join(codex_home, "archived_sessions")
                    os.makedirs(archived, exist_ok=True)
                    os.replace(os.path.join(folder, name), os.path.join(archived, name))
        return 0
    if argv[:1] == ["exec"]:
        return _play(_next_run(script), codex_home)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
