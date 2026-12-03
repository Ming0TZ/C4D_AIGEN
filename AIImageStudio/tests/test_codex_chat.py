import os
import sys
import threading
import unittest
from unittest import mock

from imgstudio import codex_chat
from tests import fake_codex
from tests.test_codex_engine import COMPLETED, FAKE, THREAD, Harness, said, started

CONFIG = ('[mcp_servers.blender]\ncommand = \'C:\\x\\mcp-for-blender.exe\'\n\n'
          '[mcp_servers.cinema4d]\nurl = "http://127.0.0.1:5556/mcp"\n\n'
          '[plugins."computer-use@openai-bundled"]\nenabled = true\n')
OTHER = "dddddddd-0000-7000-8000-000000000004"


def tool_call(tool, status="completed", **arguments):
    item = {"id": "item_5", "type": "mcp_tool_call", "server": "cinema4d", "tool": tool, "arguments": arguments,
            "status": status}
    return {"event": {"type": "item.completed", "item": item}}


class ChatHarness(Harness):
    def __init__(self, config=CONFIG):
        super().__init__()
        with open(os.path.join(self.codex_home, "config.toml"), "w", encoding="utf-8") as f:
            f.write(config)
        self.events = []
        self.chat = codex_chat.CodexModelingChat(command=[sys.executable, FAKE], codex_home=self.codex_home,
                                                 work_dir=os.path.join(self.tmp.name, "AIImageStudio", "codex_work"))

    def turn(self, text="建一张木桌", refs=(), model="gpt-6.2-sol:medium", timeout=60.0):
        return self.chat.run_turn(text, list(refs), model, timeout, lambda kind, value: self.events.append((kind, value)),
                                  self.cancel)

    def reference(self, name):
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as f:
            f.write(fake_codex.tiny_png())
        return path


class FirstTurnTest(unittest.TestCase):
    def setUp(self):
        self.h = ChatHarness()

    def tearDown(self):
        self.h.close()

    def test_a_first_turn_starts_a_new_codex_session_and_returns_the_reply(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), tool_call("create_entity", type="cube"),
                                                     said("已建好木桌。"), COMPLETED]})
        result = self.h.turn()
        self.assertTrue(result.ok, result.error)
        self.assertEqual((result.reply, result.conversation_id), ("已建好木桌。", THREAD))
        self.assertEqual(self.h.chat.conversation_id, THREAD)
        argv = self.h.exec_calls()[0]["argv"]
        self.assertEqual(argv[0], "exec")
        self.assertNotIn("resume", argv)

    def test_the_first_message_carries_the_rules_the_request_and_the_numbered_references(self):
        first, second = self.h.reference("正面.png"), self.h.reference("侧面.png")
        self.h.runs({"thread_id": THREAD, "steps": [started(), said("好。"), COMPLETED]})
        self.h.turn("照图1建模，颜色参考图2", refs=[first, second])
        call = self.h.exec_calls()[0]
        self.assertIn("[Cinema 4D plugin", call["stdin"])
        self.assertIn("照图1建模，颜色参考图2", call["stdin"])
        self.assertIn("图1: " + first, call["stdin"])
        self.assertIn("图2: " + second, call["stdin"])
        self.assertNotIn("read_file", call["stdin"])
        attached = [value for flag, value in zip(call["argv"], call["argv"][1:]) if flag == "-i"]
        self.assertEqual(attached, [first, second])

    def test_only_the_cinema4d_mcp_server_stays_on(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), COMPLETED]})
        self.h.turn()
        argv = self.h.exec_calls()[0]["argv"]
        overrides = {value for flag, value in zip(argv, argv[1:]) if flag == "-c"}
        self.assertIn("mcp_servers.blender.enabled=false", overrides)
        self.assertIn('plugins."computer-use@openai-bundled".enabled=false', overrides)
        self.assertNotIn("mcp_servers.cinema4d.enabled=false", overrides)

    def test_the_cinema4d_tools_run_without_asking_for_approval(self):
        # With approval_policy "never", Codex refused every cinema4d tool that changes the scene until this was set.
        self.h.runs({"thread_id": THREAD, "steps": [started(), COMPLETED]})
        self.h.turn()
        argv = self.h.exec_calls()[0]["argv"]
        overrides = {value for flag, value in zip(argv, argv[1:]) if flag == "-c"}
        self.assertIn('mcp_servers.cinema4d.default_tools_approval_mode="approve"', overrides)
        self.assertIn('sandbox_mode="read-only"', overrides)

    def test_the_model_codex_actually_used_comes_back(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), {"rollout": {"model": "gpt-6.2-astra", "effort": "high"}},
                                                     said("好。"), COMPLETED]})
        result = self.h.turn(model="gpt-6.2-sol:medium")
        self.assertEqual(result.model, "gpt-6.2-astra:high")


