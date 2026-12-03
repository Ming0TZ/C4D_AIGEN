import json
import os
import subprocess
import tempfile
import threading
import time
import unittest

from imgstudio import agent_chat, modeling
from tests.fake_antigravity import TOKEN, FakeAntigravity, write_hub
from tests.test_agent_chat import listed_references

IDLE = "RUN_STATE_IDLE"
RUNNING = "RUN_STATE_RUNNING"
AGENTAPI = "C:\\fake\\language_server.exe"


def mcp(tool, **arguments):
    return {"name": "call_mcp_tool", "args": {"Arguments": json.dumps(arguments, ensure_ascii=False),
                                              "ServerName": json.dumps("cinema4d"), "ToolName": json.dumps(tool)}}


class ChatHarness:
    """Fake clock: every sleep advances one tick (1.5 s) and runs that tick's scripted actions."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.fake = FakeAntigravity().start()
        write_hub(os.path.join(self.home, ".gemini", "antigravity", "daemon"), self.fake.port)
        self.busy = (0, 0)
        self.fake.main_state = lambda tick: RUNNING if self.busy[0] <= tick < self.busy[1] else IDLE
        self.clock = 0.0
        self.actions = {}
        self.events = []
        self.cancel = threading.Event()
        self.sent = []
        self.send_rc = 0
        self.on_send = None
        self.chat = agent_chat.ModelingChat(home=self.home, runner=self.runner, clock=lambda: self.clock,
                                            sleep=self.sleep, agentapi=AGENTAPI)

    def close(self):
        self.fake.stop()
        self.tmp.cleanup()

    @property
    def tick(self):
        return self.fake.tick

    def sleep(self, seconds):
        self.clock += seconds
        self.fake.tick += 1
        for action in self.actions.pop(self.fake.tick, []):
            action()

    def at(self, tick, action):
        self.actions.setdefault(tick, []).append(action)

    def runner(self, args, env):
        self.sent.append((args, env))
        if self.on_send:
            self.on_send(args[-1])
        return subprocess.CompletedProcess(args, self.send_rc, stdout="{}", stderr="send failed" if self.send_rc else "")

    def step(self, index, cid=None, **fields):
        path = os.path.join(self.home, ".gemini", "antigravity", "brain", cid or self.fake.conversation_id,
                            ".system_generated", "logs", "transcript.jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        record = dict(step_index=index, type=fields.pop("type", "PLANNER_RESPONSE"), **fields)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def script(self, start, steps, cid=None, busy=True):
        """steps: list of (tick offset, step index, fields) written relative to `start`."""
        last = start
        for offset, index, fields in steps:
            self.at(start + offset, lambda i=index, f=dict(fields): self.step(i, cid=cid, **f))
            last = max(last, start + offset)
        if busy:
            self.busy = (start + 1, last + 1)

    def turn(self, text="建一张木桌", refs=(), timeout=600, model="gemini-4-neon-high"):
        return self.chat.run_turn(text, list(refs), model, timeout, lambda kind, value: self.events.append((kind, value)),
                                  self.cancel)

    def first_turn(self):
        self.busy = (0, 4)
        self.script(0, [(1, 1, {"tool_calls": [mcp("create_entity", kind="object", type="cube", name="桌面")]}),
                        (2, 2, {"type": "GENERIC", "content": "Created At: x\nCompleted At: y\n{\"ok\": true}"}),
                        (3, 3, {"content": "已建好木桌。"})], busy=False)
        return self.turn()


class FirstTurnTest(unittest.TestCase):
    def setUp(self):
        self.h = ChatHarness()

    def tearDown(self):
        self.h.close()

    def test_first_turn_creates_a_conversation_and_reports_progress(self):
        result = self.h.first_turn()
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.reply, "已建好木桌。")
        self.assertEqual(result.tool_calls, 1)
        self.assertEqual(self.h.chat.conversation_id, self.h.fake.conversation_id)
        self.assertIn(("tool", "create_entity  kind=object, type=cube, name=桌面"), self.h.events)
        self.assertEqual(self.h.events[-1], ("reply", "已建好木桌。"))
        create = next(r for r in self.h.fake.requests if r["method"] == "CreateConversation")
        self.assertEqual(create["body"]["tags"], ["c4d-modeling"])
        self.assertTrue(create["body"]["title"].startswith("C4D 建模"))
        text = create["body"]["prompt"][0]["text"]
        self.assertTrue(text.startswith(agent_chat.RULES.splitlines()[0]))
        self.assertIn("建一张木桌", text)
        self.assertEqual(self.h.sent, [])
        self.assertNotIn("UpdateConversation", self.h.fake.methods())

    def test_result_names_the_model_the_agent_ran_on(self):
        self.h.script(0, [(1, 1, {"model": "gemini-4-neon-high", "tool_calls": [mcp("ping")]}),
                          (2, 2, {"model": "gemini-4-neon-high", "content": "好了。"})])
        result = self.h.turn()
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.model, "gemini-4-neon-high")

    def test_a_status_query_that_fails_once_or_twice_is_not_worth_a_log_line(self):
        self.h.fake.failures["GetConversation"] = 2
        result = self.h.first_turn()
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.reply, "已建好木桌。")
        self.assertFalse([event for event in self.h.events if event[0] == "warn"], self.h.events)

    def test_idle_main_conversation_with_a_busy_subagent_keeps_waiting(self):
        self.h.fake.child_states = lambda tick: [RUNNING] if tick < 10 else [IDLE]
        self.h.script(0, [(1, 1, {"tool_calls": [{"name": "invoke_subagent", "args": {}}]}),
                          (9, 2, {"content": "子代理完成后的回复"})], busy=False)
        result = self.h.turn()
        self.assertTrue(result.ok, result.error)
        self.assertGreaterEqual(self.h.tick, 10)
        self.assertEqual(result.reply, "子代理完成后的回复")

    def test_agent_that_stops_without_a_reply_ends_after_the_grace_period(self):
        self.h.script(0, [(1, 1, {"tool_calls": [mcp("ping")]})])
        result = self.h.turn()
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.reply, "")
        self.assertGreaterEqual(self.h.clock, 20)
        self.assertLess(self.h.clock, 30)

    def stop_when_force_stopped(self):
        self.h.fake.on_force_stop = lambda cid: setattr(self.h, "busy", (0, self.h.tick))

    def test_stop_force_stops_the_conversation_and_ends_once_it_is_idle(self):
        self.h.busy = (0, 10 ** 6)
        self.h.script(0, [(1, 1, {"tool_calls": [mcp("create_entity", kind="object", type="cube", name="桌面")]})],
                      busy=False)
        self.h.at(2, self.h.cancel.set)
        self.stop_when_force_stopped()
        result = self.h.turn()
        self.assertTrue(result.ok, result.error)
        self.assertTrue(result.stopped)
        self.assertEqual(result.tool_calls, 1)
        self.assertEqual(self.h.sent, [])
        stops = [r["body"] for r in self.h.fake.requests if r["method"] == "ForceStopCascadeTree"]
        self.assertEqual(stops, [{"conversationId": self.h.fake.conversation_id}])
        self.assertLess(self.h.clock, 10)

    def test_a_stop_reaches_antigravity_soon_while_it_does_not_answer_status_queries(self):
        self.h.chat = agent_chat.ModelingChat(home=self.h.home, runner=self.h.runner, clock=lambda: self.h.clock,
                                              sleep=self.h.sleep, agentapi=AGENTAPI, poll_timeout=0.3)
        self.h.fake.delays["GetConversation"] = 3.0
        stopped_at = []
        self.h.fake.on_force_stop = lambda cid: stopped_at.append(time.monotonic())
        cancel_at = time.monotonic() + 0.5
        threading.Timer(0.5, self.h.cancel.set).start()
        result = self.h.turn()
        self.assertTrue(result.stopped)
        self.assertEqual(len(stopped_at), 1)
        self.assertLess(stopped_at[0] - cancel_at, 1.0)

    def test_timeout_force_stops_the_turn(self):
        self.h.busy = (0, 10 ** 6)
        self.stop_when_force_stopped()
        result = self.h.turn(timeout=30)
        self.assertTrue(result.ok, result.error)
        self.assertTrue(result.timed_out)
        self.assertTrue(result.stopped)
        self.assertEqual(self.h.sent, [])
        self.assertTrue(any(kind == "warn" and "超过 30 秒" in text for kind, text in self.h.events))
        self.assertLess(self.h.clock, 40)

    def test_timeout_falls_back_to_asking_the_agent_when_it_cannot_be_force_stopped(self):
        self.h.fake.force_stop_error = "not supported"
        self.h.busy = (0, 10 ** 6)
        self.h.on_send = lambda text: self.h.script(self.h.tick, [(1, 5, {"content": "已停止，牌匾还差右侧卷轴。"})])
        result = self.h.turn(timeout=30)
        self.assertTrue(result.ok, result.error)
        self.assertTrue(result.timed_out)
        self.assertTrue(result.stopped)
        self.assertEqual(result.reply, "已停止，牌匾还差右侧卷轴。")
        self.assertEqual([args[-1] for args, _env in self.h.sent], [agent_chat.STOP_TEXT])
        self.assertTrue(any(kind == "warn" and "超过 30 秒" in text for kind, text in self.h.events))
        self.assertLess(self.h.clock, 40)

    def test_timeout_when_no_way_of_stopping_works(self):
        self.h.fake.force_stop_error = "not supported"
        self.h.busy = (0, 10 ** 6)
        self.h.send_rc = 1
        result = self.h.turn(timeout=30)
        self.assertFalse(result.ok)
        self.assertTrue(result.timed_out)
        self.assertIn("超过 30 秒", result.error)
        self.assertLess(self.h.clock, 40)

    def test_stop_falls_back_to_asking_the_agent_when_it_cannot_be_force_stopped(self):
        self.h.fake.force_stop_error = "not supported"
        self.h.busy = (0, 10 ** 6)
        self.h.at(2, self.h.cancel.set)

        def honour(text):
            now = self.h.tick
            self.h.script(now, [(1, 5, {"content": "已停止，停在了建桌腿之前。"})])

        self.h.on_send = honour
        result = self.h.turn()
        self.assertTrue(result.stopped)
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.reply, "已停止，停在了建桌腿之前。")
        self.assertEqual([args[-1] for args, _env in self.h.sent], [agent_chat.STOP_TEXT])

    def test_ignored_stop_gives_up_after_the_wait(self):
        self.h.fake.force_stop_error = "not supported"
        self.h.busy = (0, 10 ** 6)
        self.h.at(2, self.h.cancel.set)
        result = self.h.turn()
        self.assertFalse(result.ok)
        self.assertTrue(result.stopped)
        self.assertIn("没有停下", result.error)
        self.assertLess(self.h.clock, 75)
        self.assertEqual(len(self.h.sent), 1)

    def test_antigravity_not_running(self):
        with tempfile.TemporaryDirectory() as home:
            chat = agent_chat.ModelingChat(home=home, runner=self.h.runner, agentapi=AGENTAPI)
            result = chat.run_turn("建桌子", [], "flash", 60, lambda kind, value: None, threading.Event())
        self.assertFalse(result.ok)
        self.assertIn("Antigravity", result.error)

    def test_check_tells_whether_antigravity_is_there(self):
        self.assertTrue(self.h.chat.check().ok)
        with tempfile.TemporaryDirectory() as home:
            status = agent_chat.ModelingChat(home=home).check()
        self.assertEqual((status.ok, status.message), (False, "找不到 Antigravity，请先启动 Antigravity"))

    def test_a_new_chat_given_earlier_work_starts_with_it(self):
        self.h.chat.history = [("照图1建一张木桌", "已建好木桌。")]
        self.h.script(0, [(1, 1, {"content": "已加上抽屉。"})])
        result = self.h.turn("加一个抽屉")
        self.assertTrue(result.ok, result.error)
        create = next(r for r in self.h.fake.requests if r["method"] == "CreateConversation")
        text = create["body"]["prompt"][0]["text"]
        self.assertIn("- User: 照图1建一张木桌\n  You replied: 已建好木桌。", text)
        self.assertTrue(text.rstrip().endswith("加一个抽屉"))


class FollowUpTest(unittest.TestCase):
    def setUp(self):
        self.h = ChatHarness()
        self.assertTrue(self.h.first_turn().ok)
        self.h.events.clear()

    def tearDown(self):
        self.h.close()

    def test_follow_up_uses_send_message_and_ignores_the_previous_reply(self):
        def respond(text):
            now = self.h.tick
            self.h.script(now, [(2, 4, {"type": "SYSTEM_MESSAGE", "content": "[Message] sender=system ..."}),
                                (3, 5, {"tool_calls": [mcp("set_parameters", target="桌腿")]}),
                                (4, 6, {"content": "桌腿已改细。"})])

        self.h.on_send = respond
        start = self.h.tick
        result = self.h.turn("桌腿改细一点")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.reply, "桌腿已改细。")
        self.assertGreaterEqual(self.h.tick, start + 4)
        args, env = self.h.sent[0]
        self.assertEqual(args[:4], [AGENTAPI, "agentapi", "send-message", self.h.fake.conversation_id])
        self.assertTrue(args[4].startswith(modeling.FOLLOW_HEADER))
        self.assertIn("桌腿改细一点", args[4])
        self.assertEqual(env["ANTIGRAVITY_LS_ADDRESS"], "127.0.0.1:%d" % self.h.fake.port)
        self.assertEqual(env["ANTIGRAVITY_CSRF_TOKEN"], TOKEN)
        self.assertEqual(self.h.fake.created, [self.h.fake.conversation_id])

    def test_follow_up_without_any_response(self):
        result = self.h.turn("还在吗")
        self.assertFalse(result.ok)
        self.assertIn("没有响应", result.error)
        self.assertLess(self.h.clock, 100)

    def test_failed_follow_up_starts_a_recovery_conversation(self):
        self.h.send_rc = 1
        self.h.fake.create_ids = ["conv-0002"]
        self.h.script(self.h.tick, [(1, 1, {"content": "已在新对话里加好椅子。"})], cid="conv-0002")
        result = self.h.turn("再加一把椅子")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.h.chat.conversation_id, "conv-0002")
        recovery = [r for r in self.h.fake.requests if r["method"] == "CreateConversation"][-1]
        text = recovery["body"]["prompt"][0]["text"]
        self.assertIn("建一张木桌", text)
        self.assertIn("已建好木桌。", text)
        self.assertTrue(text.rstrip().endswith("再加一把椅子"))
        self.assertTrue(any(kind == "warn" and "追加消息失败" in value for kind, value in self.h.events))

    def test_changing_the_model_continues_in_a_new_conversation_on_that_model(self):
        self.h.fake.create_ids = ["conv-0002"]
        self.h.script(self.h.tick, [(1, 1, {"content": "已换模型继续。"})], cid="conv-0002")
        result = self.h.turn("再加一把椅子", model="gemini-4-hydrogen-medium")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.h.sent, [])
        self.assertEqual(self.h.chat.conversation_id, "conv-0002")
        self.assertEqual(self.h.chat.model, "gemini-4-hydrogen-medium")
        create = [r for r in self.h.fake.requests if r["method"] == "CreateConversation"][-1]
        self.assertEqual(create["body"]["model"], "gemini-4-hydrogen-medium")
        text = create["body"]["prompt"][0]["text"]
        self.assertIn("已建好木桌。", text)
        self.assertTrue(text.rstrip().endswith("再加一把椅子"))
        self.assertTrue(any(kind == "info" and "新对话" in value for kind, value in self.h.events))

    def test_close_archives_and_forgets_the_conversation(self):
        cid = self.h.chat.conversation_id
        self.h.chat.close(archive=True)
        self.assertIsNone(self.h.chat.conversation_id)
        self.assertEqual(self.h.chat.history, [])
        archived = [r for r in self.h.fake.requests if r["method"] == "UpdateConversation"]
        self.assertEqual(archived[-1]["body"], {"conversationId": cid, "annotations": {"archived": True}})


class ReferenceResendTest(unittest.TestCase):
    """Follow-ups number every reference, marking the ones this conversation has already seen."""

    def setUp(self):
        self.h = ChatHarness()
        self.concept = os.path.join(self.h.home, "concept.jpg")
        self.view = os.path.join(self.h.home, "view.png")

    def tearDown(self):
        self.h.close()

    def references_in(self, text):
        return [(path, seen) for _number, path, seen in listed_references(text)]

    def reply_to_follow_ups(self):
        def respond(text):
            if text != agent_chat.STOP_TEXT:
                index = self.h.chat._reader.last_index + 1
                self.h.script(self.h.tick, [(1, index, {"content": "好的。"})])

        self.h.on_send = respond

    def test_follow_ups_mark_the_references_already_seen(self):
        self.h.busy = (0, 3)
        self.h.script(0, [(2, 1, {"content": "已建好。"})], busy=False)
        self.assertTrue(self.h.turn("照图建模", [self.concept]).ok)
        create = next(r for r in self.h.fake.requests if r["method"] == "CreateConversation")
        self.assertEqual(self.references_in(create["body"]["prompt"][0]["text"]), [(self.concept, False)])
        self.assertEqual(self.h.chat.unsent([self.concept, self.view]), [self.view])

        self.reply_to_follow_ups()
        self.assertTrue(self.h.turn("对比两张图修改", [self.concept, self.view]).ok)
        self.assertEqual(self.references_in(self.h.sent[-1][0][-1]), [(self.concept, True), (self.view, False)])
        self.assertTrue(self.h.turn("桌腿改细", [self.concept, self.view]).ok)
        self.assertEqual(self.references_in(self.h.sent[-1][0][-1]), [(self.concept, True), (self.view, True)])
        self.assertEqual(self.h.chat.unsent([self.concept, self.view]), [])

    def test_recovery_conversation_sends_all_references_again(self):
        self.h.busy = (0, 3)
        self.h.script(0, [(2, 1, {"content": "已建好。"})], busy=False)
        self.assertTrue(self.h.turn("照图建模", [self.concept]).ok)
        self.h.send_rc = 1
        self.h.fake.create_ids = ["conv-0002"]
        self.h.script(self.h.tick, [(1, 1, {"content": "已继续。"})], cid="conv-0002")
        self.assertTrue(self.h.turn("继续", [self.concept, self.view]).ok)
        recovery = [r for r in self.h.fake.requests if r["method"] == "CreateConversation"][-1]
        self.assertEqual(self.references_in(recovery["body"]["prompt"][0]["text"]),
                         [(self.concept, False), (self.view, False)])

    def test_new_chat_starts_with_nothing_sent(self):
        self.assertEqual(agent_chat.ModelingChat(home=self.h.home).unsent([self.concept]), [self.concept])


if __name__ == "__main__":
    unittest.main()
