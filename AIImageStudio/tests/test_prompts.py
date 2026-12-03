import json
import os
import re
import tempfile
import time
import unittest

from imgstudio import prompts


def agent_lines(text):
    return dict(line.split(": ", 1) for line in text.splitlines() if re.match(r"^(Prompt|ImageName|AspectRatio|ImagePaths): ", line))


class ClosestRatioTest(unittest.TestCase):
    def test_common_sizes(self):
        cases = {
            (1280, 720): "16:9",
            (1374, 774): "16:9",
            (1000, 1000): "1:1",
            (720, 1280): "9:16",
            (1200, 1000): "4:3",
            (1500, 1000): "3:2",
            (800, 1000): "3:4",
        }
        for (w, h), expected in cases.items():
            self.assertEqual(prompts.closest_ratio(w, h), expected, (w, h))

    def test_invalid_size_falls_back_to_square(self):
        self.assertEqual(prompts.closest_ratio(0, 720), "1:1")

    def test_respects_the_supported_list(self):
        self.assertEqual(prompts.closest_ratio(1280, 720, ("1:1", "4:3")), "4:3")

    def test_the_crop_hint_says_which_strips_go_and_how_much(self):
        hint = prompts.crop_hint("16:9", "21:9")
        self.assertIn("cut to 21:9", hint)
        self.assertIn("the top and the bottom (about 12% of the height each)", hint)
        self.assertIn("the left and the right (about 17% of the width each)", prompts.crop_hint("3:2", "1:1"))

    def test_ultra_wide_sizes_are_21_to_9(self):
        for size in ((2560, 1080), (3440, 1440), (2100, 900)):
            self.assertEqual(prompts.closest_ratio(*size), "21:9", size)
        # Twice as wide as high is still nearer to 16:9.
        self.assertEqual(prompts.closest_ratio(2000, 1000), "16:9")


class ImagePromptTest(unittest.TestCase):
    def test_a_single_locked_reference_keeps_its_layout(self):
        text = prompts.build_image_prompt("奔驰内饰，超写实渲染", ref_count=1, lock=True)
        self.assertTrue(text.startswith(prompts.LOCK_TEXT))
        self.assertIn("奔驰内饰，超写实渲染", text)
        self.assertNotIn(prompts.REFERENCE_TEXT, text)

    def test_a_single_unlocked_reference_is_visual_reference(self):
        text = prompts.build_image_prompt("奔驰内饰", ref_count=1, lock=False)
        self.assertIn(prompts.REFERENCE_TEXT, text)
        self.assertNotIn(prompts.LOCK_TEXT, text)

    def test_no_reference_sentences_without_references(self):
        text = prompts.build_image_prompt("奔驰内饰", ref_count=0, lock=True)
        self.assertNotIn(prompts.LOCK_TEXT, text)
        self.assertNotIn(prompts.REFERENCE_TEXT, text)
        self.assertNotIn("图1", text)

    def test_several_references_are_numbered_and_only_图1_is_locked(self):
        text = prompts.build_image_prompt("用图2的材质，把图3的杯子放到桌上", ref_count=3, lock=True)
        self.assertIn("3 reference images", text)
        self.assertIn("图1, 图2 and 图3", text)
        self.assertIn("Use 图1 as the exact 3D layout", text)
        self.assertIn("Use 图2 and 图3 as the request describes", text)
        self.assertNotIn("do not add", text)
        self.assertLess(text.index("图1 as the exact"), text.index("用图2的材质"))

    def test_several_unlocked_references_are_combined(self):
        text = prompts.build_image_prompt("", ref_count=2, lock=False)
        self.assertIn("图1 and 图2", text)
        self.assertIn(prompts.MULTI_FREE_TEXT, text)
        self.assertNotIn("exact 3D layout", text)

    def test_template_user_text_negative_order(self):
        text = prompts.build_image_prompt("用户文字", template_text="模板文字", negative="人物, 文字")
        self.assertLess(text.index("模板文字"), text.index("用户文字"))
        self.assertLess(text.index("用户文字"), text.index("Do not include: 人物, 文字"))

    def test_result_is_a_single_line(self):
        text = prompts.build_image_prompt("第一行\r\n第二行\n第三行", template_text="模板\n文字")
        self.assertNotIn("\n", text)
        self.assertIn("第一行 第二行 第三行", text)