class FollowUpTest(unittest.TestCase):
    def setUp(self):
        self.h = ChatHarness()

    def tearDown(self):
        self.h.close()

    def test_a_follow_up_resumes_the_session_and_attaches_only_the_new_references(self):
        old, new = self.h.reference("正面.png"), self.h.reference("细节.png")
        self.h.runs({"thread_id": THREAD, "steps": [started(), said("建好了。"), COMPLETED]},
                    {"thread_id": THREAD, "steps": [started(), said("改好了。"), COMPLETED]})
        self.h.turn("照图1建模", refs=[old])
        result = self.h.turn("把桌腿改细", refs=[old, new])
        self.assertEqual((result.reply, result.conversation_id), ("改好了。", THREAD))
        call = self.h.exec_calls()[1]
        self.assertEqual(call["argv"][:3], ["exec", "resume", THREAD])
        attached = [value for flag, value in zip(call["argv"], call["argv"][1:]) if flag == "-i"]
        self.assertEqual(attached, [new])
        self.assertIn("把桌腿改细", call["stdin"])
        self.assertIn("图1: %s (already shown earlier in this conversation)" % old, call["stdin"])
        self.assertIn("Attached to this message, in this order: 图2", call["stdin"])

    def test_changing_the_model_starts_a_new_session_that_knows_what_was_done(self):
        ref = self.h.reference("正面.png")
        self.h.runs({"thread_id": THREAD, "steps": [started(), said("已建好木桌。"), COMPLETED]},
                    {"thread_id": OTHER, "steps": [started(OTHER), said("已加上抽屉。"), COMPLETED]})
        self.h.turn("照图1建一张木桌", refs=[ref])
        self.h.events.clear()
        result = self.h.turn("加一个抽屉", refs=[ref], model="gpt-6.2-astra:high")
        self.assertEqual((result.ok, result.conversation_id), (True, OTHER))
        self.assertEqual(self.h.events[0], ("info", "模型已换成 GPT-6.2-Astra（High），开一个新的 Codex 会话接着做"
                                                    "（已经建好的内容都在场景里）"))
        call = self.h.exec_calls()[1]
        self.assertNotIn("resume", call["argv"])
        attached = [value for flag, value in zip(call["argv"], call["argv"][1:]) if flag == "-i"]
        self.assertEqual(attached, [ref])
        self.assertIn("[Cinema 4D plugin", call["stdin"])
        self.assertIn("- User: 照图1建一张木桌\n  You replied: 已建好木桌。", call["stdin"])
        self.assertIn("加一个抽屉", call["stdin"])

    def test_a_session_that_cannot_be_resumed_is_replaced_by_a_new_one_that_knows_what_was_done(self):
        ref = self.h.reference("正面.png")
        self.h.runs({"thread_id": THREAD, "steps": [started(), said("已建好木桌。"), COMPLETED]},
                    {"steps": [{"stderr": "Error: no rollout found for thread id " + THREAD}], "exit": 1},
                    {"thread_id": OTHER, "steps": [started(OTHER), said("已加上抽屉。"), COMPLETED]},
                    {"thread_id": OTHER, "steps": [started(OTHER), said("已加上椅子。"), COMPLETED]})
        self.h.turn("照图1建一张木桌", refs=[ref])
        self.h.events.clear()
        result = self.h.turn("加一个抽屉", refs=[ref])
        self.assertTrue(result.ok, result.error)
        self.assertEqual((result.reply, result.conversation_id), ("已加上抽屉。", OTHER))
        self.assertEqual(self.h.events[0], ("warn", "接不上之前的 Codex 会话（Error: no rollout found for thread id %s），"
                                                    "开一个新会话接着做（已经建好的内容都在场景里）" % THREAD))
        resume, retry = self.h.exec_calls()[1:]
        self.assertEqual(resume["argv"][:3], ["exec", "resume", THREAD])
        self.assertNotIn("resume", retry["argv"])
        attached = [value for flag, value in zip(retry["argv"], retry["argv"][1:]) if flag == "-i"]
        self.assertEqual(attached, [ref])
        self.assertIn("- User: 照图1建一张木桌\n  You replied: 已建好木桌。", retry["stdin"])
        self.assertIn("加一个抽屉", retry["stdin"])
        self.assertTrue(self.h.turn("再加一把椅子", refs=[ref]).ok)
        self.assertEqual(self.h.exec_calls()[3]["argv"][:3], ["exec", "resume", OTHER])

    def test_when_a_new_session_cannot_start_either_the_turn_fails_after_one_retry(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), said("已建好木桌。"), COMPLETED]},
                    {"steps": [{"stderr": "Error: no rollout found"}], "exit": 1},
                    {"steps": [{"stderr": "Error: config.toml is invalid"}], "exit": 1})
        self.h.turn("建一张木桌")
        result = self.h.turn("加一个抽屉")
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "Codex 没能开始：Error: config.toml is invalid")
        self.assertEqual(len(self.h.exec_calls()), 3)

    def test_when_codex_cannot_start_at_all_the_old_session_is_kept_and_tried_again_next_time(self):
        ref = self.h.reference("正面.png")
        self.h.runs({"thread_id": THREAD, "steps": [started(), said("已建好木桌。"), COMPLETED]},
                    {"steps": [{"stderr": "Error: config.toml is invalid"}], "exit": 1},
                    {"steps": [{"stderr": "Error: config.toml is invalid"}], "exit": 1},
                    {"thread_id": THREAD, "steps": [started(), said("已加上抽屉。"), COMPLETED]})
        self.h.turn("照图1建一张木桌", refs=[ref])
        self.assertFalse(self.h.turn("加一个抽屉", refs=[ref]).ok)
        self.assertEqual(self.h.chat.conversation_id, THREAD)
        result = self.h.turn("加一个抽屉", refs=[ref])
        self.assertEqual((result.ok, result.reply), (True, "已加上抽屉。"))
        again = self.h.exec_calls()[3]
        self.assertEqual(again["argv"][:3], ["exec", "resume", THREAD])
        self.assertNotIn("-i", again["argv"])

    def test_a_reference_of_a_turn_stopped_before_codex_took_it_is_sent_the_next_time(self):
        old, new = self.h.reference("正面.png"), self.h.reference("细节.png")
        self.h.runs({"thread_id": THREAD, "steps": [started(), said("建好了。"), COMPLETED]},
                    {"steps": [{"sleep": 8}]},
                    {"thread_id": THREAD, "steps": [started(), said("改好了。"), COMPLETED]})
        self.h.turn("照图1建模", refs=[old])
        threading.Timer(1.0, self.h.cancel.set).start()
        stopped = self.h.turn("按图2把桌腿改细", refs=[old, new])
        self.assertTrue(stopped.ok and stopped.stopped, stopped)
        self.assertEqual(self.h.chat.history, [("照图1建模", "建好了。")])
        self.h.cancel.clear()
        result = self.h.turn("按图2把桌腿改细", refs=[old, new])
        self.assertEqual(result.reply, "改好了。")
        call = self.h.exec_calls()[2]
        self.assertEqual(call["argv"][:3], ["exec", "resume", THREAD])
        attached = [value for flag, value in zip(call["argv"], call["argv"][1:]) if flag == "-i"]
        self.assertEqual(attached, [new])
        self.assertIn("图2: %s\n" % new, call["stdin"] + "\n")


