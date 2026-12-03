import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

from imgstudio import store
from imgstudio.engines import antigravity
from imgstudio.engines.base import GenerateRequest
from tests.fake_antigravity import FakeAntigravity, write_hub
from tests.test_imaging import BLUE, GREEN, RED, bands, png_bytes, png_pixels
from tests.test_prompts import agent_lines

IDLE = "RUN_STATE_IDLE"
RUNNING = "RUN_STATE_RUNNING"
NAME = "c4d_gen_101010"


class Harness:
    """Drives the engine with a fake clock; every sleep advances one tick and runs that tick's actions."""

    def __init__(self, home=None, fake=None):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = home or self.tmp.name
        self.fake = fake or FakeAntigravity().start()
        self.daemon = os.path.join(self.home, ".gemini", "antigravity", "daemon")
        write_hub(self.daemon, self.fake.port, age=60)
        self.clock = 0.0
        self.actions = {}
        self.cancel = threading.Event()
        self.logs = []
        self.out = os.path.join(self.tmp.name, "out")
        self.engine = antigravity.AntigravityEngine(home=self.home, clock=lambda: self.clock, sleep=self.sleep,
                                                    poll_interval=1.5, idle_grace=15.0)

    def close(self):
        self.fake.stop()
        self.tmp.cleanup()

    def sleep(self, seconds):
        self.clock += seconds
        self.fake.tick += 1
        for action in self.actions.get(self.fake.tick, []):
            action()

    def at(self, tick, action):
        self.actions.setdefault(tick, []).append(action)

    @property
    def folder(self):
        return os.path.join(self.home, ".gemini", "antigravity", "brain", self.fake.conversation_id)

    def write(self, relative, data):
        path = os.path.join(self.folder, relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def run(self, **overrides):
        fields = dict(image_prompt="镀铬金属球", aspect_ratio="16:9", reference_paths=[], image_name=NAME,
                      output_dir=self.out, timeout_s=180.0, archive=True)
        fields.update(overrides)
        return self.engine.generate(GenerateRequest(**fields), self.logs.append, self.cancel)

    def archived(self):
        return [r for r in self.fake.requests
                if r["method"] == "UpdateConversation" and r["body"]["annotations"] == {"archived": True}]


class GenerateTest(unittest.TestCase):
    def setUp(self):
        self.h = Harness()

    def tearDown(self):
        self.h.close()

    def read(self, path):
        with open(path, "rb") as f:
            return f.read()

    def test_success_copies_the_stable_image_and_archives(self):
        self.h.at(3, lambda: self.h.write(NAME + "_1700000000000.jpg", b"jpeg-data"))
        result = self.h.run()
        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.h.fake.tick, 4)
        self.assertEqual(os.path.dirname(result.image_path), self.h.out)
        self.assertTrue(os.path.basename(result.image_path).startswith("ag_"))
        self.assertTrue(result.image_path.endswith(".jpg"))
        self.assertEqual(self.read(result.image_path), b"jpeg-data")
        self.assertEqual(result.conversation_id, self.h.fake.conversation_id)
        self.assertEqual(len(self.h.archived()), 1)
        create = next(r for r in self.h.fake.requests if r["method"] == "CreateConversation")
        self.assertIn("ImageName: " + NAME, create["body"]["prompt"][0]["text"])
        self.assertEqual(create["body"]["tags"], ["c4d-imagegen"])

    def test_waits_until_the_image_stops_growing(self):
        self.h.at(2, lambda: self.h.write(NAME + "_1.jpg", b"x" * 100))
        self.h.at(3, lambda: self.h.write(NAME + "_1.jpg", b"x" * 200))
        result = self.h.run()
        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.h.fake.tick, 4)
        self.assertEqual(len(self.read(result.image_path)), 200)

    def test_sends_the_chosen_model_and_reports_the_one_that_ran(self):
        self.h.write(os.path.join(".system_generated", "logs", "transcript.jsonl"), "\n".join([
            json.dumps({"type": "USER_INPUT", "content": "request"}),
            json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-hydrogen-tiered-high", "tool_calls": []}),
        ]).encode("utf-8"))
        self.h.at(3, lambda: self.h.write(NAME + "_1.jpg", b"jpeg-data"))
        result = self.h.run(model="gemini-4-hydrogen-medium")
        self.assertTrue(result.ok, result.error)
        create = next(r for r in self.h.fake.requests if r["method"] == "CreateConversation")
        self.assertEqual(create["body"]["model"], "gemini-4-hydrogen-medium")
        self.assertEqual(result.model, "gemini-4-hydrogen-tiered-high")

    def test_idle_main_conversation_with_a_busy_subagent_is_not_a_failure(self):
        self.h.fake.main_state = lambda tick: IDLE
        self.h.fake.child_states = lambda tick: [RUNNING] if tick < 20 else [IDLE]
        self.h.at(18, lambda: self.h.write(NAME + "_1.jpg", b"late"))
        result = self.h.run()
        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.read(result.image_path), b"late")

    def test_everything_idle_without_an_image_fails_after_the_grace_period(self):
        self.h.fake.main_state = lambda tick: IDLE
        self.h.write(os.path.join(".system_generated", "logs", "transcript.jsonl"), "\n".join([
            json.dumps({"type": "USER_INPUT", "content": "request"}),
            json.dumps({"type": "PLANNER_RESPONSE", "content": "Thinking"}),
            json.dumps({"type": "PLANNER_RESPONSE", "content": "图片额度已用完，请明天再试"}),
        ]).encode("utf-8"))
        result = self.h.run()
        self.assertFalse(result.ok)
        self.assertIn("没有生成图片", result.error)
        self.assertIn("图片额度已用完", result.error)
        self.assertAlmostEqual(self.h.clock, 15.0, delta=1.6)
        self.assertEqual(len(self.h.archived()), 1)

    def test_timeout_stops_the_task_in_antigravity_then_archives(self):
        result = self.h.run(timeout_s=10)
        self.assertFalse(result.ok or result.stopped)
        self.assertIn("超时", result.error)
        self.assertGreaterEqual(self.h.clock, 10)
        self.assertLess(self.h.clock, 12)
        self.assertEqual(self.h.fake.methods()[-2:], ["ForceStopCascadeTree", "UpdateConversation"])
        self.assertTrue(any("已在 Antigravity 里停止" in line for line in self.h.logs), self.h.logs)

    def test_cancel_stops_the_task_in_antigravity_then_archives(self):
        marker = {}

        def stop():
            self.h.cancel.set()
            marker["requests"] = len(self.h.fake.requests)

        self.h.at(2, stop)
        result = self.h.run()
        self.assertFalse(result.ok)
        self.assertTrue(result.stopped)
        after = self.h.fake.requests[marker["requests"]:]
        self.assertEqual([r["method"] for r in after], ["ForceStopCascadeTree", "UpdateConversation"])
        self.assertEqual(after[0]["body"], {"conversationId": self.h.fake.conversation_id})

    def test_cancel_still_ends_when_antigravity_cannot_stop_the_task(self):
        self.h.fake.force_stop_error = "could not find conversation"
        self.h.at(2, self.h.cancel.set)
        result = self.h.run()
        self.assertTrue(result.stopped)
        self.assertTrue(any("没能停止" in line for line in self.h.logs))
        self.assertEqual(len(self.h.archived()), 1)

    def test_archive_can_be_disabled(self):
        self.h.at(1, lambda: self.h.write(NAME + "_1.jpg", b"data"))
        result = self.h.run(archive=False)
        self.assertTrue(result.ok, result.error)
        self.assertNotIn("UpdateConversation", self.h.fake.methods())

    def sent(self):
        create = next(r for r in self.h.fake.requests if r["method"] == "CreateConversation")
        return agent_lines(create["body"]["prompt"][0]["text"])

    def test_21_to_9_is_made_as_16_to_9_and_cut_to_shape(self):
        # Antigravity's image tool takes seven ratios, and 21:9 is not among them.
        picture = png_bytes(bands(224, (15, RED), (96, GREEN), (15, BLUE)))
        self.h.at(3, lambda: self.h.write(NAME + "_1.png", picture))
        result = self.h.run(aspect_ratio="21:9")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(store.image_size(result.image_path), (224, 96))
        self.assertEqual({pixel for row in png_pixels(result.image_path) for pixel in row}, {GREEN})
        self.assertEqual(self.sent()["AspectRatio"], "16:9")
        self.assertIn("镀铬金属球 The picture will be cut to 21:9 afterwards", self.sent()["Prompt"])
        self.assertIn("Antigravity 的生图工具没有 21:9，先出 16:9 再裁掉上下", self.h.logs)
        self.assertIn("已裁成 21:9（224×96）", self.h.logs)

    def test_a_ratio_antigravity_has_is_asked_for_as_it_is(self):
        self.h.at(3, lambda: self.h.write(NAME + "_1.jpg", b"jpeg-data"))
        result = self.h.run(aspect_ratio="3:2")
        self.assertEqual(self.read(result.image_path), b"jpeg-data")
        self.assertEqual((self.sent()["AspectRatio"], self.sent()["Prompt"]), ("3:2", "镀铬金属球"))
        self.assertFalse([line for line in self.h.logs if "裁" in line])

    def test_an_image_that_cannot_be_cut_to_21_to_9_is_still_delivered(self):
        self.h.at(3, lambda: self.h.write(NAME + "_1.webp", b"RIFF\x04\x00\x00\x00WEBP"))
        result = self.h.run(aspect_ratio="21:9")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.read(result.image_path), b"RIFF\x04\x00\x00\x00WEBP")
        self.assertTrue(any(line.startswith("没能裁成 21:9") and line.endswith("这张图保持 16:9") for line in self.h.logs),
                        self.h.logs)

    def test_other_images_are_not_taken_while_the_expected_one_is_pending(self):
        self.h.at(1, lambda: self.h.write("unrelated.png", b"other"))
        self.h.at(1, lambda: self.h.write(os.path.join(".system_generated", "steps", "media_0.png"), b"log"))
        self.h.at(3, lambda: self.h.write(NAME + "_1.jpg", b"expected"))
        result = self.h.run()
        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.read(result.image_path), b"expected")

    def test_renamed_image_is_taken_once_the_agent_is_done(self):
        self.h.fake.main_state = lambda tick: RUNNING if tick < 2 else IDLE
        self.h.at(1, lambda: self.h.write("chrome_ball.png", b"renamed"))
        result = self.h.run()
        self.assertTrue(result.ok, result.error)
        self.assertTrue(result.image_path.endswith(".png"))
        self.assertEqual(self.read(result.image_path), b"renamed")
        self.assertTrue(any("文件名与预期不同" in line for line in self.h.logs))

    def test_lost_connection_fails_instead_of_waiting_for_the_timeout(self):
        self.h.at(1, self.h.fake.stop)
        with mock.patch.object(antigravity, "MAX_STATUS_ERRORS", 2):
            result = self.h.run()
        self.assertFalse(result.ok)
        self.assertIn("连接中断", result.error)
        self.assertLess(self.h.clock, 30)

    def test_a_status_query_that_fails_once_or_twice_is_not_worth_a_log_line(self):
        # Antigravity can take longer than the query waits right after it was given a task.
        self.h.fake.failures["GetConversation"] = 2
        self.h.at(4, lambda: self.h.write(NAME + "_1.jpg", b"jpeg-data"))
        result = self.h.run()
        self.assertTrue(result.ok, result.error)
        self.assertFalse([line for line in self.h.logs if "查询 Antigravity 状态失败" in line], self.h.logs)

    def test_status_queries_that_keep_failing_are_reported_once_and_then_end_the_run(self):
        self.h.fake.failures["GetConversation"] = 100
        result = self.h.run()
        self.assertFalse(result.ok)
        self.assertIn("连接中断", result.error)
        self.assertEqual(len([line for line in self.h.logs if "查询 Antigravity 状态失败" in line]), 1, self.h.logs)
        self.assertEqual(self.h.fake.methods().count("GetConversation"), antigravity.MAX_STATUS_ERRORS)

    def test_a_stop_reaches_antigravity_soon_while_it_does_not_answer_status_queries(self):
        self.h.engine = antigravity.AntigravityEngine(home=self.h.home, clock=lambda: self.h.clock,
                                                      sleep=self.h.sleep, poll_timeout=0.3)
        self.h.fake.delays["GetConversation"] = 3.0
        stopped_at = []
        self.h.fake.on_force_stop = lambda cid: stopped_at.append(time.monotonic())
        cancel_at = time.monotonic() + 0.5
        threading.Timer(0.5, self.h.cancel.set).start()
        result = self.h.run()
        self.assertTrue(result.stopped)
        self.assertEqual(len(stopped_at), 1)
        self.assertLess(stopped_at[0] - cancel_at, 1.0)

    def test_check_reports_the_version(self):
        status = self.h.engine.check()
        self.assertTrue(status.ok)
        self.assertIn("2.36.0", status.message)


class ConnectionTest(unittest.TestCase):
    def test_no_service(self):
        with tempfile.TemporaryDirectory() as home:
            engine = antigravity.AntigravityEngine(home=home)
            self.assertFalse(engine.check().ok)
            request = GenerateRequest("p", "1:1", [], NAME, os.path.join(home, "out"))
            result = engine.generate(request, lambda line: None, threading.Event())
            self.assertFalse(result.ok)
            self.assertIn("Antigravity", result.error)

    def test_stale_service_is_replaced_and_create_is_retried(self):
        h = Harness()
        try:
            self.assertTrue(h.engine.check().ok)
            h.fake.stop()
            replacement = FakeAntigravity(conversation_id="conv-0002").start()
            h.fake = replacement
            write_hub(h.daemon, replacement.port, age=0)
            h.at(1, lambda: h.write(NAME + "_1.jpg", b"from-replacement"))
            result = h.run()
            self.assertTrue(result.ok, result.error)
            self.assertEqual(result.conversation_id, "conv-0002")
            self.assertTrue(any("重新查找" in line for line in h.logs))
        finally:
            h.close()


if __name__ == "__main__":
    unittest.main()
