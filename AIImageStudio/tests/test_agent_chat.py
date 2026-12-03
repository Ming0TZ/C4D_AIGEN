import json
import os
import re
import tempfile
import unittest
from unittest import mock

from imgstudio import agent_chat, modeling

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "transcript_sample.jsonl")


def load_fixture():
    with open(FIXTURE, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def kinds(events):
    return [(e.kind, e.text) for e in events]


def call(name, **args):
    return {"name": name, "args": {k: json.dumps(v, ensure_ascii=False) for k, v in args.items()}}


def mcp(tool, server="cinema4d", **arguments):
    return {"name": "call_mcp_tool", "args": {"Arguments": json.dumps(arguments, ensure_ascii=False),
                                              "ServerName": json.dumps(server), "ToolName": json.dumps(tool)}}


class DescribeRealStepsTest(unittest.TestCase):
    def setUp(self):
        self.steps = load_fixture()

    def test_tool_descriptor_reads_are_hidden(self):
        self.assertEqual(agent_chat.describe_step(self.steps[0]), [])

    def test_mcp_calls_show_tool_and_arguments(self):
        self.assertEqual(kinds(agent_chat.describe_step(self.steps[1])), [("tool", "ping")])
        self.assertEqual(kinds(agent_chat.describe_step(self.steps[3])), [("tool", "list_entities  kind=object")])

    def test_successful_results_and_system_messages_are_quiet(self):
        for index in (2, 4, 6, 9):
            self.assertEqual(agent_chat.describe_step(self.steps[index]), [], index)

    def test_final_replies(self):
        self.assertEqual(kinds(agent_chat.describe_step(self.steps[5])),
                         [("reply", "Cinema 4D 版本：Cinema 4D 2026.4.0 (2026400)\n当前文档：未标题 1\n对象数量：1 个（立方体）")])
        self.assertEqual(agent_chat.describe_step(self.steps[7])[0].kind, "reply")

    def test_reading_an_image_is_shown_as_looking_at_the_reference(self):
        self.assertEqual(kinds(agent_chat.describe_step(self.steps[8])), [("tool", "查看参考图 ag_20261130_164820.jpg")])

    def test_subagent(self):
        self.assertEqual(kinds(agent_chat.describe_step(self.steps[11])), [("tool", "启动子代理 image-generator")])


class DescribeSyntheticStepsTest(unittest.TestCase):
    def step(self, calls=(), content=None, kind="PLANNER_RESPONSE"):
        record = {"step_index": 1, "type": kind, "tool_calls": list(calls)}
        if content is not None:
            record["content"] = content
        return record

    def test_narration_with_tool_calls_is_say_not_reply(self):
        events = agent_chat.describe_step(self.step([mcp("create_entity", kind="object", type="cube", name="桌面")],
                                                    content="先建桌面。"))
        self.assertEqual(kinds(events), [("say", "先建桌面。"), ("tool", "create_entity  kind=object, type=cube, name=桌面")])

    def test_rule_breaking_tools_are_warnings(self):
        events = agent_chat.describe_step(self.step([
            call("run_command", CommandLine="dir"),
            mcp("generate_image", server="blender", prompt="x"),
            call("write_to_file", TargetFile="C:\\x.txt"),
        ]))
        self.assertEqual([e.kind for e in events], ["warn", "warn", "warn"])
        self.assertIn("run_command", events[0].text)
        self.assertIn("blender", events[1].text)

    def test_long_arguments_are_shortened(self):
        code = "import c4d\n" + "x = 1\n" * 200
        text = agent_chat.describe_step(self.step([mcp("exec_python", code=code, undo=True)]))[0].text
        self.assertTrue(text.startswith("exec_python  code=import c4d"))
        self.assertLessEqual(len(text), 120)
        self.assertNotIn("\n", text)

    def test_tool_errors_are_flagged(self):
        content = ("Created At: 2026-11-30T17:16:30+08:00\nCompleted At: 2026-11-30T17:16:31+08:00\n"
                   "Traceback (most recent call last):\n  File \"<exec>\", line 3\nValueError: bad handle")
        events = agent_chat.describe_step(self.step(content=content, kind="GENERIC"))
        self.assertEqual([e.kind for e in events], ["error"])
        self.assertIn("ValueError: bad handle", events[0].text)
        self.assertNotIn("Created At", events[0].text)

    def test_other_reads_and_unknown_tools(self):
        events = agent_chat.describe_step(self.step([call("read_file", Path="C:\\proj\\notes.md"), call("wait")]))
        self.assertEqual(kinds(events), [("tool", "读取文件 notes.md"), ("tool", "wait")])

    def test_markdown_in_replies_is_reduced_to_plain_text(self):
        content = "## 结果\n- **立方体**（类型：`立方体`）\n  - **世界位置**：`X: 0.0`，2*3=6"
        events = agent_chat.describe_step(self.step(content=content))
        self.assertEqual(kinds(events), [("reply", "结果\n- 立方体（类型：立方体）\n  - 世界位置：X: 0.0，2*3=6")])


class TranscriptReaderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "logs", "transcript.jsonl")
        self.reader = agent_chat.TranscriptReader(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def append(self, text, mode="a"):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, mode, encoding="utf-8") as f:
            f.write(text)

    def line(self, index, **fields):
        return json.dumps(dict(step_index=index, type="PLANNER_RESPONSE", **fields), ensure_ascii=False) + "\n"

    def test_missing_file(self):
        self.assertEqual(self.reader.read_new(), [])

    def test_incremental_reads_and_partial_lines(self):
        self.append(self.line(0) + self.line(1))
        self.assertEqual([s["step_index"] for s in self.reader.read_new()], [0, 1])
        self.assertEqual(self.reader.read_new(), [])
        text = self.line(2, content="中文回复")
        self.append(text[:15])
        self.assertEqual(self.reader.read_new(), [])
        self.append(text[15:] + "not json\n")
        steps = self.reader.read_new()
        self.assertEqual([s["step_index"] for s in steps], [2])
        self.assertEqual(steps[0]["content"], "中文回复")
        self.assertEqual(self.reader.last_index, 2)

    def test_rewritten_file_only_yields_new_steps(self):
        self.append(self.line(0) + self.line(1) + self.line(2))
        self.reader.read_new()
        self.append(self.line(2) + self.line(3), mode="w")
        self.assertEqual([s["step_index"] for s in self.reader.read_new()], [3])