class ProgressTest(unittest.TestCase):
    def setUp(self):
        self.h = ChatHarness()

    def tearDown(self):
        self.h.close()

    def test_each_cinema4d_tool_and_everything_codex_says_reaches_the_log(self):
        self.h.runs({"thread_id": THREAD, "steps": [
            started(), tool_call("create_entity", kind="object", type="cube", name="桌面"),
            said("已建好**桌面**，接着做桌腿。"), tool_call("set_params", name="桌腿"), said("全部建好。"), COMPLETED]})
        result = self.h.turn()
        self.assertEqual(result.tool_calls, 2)
        self.assertEqual(self.h.events, [("tool", "create_entity  kind=object, type=cube, name=桌面"),
                                         ("say", "已建好桌面，接着做桌腿。"), ("tool", "set_params  name=桌腿"),
                                         ("say", "全部建好。")])

    def test_failed_tools_and_actions_outside_the_rules_are_flagged(self):
        failed = tool_call("create_entity", status="failed", type="cub")
        failed["event"]["item"]["error"] = {"message": "unknown type 'cub'"}
        command = {"event": {"type": "item.completed", "item": {
            "id": "item_7", "type": "command_execution", "command": "Get-ChildItem C:\\", "status": "completed"}}}
        edit = {"event": {"type": "item.completed", "item": {"id": "item_8", "type": "file_change", "status": "failed",
                                                             "changes": [{"path": "C:\\a.txt", "kind": "add"}]}}}
        other = tool_call("get_scene")
        other["event"]["item"]["server"] = "blender"
        self.h.runs({"thread_id": THREAD, "steps": [started(), failed, command, edit, other, COMPLETED]})
        self.h.turn()
        self.assertEqual(self.h.events, [
            ("tool", "create_entity  type=cub"), ("error", "create_entity 失败：unknown type 'cub'"),
            ("warn", "Codex 运行了命令（不在允许范围内）：Get-ChildItem C:\\"),
            ("warn", "Codex 试图修改文件（不在允许范围内）：C:\\a.txt"),
            ("warn", "Codex 调用了 blender 服务的 get_scene（不在允许范围内）")])

    def test_a_tool_that_reports_its_own_error_shows_that_error(self):
        failed = tool_call("create_entity", status="failed", type="Ocube")
        failed["event"]["item"]["result"] = {"content": [
            {"type": "text", "text": "ValueError: parameter '1102' (分段 X) takes 1..1000; got 0.45. Nothing was written"}]}
        self.h.runs({"thread_id": THREAD, "steps": [started(), failed, COMPLETED]})
        self.h.turn()
        self.assertEqual(self.h.events[-1], ("error", "create_entity 失败：ValueError: parameter '1102' (分段 X) takes "
                                                      "1..1000; got 0.45. Nothing was written"))