class AgentPromptTest(unittest.TestCase):
    def test_reference_paths_are_a_json_array_with_escaped_backslashes(self):
        refs = ["C:\\Users\\demo\\Documents\\AIImageStudio\\refs\\ref_1.png", "D:\\参考\\b.png"]
        text = prompts.build_agent_prompt("a prompt", "c4d_gen_101010", "16:9", refs)
        lines = agent_lines(text)
        self.assertIn("\\\\Users\\\\", lines["ImagePaths"])
        self.assertEqual(json.loads(lines["ImagePaths"]), refs)

    def test_no_image_paths_line_without_references(self):
        text = prompts.build_agent_prompt("a prompt", "c4d_gen_101010", "1:1", [])
        self.assertNotIn("ImagePaths", agent_lines(text))
        self.assertNotIn("\nImagePaths:", text)

    def test_always_contains_arguments_and_mcp_ban(self):
        text = prompts.build_agent_prompt("一个提示词", "c4d_gen_101010", "16:9", [])
        lines = agent_lines(text)
        self.assertIn("Do NOT use any MCP server tools", text)
        self.assertEqual(lines["Prompt"], "一个提示词")
        self.assertEqual(lines["ImageName"], "c4d_gen_101010")
        self.assertEqual(lines["AspectRatio"], "16:9")


class TemplatesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "templates.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_file_is_created_with_defaults(self):
        self.assertEqual(prompts.load_templates(self.path), prompts.DEFAULT_TEMPLATES)
        self.assertTrue(os.path.exists(self.path))

    def test_user_templates_are_loaded(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump([["自由描述", ""], ["我的模板", "黄昏光线"]], f, ensure_ascii=False)
        self.assertEqual(prompts.load_templates(self.path), [["自由描述", ""], ["我的模板", "黄昏光线"]])

    def test_broken_file_falls_back_without_overwriting(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("[[broken")
        self.assertEqual(prompts.load_templates(self.path), prompts.DEFAULT_TEMPLATES)
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "[[broken")

    def test_a_broken_file_says_where_it_is_broken(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write('[["我的模板", "黄昏光线"],\n ["少了括号", "x"]')
        problems = []
        self.assertEqual(prompts.load_templates(self.path, warn=problems.append), prompts.DEFAULT_TEMPLATES)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("第 2 行", problems[0])
        self.assertIn("文件没有改动", problems[0])
        self.assertIn(self.path, problems[0])

    def test_a_file_of_the_wrong_shape_says_what_shape_it_needs(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"我的模板": "黄昏光线"}, f, ensure_ascii=False)
        problems = []
        self.assertEqual(prompts.load_templates(self.path, warn=problems.append), prompts.DEFAULT_TEMPLATES)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn('[["名称", "提示词"], …]', problems[0])

    def test_a_missing_or_good_file_says_nothing(self):
        problems = []
        prompts.load_templates(self.path, warn=problems.append)
        prompts.load_templates(self.path, warn=problems.append)
        self.assertEqual(problems, [])


class ImageNameTest(unittest.TestCase):
    def test_format(self):
        self.assertRegex(prompts.new_image_name(), r"^c4d_gen_\d{6}$")
        self.assertEqual(prompts.new_image_name(time.strptime("2026-11-30 09:05:07", "%Y-%m-%d %H:%M:%S")), "c4d_gen_090507")


class ModelInstructionTest(unittest.TestCase):
    def test_empty_text_uses_the_default_instruction(self):
        self.assertEqual(prompts.build_model_instruction("  \n"), prompts.DEFAULT_MODEL_INSTRUCTION)

    def test_source_prompt_is_added_as_background(self):
        text = prompts.build_model_instruction("只建椅子", "北欧风餐椅，橡木，产品渲染")
        self.assertTrue(text.startswith("只建椅子"))
        self.assertIn("北欧风餐椅，橡木，产品渲染", text)

    def test_text_that_only_repeats_the_source_prompt_counts_as_no_instruction(self):
        text = prompts.build_model_instruction("北欧风餐椅 ", " 北欧风餐椅")
        self.assertTrue(text.startswith(prompts.DEFAULT_MODEL_INSTRUCTION))
        self.assertEqual(text.count("北欧风餐椅"), 1)

    def test_empty_follow_up_revises_the_existing_model(self):
        self.assertEqual(prompts.build_model_instruction("", revise=True), prompts.DEFAULT_REVISE_INSTRUCTION)
        self.assertEqual(prompts.build_model_instruction("椅背再高一点", revise=True), "椅背再高一点")


if __name__ == "__main__":
    unittest.main()