def listed_references(text):
    """[(number, path, already_shown)] from the numbered reference list in a message."""
    found = []
    for line in text.splitlines():
        match = re.match(r"^图(\d+): (.+?)( \(already shown earlier in this conversation\))?$", line)
        if match:
            found.append((int(match.group(1)), match.group(2), bool(match.group(3))))
    return found


class MessagesTest(unittest.TestCase):
    refs = ["C:\\Users\\demo\\Documents\\AIImageStudio\\refs\\ref_1.png"]

    def test_first_message(self):
        text = agent_chat.build_first_message("建一张木桌", self.refs)
        self.assertTrue(text.startswith(agent_chat.RULES.splitlines()[0]))
        self.assertIn("Use only the cinema4d MCP tools", text)
        self.assertIn("When modeling from a reference image", text)
        self.assertIn("User request:\n建一张木桌", text)
        self.assertEqual(listed_references(text), [(1, self.refs[0], False)])

    def test_follow_up_and_no_references(self):
        text = agent_chat.build_follow_up("  桌腿改细一点 \n", [])
        self.assertTrue(text.startswith(modeling.FOLLOW_HEADER))
        self.assertIn("桌腿改细一点", text)
        self.assertNotIn("Reference images", text)

    def test_follow_up_numbers_every_reference_and_marks_the_ones_already_shown(self):
        front, side = "C:\\refs\\front.png", "C:\\refs\\side.png"
        text = agent_chat.build_follow_up("按图2把车身加长", [front, side], seen={os.path.abspath(front)})
        self.assertEqual(listed_references(text), [(1, front, True), (2, side, False)])

    def test_recovery_message_carries_recent_history(self):
        history = [("指令%d" % i, "回复%d" % i) for i in range(5)]
        text = agent_chat.build_recovery_message("继续加椅子", [], history)
        self.assertIn("Use only the cinema4d MCP tools", text)
        self.assertNotIn("指令1", text)
        for i in (2, 3, 4):
            self.assertIn("指令%d" % i, text)
            self.assertIn("回复%d" % i, text)
        self.assertTrue(text.rstrip().endswith("继续加椅子"))

    def test_recovery_message_without_earlier_turns_reads_like_a_first_message(self):
        # A conversation that was opened but never finished a turn leaves an empty history.
        self.assertEqual(agent_chat.build_recovery_message("建一张木桌", [], []),
                         agent_chat.build_first_message("建一张木桌", []))


class FindAgentapiTest(unittest.TestCase):
    def test_reads_the_launcher_and_falls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = os.path.join(tmp, "ls", "language_server.exe")
            os.makedirs(os.path.dirname(exe))
            open(exe, "wb").close()
            bin_dir = os.path.join(tmp, "bin")
            os.makedirs(bin_dir)
            with open(os.path.join(bin_dir, "agentapi.bat"), "w") as f:
                f.write('@echo off\n"%s" agentapi %%*\n' % exe)
            self.assertEqual(agent_chat.find_agentapi(bin_dir), exe)

            os.remove(os.path.join(bin_dir, "agentapi.bat"))
            fallback = os.path.join(tmp, "Programs", "antigravity", "resources", "bin", "language_server.exe")
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
                self.assertIsNone(agent_chat.find_agentapi(bin_dir))
                os.makedirs(os.path.dirname(fallback))
                open(fallback, "wb").close()
                self.assertEqual(agent_chat.find_agentapi(bin_dir), fallback)


if __name__ == "__main__":
    unittest.main()