class StopTest(unittest.TestCase):
    def setUp(self):
        self.h = ChatHarness()

    def tearDown(self):
        self.h.close()

    def test_stop_ends_codex_and_keeps_the_session_to_continue_later(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), tool_call("create_entity", type="cube"),
                                                     {"child": 30}, {"sleep": 8}]})
        threading.Timer(1.5, self.h.cancel.set).start()
        result = self.h.turn()
        self.assertTrue(result.ok and result.stopped, result)
        self.assertEqual(self.h.events[-1], ("info", "已停止 Codex"))
        self.assertEqual(self.h.still_running(), [])
        self.assertEqual(self.h.chat.conversation_id, THREAD)

    def test_a_turn_past_the_time_limit_ends_codex_and_says_so(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), {"child": 30}, {"sleep": 8}]})
        result = self.h.turn(timeout=1.0)
        self.assertTrue(result.ok and result.timed_out and not result.stopped, result)
        self.assertEqual(self.h.events[-1], ("warn", "本轮超过 1 秒，已结束 Codex"))
        self.assertEqual(self.h.still_running(), [])


class CloseTest(unittest.TestCase):
    def setUp(self):
        self.h = ChatHarness()

    def tearDown(self):
        self.h.close()

    def test_closing_forgets_the_session_and_archives_it_only_when_asked(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), said("好。"), COMPLETED]},
                    {"thread_id": OTHER, "steps": [started(OTHER), said("好。"), COMPLETED]})
        self.h.turn("建一张木桌")
        self.h.chat.close(archive=True)
        self.h.turn("建一把椅子")
        self.h.chat.close(archive=False)
        self.assertIsNone(self.h.chat.conversation_id)
        archived = [c["argv"] for c in self.h.calls() if c.get("argv", [None])[0] == "archive"]
        self.assertEqual(archived, [["archive", THREAD]])
        second = self.h.exec_calls()[1]
        self.assertNotIn("resume", second["argv"])
        self.assertNotIn("Earlier in this session", second["stdin"])

    def test_a_new_chat_given_earlier_work_starts_with_it(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), said("已加上抽屉。"), COMPLETED]})
        self.h.chat.history = [("建一张木桌", "已建好木桌。")]
        self.h.turn("加一个抽屉")
        stdin = self.h.exec_calls()[0]["stdin"]
        self.assertIn("- User: 建一张木桌\n  You replied: 已建好木桌。", stdin)
        self.assertIn("加一个抽屉", stdin)


