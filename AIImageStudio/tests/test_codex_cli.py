import json
import os
import sys
import tempfile
import time
import unittest

from imgstudio import codex_cli
from imgstudio.engines import antigravity


class FindCodexTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bin = os.path.join(self.tmp.name, "OpenAI", "Codex", "bin")

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, folder, name, age_s):
        path = os.path.join(self.bin, folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"MZ")
        stamp = time.time() - age_s
        os.utime(path, (stamp, stamp))
        return path

    def test_picks_the_newest_codex_exe_after_an_upgrade_left_the_old_folder(self):
        self.put("1a2b3c4d5e6f7081", "codex.exe", age_s=86400)
        newer = self.put("9a1b2c3d4e5f6071", "codex.exe", age_s=60)
        # Codex also keeps folders with only helper tools; those never count.
        self.put("0f1e2d3c4b5a6978", "rg.exe", age_s=1)
        self.assertEqual(codex_cli.find_codex(self.tmp.name), newer)

    def test_no_codex_installed(self):
        self.assertIsNone(codex_cli.find_codex(self.tmp.name))
        self.put("0f1e2d3c4b5a6978", "rg.exe", age_s=1)
        self.assertIsNone(codex_cli.find_codex(self.tmp.name))


class ActualModelTest(unittest.TestCase):
    THREAD = "aaaaaaaa-0000-7000-8000-000000000001"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def record(self, *folders):
        path = os.path.join(self.tmp.name, *folders, "rollout-2026-12-01T00-32-25-%s.jsonl" % self.THREAD)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "session_meta", "payload": {"id": self.THREAD}}) + "\n")
            f.write(json.dumps({"type": "turn_context", "payload": {"model": "gpt-6.2-sol", "effort": "medium"}}) + "\n")

    def test_reads_the_model_of_a_live_session(self):
        self.record("sessions", "2026", "12", "01")
        self.assertEqual(codex_cli.actual_model(self.tmp.name, self.THREAD), "gpt-6.2-sol:medium")

    def test_reads_the_model_of_a_session_archived_in_codex(self):
        self.record("archived_sessions")
        self.assertEqual(codex_cli.actual_model(self.tmp.name, self.THREAD), "gpt-6.2-sol:medium")

    def test_unknown_session(self):
        self.assertEqual(codex_cli.actual_model(self.tmp.name, self.THREAD), "")


# Both start a helper that inherits their output and outlives them, as a background helper of codex would.
LEAVES_A_HELPER = ("import subprocess, sys; child = subprocess.Popen([sys.executable, '-c', 'import time; "
                   "time.sleep(8)']); print('done', child.pid)")
HANGS = ("import os, subprocess, sys, time; child = subprocess.Popen([sys.executable, '-c', 'import time; "
         "time.sleep(8)']); open(sys.argv[1], 'w').write('%d %d' % (os.getpid(), child.pid)); time.sleep(30)")


class RunQuickTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def assert_gone(self, pid):
        deadline = time.monotonic() + 3.0
        while antigravity.pid_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(antigravity.pid_alive(pid))

    def test_a_command_that_leaves_a_helper_running_returns_as_soon_as_it_exits(self):
        started = time.monotonic()
        code, output = codex_cli.run_quick([sys.executable, "-c", LEAVES_A_HELPER], [], self.tmp.name, timeout=5)
        self.assertLess(time.monotonic() - started, 3.0)
        self.assertEqual(code, 0)
        word, pid = output.split()
        self.assertEqual(word, "done")
        self.assert_gone(int(pid))

    def test_a_command_that_hangs_ends_at_the_time_limit_with_everything_it_started(self):
        pids = os.path.join(self.tmp.name, "pids.txt")
        started = time.monotonic()
        code, output = codex_cli.run_quick([sys.executable, "-c", HANGS, pids], [], self.tmp.name, timeout=1)
        self.assertLess(time.monotonic() - started, 3.0)
        self.assertNotEqual(code, 0)
        self.assertIn("超过 1 秒", output)
        with open(pids) as f:
            for pid in f.read().split():
                self.assert_gone(int(pid))


if __name__ == "__main__":
    unittest.main()
