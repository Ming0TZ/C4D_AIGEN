import gc
import json
import os
import signal
import sys
import tempfile
import threading
import time
import unittest
import warnings
from unittest import mock

from imgstudio.engines import antigravity, codex
from imgstudio.engines.base import GenerateRequest
from tests import fake_codex

FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_codex.py")
THREAD = "bbbbbbbb-0000-7000-8000-000000000002"
COMPLETED = {"event": {"type": "turn.completed", "usage": {"input_tokens": 900, "output_tokens": 40}}}


def started(thread=THREAD):
    return {"event": {"type": "thread.started", "thread_id": thread}}


def said(text):
    return {"event": {"type": "item.completed", "item": {"id": "item_1", "type": "agent_message", "text": text}}}


class Harness:
    """The real engine driving tests/fake_codex.py, with its own Codex home and output folder."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.codex_home = os.path.join(self.tmp.name, ".codex")
        os.makedirs(self.codex_home)
        self.script = os.path.join(self.tmp.name, "script.json")
        self.log = os.path.join(self.tmp.name, "calls.jsonl")
        self.env = mock.patch.dict(os.environ, {"FAKE_CODEX_SCRIPT": self.script, "FAKE_CODEX_LOG": self.log})
        self.env.start()
        self.out = os.path.join(self.tmp.name, "AIImageStudio", "gallery")
        self.engine = codex.CodexEngine(command=[sys.executable, FAKE], codex_home=self.codex_home)
        self.cancel = threading.Event()
        self.logs = []
        self.script_data = {"runs": []}
        self.save_script()

    def close(self):
        for pid in self.still_running(grace_s=0):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        self.env.stop()
        self.tmp.cleanup()

    def save_script(self):
        with open(self.script, "w", encoding="utf-8") as f:
            json.dump(self.script_data, f, ensure_ascii=False)

    def runs(self, *runs):
        self.script_data["runs"] = list(runs)
        self.save_script()

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def exec_calls(self):
        return [c for c in self.calls() if c.get("argv", [None])[:1] == ["exec"]]

    def still_running(self, grace_s=3.0):
        """Processes the fake codex started (itself and its children) that are still alive after a short grace."""
        pids = [c.get("pid") or c.get("child_pid") for c in self.calls()]
        deadline = time.monotonic() + grace_s
        while True:
            alive = [pid for pid in pids if pid and antigravity.pid_alive(pid)]
            if not alive or time.monotonic() > deadline:
                return alive
            time.sleep(0.1)

    def generate(self, **overrides):
        fields = dict(image_prompt="镀铬金属球", aspect_ratio="16:9", reference_paths=[], image_name="c4d_gen_101010",
                      output_dir=self.out, model="gpt-6.2-sol:medium", timeout_s=60.0, archive=False)
        fields.update(overrides)
        return self.engine.generate(GenerateRequest(**fields), self.logs.append, self.cancel)


class GenerateTest(unittest.TestCase):
    def setUp(self):
        self.h = Harness()

    def tearDown(self):
        self.h.close()

    def test_the_new_image_lands_in_the_gallery(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), said("好的，开始生成。"), {"image": "exec-7d56.png"},
                                                     said("已生成。"), COMPLETED]})
        result = self.h.generate()
        self.assertTrue(result.ok, result.error)
        self.assertEqual(os.path.dirname(result.image_path), self.h.out)
        self.assertRegex(os.path.basename(result.image_path), r"^cx_\d{8}_\d{6}\.png$")
        with open(result.image_path, "rb") as f:
            self.assertEqual(f.read(), fake_codex.tiny_png())
        self.assertEqual(result.conversation_id, THREAD)

    def test_codex_runs_the_chosen_model_read_only_and_without_approvals(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), {"image": "exec-1.png"}, COMPLETED]})
        self.h.generate(model="gpt-6.2-astra:high")
        argv = self.h.exec_calls()[0]["argv"]
        pairs = set(zip(argv, argv[1:]))
        for pair in (("-m", "gpt-6.2-astra"), ("-c", 'model_reasoning_effort="high"'),
                     ("-c", 'sandbox_mode="read-only"'), ("-c", 'approval_policy="never"')):
            self.assertIn(pair, pairs)
        self.assertEqual(argv[:2], ["exec", "--json"])
        self.assertEqual(argv[-1], "-")

    def test_image_runs_switch_off_every_mcp_server_and_plugin_without_editing_the_config(self):
        config = os.path.join(self.h.codex_home, "config.toml")
        text = ('model = "gpt-6.2-astra"\n\n[mcp_servers.blender]\ncommand = \'C:\\x\\mcp-for-blender.exe\'\n\n'
                '[mcp_servers.cinema4d]\nurl = "http://127.0.0.1:5556/mcp"\n\n[mcp_servers.cinema4d.http_headers]\n'
                'Authorization = "Bearer test-token"\n\n[plugins."computer-use@openai-bundled"]\nenabled = true\n\n'
                '[plugins."browser@openai-bundled"]\nenabled = true\n\n[plugins."old@openai-bundled"]\nenabled = false\n')
        with open(config, "w", encoding="utf-8") as f:
            f.write(text)
        self.h.runs({"thread_id": THREAD, "steps": [started(), {"image": "exec-1.png"}, COMPLETED]})
        self.h.generate()
        argv = self.h.exec_calls()[0]["argv"]
        overrides = {value for flag, value in zip(argv, argv[1:]) if flag == "-c"}
        for value in ("mcp_servers.blender.enabled=false", "mcp_servers.cinema4d.enabled=false",
                      'plugins."computer-use@openai-bundled".enabled=false',
                      'plugins."browser@openai-bundled".enabled=false'):
            self.assertIn(value, overrides)
        self.assertNotIn("test-token", " ".join(argv))
        with open(config, encoding="utf-8") as f:
            self.assertEqual(f.read(), text)

    def test_the_instruction_passes_the_references_in_order_and_asks_for_the_aspect_ratio(self):
        first, second = (os.path.join(self.h.tmp.name, name) for name in ("视图.png", "材质.png"))
        for path in (first, second):
            with open(path, "wb") as f:
                f.write(fake_codex.tiny_png())
        self.h.runs({"thread_id": THREAD, "steps": [started(), {"image": "exec-1.png"}, COMPLETED]})
        self.h.generate(image_prompt="把图2的金色材质用到图1的立方体上", aspect_ratio="3:4",
                        reference_paths=[first, second])
        instruction = self.h.exec_calls()[0]["stdin"]
        self.assertIn("image_gen", instruction)
        self.assertIn("把图2的金色材质用到图1的立方体上", instruction)
        self.assertIn("3:4", instruction)
        self.assertIn(json.dumps([first, second], ensure_ascii=False), instruction)

    def test_the_instruction_lets_codex_look_at_the_references_first(self):
        # Codex's image tool wants a local image seen before it is used. Told "a single call" and "do not view
        # files", Codex gave up in 2 of 18 real runs with references: "图像工具要求先查看本地参考图".
        self.h.runs({"thread_id": THREAD, "steps": [started(), {"image": "exec-1.png"}, COMPLETED]})
        self.h.generate(reference_paths=[os.path.join(self.h.tmp.name, "视图.png")])
        rules = self.h.exec_calls()[0]["stdin"].split("\n\n")[0]
        self.assertIn("call the built-in image_gen tool exactly once", rules)
        self.assertIn("look at exactly those files with view_image", rules)
        self.assertNotIn("in a single call", rules)
        self.assertNotIn("Do not read or view files", rules)
        self.assertIn("do not read or view any other file", rules)

    def test_reports_the_model_codex_actually_ran(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), {"rollout": {"model": "gpt-6.2-astra", "effort": "high"}},
                                                     {"image": "exec-1.png"}, COMPLETED]})
        self.assertEqual(self.h.generate(model="gpt-6.2-sol:medium").model, "gpt-6.2-astra:high")

    def test_reports_the_model_codex_actually_ran_when_the_session_is_archived(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), {"rollout": {"model": "gpt-6.2-astra", "effort": "high"}},
                                                     {"image": "exec-1.png"}, COMPLETED]})
        result = self.h.generate(model="gpt-6.2-sol:medium", archive=True)
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.model, "gpt-6.2-astra:high")

    def test_archives_the_session_only_when_asked(self):
        kept, archived = THREAD, "cccccccc-0000-7000-8000-000000000003"
        self.h.runs({"thread_id": archived, "steps": [started(archived), {"image": "exec-1.png"}, COMPLETED]},
                    {"thread_id": kept, "steps": [started(kept), {"image": "exec-2.png"}, COMPLETED]})
        self.assertTrue(self.h.generate(archive=True).ok)
        self.assertTrue(self.h.generate(archive=False).ok)
        self.assertEqual([c["argv"] for c in self.h.calls() if c.get("argv", [None])[0] == "archive"],
                         [["archive", archived]])

    def test_a_failed_turn_reports_codex_s_own_message(self):
        failed = {"event": {"type": "turn.failed", "error": {"message": "You've hit your usage limit. Try again later."}}}
        self.h.runs({"thread_id": THREAD, "steps": [started(), failed], "exit": 1})
        result = self.h.generate()
        self.assertFalse(result.ok)
        self.assertIn("You've hit your usage limit. Try again later.", result.error)

    def test_no_image_reports_what_codex_last_said(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), said("抱歉，这个请求我没法生成。"), COMPLETED]})
        result = self.h.generate()
        self.assertFalse(result.ok)
        self.assertIn("没有生成图片", result.error)
        self.assertIn("抱歉，这个请求我没法生成。", result.error)

    def test_stop_ends_codex_and_the_processes_it_started(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), {"child": 30}, {"sleep": 8}]})
        threading.Timer(1.5, self.h.cancel.set).start()
        result = self.h.generate()
        self.assertTrue(result.stopped)
        self.assertFalse(result.ok)
        self.assertEqual(self.h.still_running(), [])

    def test_a_run_past_the_time_limit_is_ended_and_reported(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), {"child": 30}, {"sleep": 8}]})
        result = self.h.generate(timeout_s=1.0)
        self.assertFalse(result.ok or result.stopped)
        self.assertIn("超时", result.error)
        self.assertEqual(self.h.still_running(), [])

    def test_an_image_saved_before_the_time_limit_is_still_delivered(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), {"image": "exec-1.png"}, {"sleep": 8}]})
        result = self.h.generate(timeout_s=2.0)
        self.assertTrue(result.ok, result.error)
        self.assertTrue(os.path.isfile(result.image_path))
        self.assertTrue(any("超时" in line for line in self.h.logs), self.h.logs)
        self.assertEqual(self.h.still_running(), [])

    def test_an_image_cut_off_by_the_time_limit_is_not_delivered(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), {"partial_image": "exec-1.png"}, {"sleep": 8}]})
        result = self.h.generate(timeout_s=2.0)
        self.assertFalse(result.ok)
        self.assertIn("超时", result.error)
        self.assertFalse(os.path.isdir(self.h.out) and os.listdir(self.h.out))

    def test_codex_lingering_after_its_turn_does_not_hold_up_the_image(self):
        # Real Codex took 7 s to exit after saying the turn was done; the image was already saved by then.
        self.h.runs({"thread_id": THREAD, "steps": [started(), {"image": "exec-1.png"}, said("已生成。"), COMPLETED,
                                                     {"sleep": 8}]})
        result = self.h.generate()
        self.assertTrue(result.ok, result.error)
        self.assertLess(result.elapsed_s, 5.0)
        self.assertEqual(self.h.still_running(), [])

    def test_codex_quitting_at_once_reports_what_it_printed(self):
        self.h.runs({"steps": [{"stderr": "Error: invalid value for '--config': unknown key `sandbox_mode`"}],
                     "exit": 2})
        result = self.h.generate()
        self.assertFalse(result.ok)
        self.assertIn("unknown key `sandbox_mode`", result.error)

    def test_progress_goes_to_the_log(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), said("我会用 imagegen 生成这张图。"),
                                                     {"image": "exec-1.png"}, COMPLETED]})
        self.h.generate()
        self.assertTrue(any(THREAD[:8] in line for line in self.h.logs), self.h.logs)
        self.assertIn("Codex：我会用 imagegen 生成这张图。", self.h.logs)

    def test_runs_leave_no_open_pipes_or_running_processes_behind(self):
        other = "cccccccc-0000-7000-8000-000000000003"
        self.h.runs({"thread_id": THREAD, "steps": [started(), {"image": "exec-1.png"}, COMPLETED]},
                    {"thread_id": other, "steps": [started(other), {"child": 30}, {"sleep": 8}]})
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            self.assertTrue(self.h.generate().ok)
            self.assertFalse(self.h.generate(timeout_s=1.0).ok)
            gc.collect()
        self.assertEqual([str(w.message) for w in caught if issubclass(w.category, ResourceWarning)], [])


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.h = Harness()

    def tearDown(self):
        self.h.close()

    def test_ready_shows_the_short_codex_version(self):
        self.h.script_data.update(version="codex-cli 0.171.0-alpha.13.2", logged_in=True)
        self.h.save_script()
        status = self.h.engine.check()
        self.assertTrue(status.ok)
        self.assertEqual(status.message, "已就绪 · Codex 0.171")

    def test_not_logged_in_says_so(self):
        self.h.script_data.update(logged_in=False)
        self.h.save_script()
        status = self.h.engine.check()
        self.assertFalse(status.ok)
        self.assertIn("没有登录", status.message)

    def test_codex_that_fails_to_run_says_so_instead_of_not_logged_in(self):
        self.h.script_data.update(broken={"exit": 3, "stderr": "error: failed to load codex_core.dll"})
        self.h.save_script()
        status = self.h.engine.check()
        self.assertEqual((status.ok, status.message), (False, "Codex 运行出错：error: failed to load codex_core.dll"))

    def test_a_login_status_codex_cannot_read_is_not_called_logged_out(self):
        self.h.script_data.update(logged_in=False, login_output="Error: failed to read auth.json: Access is denied.")
        self.h.save_script()
        status = self.h.engine.check()
        self.assertEqual((status.ok, status.message),
                         (False, "Codex 查不到登录状态：Error: failed to read auth.json: Access is denied."))

    def test_without_codex_installed_both_check_and_generate_say_so(self):
        engine = codex.CodexEngine(codex_home=self.h.codex_home, local_appdata=self.h.tmp.name)
        self.assertEqual((engine.check().ok, engine.check().message), (False, "找不到 Codex，请先安装 Codex 桌面版"))
        result = engine.generate(GenerateRequest("球", "1:1", [], "c4d_gen_1", self.h.out), self.h.logs.append,
                                 self.h.cancel)
        self.assertEqual((result.ok, result.error), (False, "找不到 Codex，请先安装 Codex 桌面版"))

    def test_codex_keeps_its_data_where_the_codex_home_variable_says(self):
        with mock.patch.dict(os.environ, {"CODEX_HOME": self.h.codex_home}):
            engine = codex.CodexEngine(command=[sys.executable, FAKE])
        self.assertTrue(engine.check().ok)
        self.assertEqual({c["codex_home"] for c in self.h.calls()}, {self.h.codex_home})


if __name__ == "__main__":
    unittest.main()