class FailureTest(unittest.TestCase):
    def setUp(self):
        self.h = ChatHarness()

    def tearDown(self):
        self.h.close()

    def test_a_failed_turn_reports_what_codex_said(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), {"event": {"type": "turn.failed", "error": {
            "message": "You've hit your usage limit."}}}]})
        result = self.h.turn()
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "Codex 报错：You've hit your usage limit.")

    def test_codex_quitting_at_once_reports_what_it_printed(self):
        self.h.runs({"steps": [{"stderr": "error: unexpected argument '-C' found"}], "exit": 2})
        result = self.h.turn()
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "Codex 没能开始：error: unexpected argument '-C' found")

    def test_codex_quitting_in_the_middle_of_a_turn_is_a_failure(self):
        self.h.runs({"thread_id": THREAD, "steps": [started(), tool_call("create_entity", type="cube"),
                                                     {"stderr": "thread 'main' panicked at core/src/codex.rs"}],
                     "exit": 101})
        result = self.h.turn()
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "Codex 中途退出：thread 'main' panicked at core/src/codex.rs")

    def test_an_error_codex_reports_reaches_the_log_and_explains_the_failure(self):
        error = {"event": {"type": "error", "message": "stream disconnected before completion"}}
        self.h.runs({"thread_id": THREAD, "steps": [started(), tool_call("create_entity", type="cube"), error,
                                                     {"stderr": "2026-12-01T01:00:00Z WARN codex_core: retrying"}],
                     "exit": 1})
        result = self.h.turn()
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "Codex 中途退出：stream disconnected before completion")
        self.assertIn(("warn", "Codex：stream disconnected before completion"), self.h.events)

    def test_without_codex_installed_the_turn_says_so(self):
        chat = codex_chat.CodexModelingChat(codex_home=self.h.codex_home, local_appdata=self.h.tmp.name,
                                            work_dir=os.path.join(self.h.tmp.name, "codex_work"))
        result = chat.run_turn("建一张木桌", [], "gpt-6.2-sol:medium", 60.0, lambda kind, text: None, self.h.cancel)
        self.assertEqual((result.ok, result.error), (False, "找不到 Codex，请先安装 Codex 桌面版"))

    def test_without_the_cinema4d_mcp_in_codex_the_turn_says_how_to_add_it(self):
        h = ChatHarness(config='[mcp_servers.blender]\ncommand = \'C:\\x\\mcp-for-blender.exe\'\n')
        self.addCleanup(h.close)
        result = h.turn()
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "Codex 里没有配置 cinema4d 的 MCP，没法操作 C4D。请在 Codex 的设置里添加 MCP 服务器"
                                       " cinema4d（和 Antigravity 用的是同一个），再试一次")
        self.assertEqual(h.exec_calls(), [])


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.h = ChatHarness()

    def tearDown(self):
        self.h.close()

    def test_ready_when_codex_is_logged_in_and_has_the_cinema4d_mcp(self):
        status = self.h.chat.check()
        self.assertTrue(status.ok, status.message)

    def test_not_ready_when_codex_is_not_logged_in(self):
        self.h.script_data["logged_in"] = False
        self.h.save_script()
        status = self.h.chat.check()
        self.assertEqual((status.ok, status.message), (False, "Codex 没有登录，请先在 Codex 里登录"))

    def test_not_ready_without_the_cinema4d_mcp(self):
        h = ChatHarness(config='[mcp_servers.blender]\ncommand = \'C:\\x\\mcp-for-blender.exe\'\n')
        self.addCleanup(h.close)
        status = h.chat.check()
        self.assertFalse(status.ok)
        self.assertTrue(status.message.startswith("Codex 里没有配置 cinema4d 的 MCP"), status.message)

    def test_codex_keeps_its_data_where_the_codex_home_variable_says(self):
        with mock.patch.dict(os.environ, {"CODEX_HOME": self.h.codex_home}):
            chat = codex_chat.CodexModelingChat(command=[sys.executable, FAKE],
                                                work_dir=os.path.join(self.h.tmp.name, "codex_work"))
        self.assertTrue(chat.check().ok)
        self.assertEqual({c["codex_home"] for c in self.h.calls()}, {self.h.codex_home})


if __name__ == "__main__":
    unittest.main()
