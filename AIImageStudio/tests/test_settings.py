import json
import os
import tempfile
import unittest

from imgstudio import settings


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "sub", "settings.json")

    def tearDown(self):
        self.tmp.cleanup()

    def write_raw(self, text):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(text)

    def test_missing_file_returns_defaults(self):
        self.assertEqual(settings.load(self.path), settings.DEFAULTS)

    def test_corrupt_file_returns_defaults(self):
        self.write_raw("{not json")
        self.assertEqual(settings.load(self.path), settings.DEFAULTS)

    def test_partial_file_keeps_stored_keys_and_fills_the_rest(self):
        self.write_raw(json.dumps({"model": "gemini-4-neon-high", "timeout_s": 300}))
        data = settings.load(self.path)
        self.assertEqual(data["model"], "gemini-4-neon-high")
        self.assertEqual(data["timeout_s"], 300)
        self.assertEqual(data["archive"], settings.DEFAULTS["archive"])

    def test_unknown_keys_are_dropped(self):
        self.write_raw(json.dumps({"model": "gemini-4-neon-high", "bogus": 1}))
        self.assertNotIn("bogus", settings.load(self.path))

    def test_old_tier_names_switch_to_the_default_models(self):
        self.write_raw(json.dumps({"model": "flash", "chat_model": "pro"}))
        data = settings.load(self.path)
        self.assertEqual(data["model"], settings.DEFAULTS["model"])
        self.assertEqual(data["chat_model"], settings.DEFAULTS["chat_model"])

    def test_values_of_the_wrong_type_fall_back_to_defaults(self):
        self.write_raw(json.dumps({"timeout_s": "soon", "archive": 1, "model": 5}))
        data = settings.load(self.path)
        self.assertEqual(data["timeout_s"], settings.DEFAULTS["timeout_s"])
        self.assertEqual(data["archive"], settings.DEFAULTS["archive"])
        self.assertEqual(data["model"], settings.DEFAULTS["model"])

    def test_numbers_outside_the_settings_tab_s_ranges_are_brought_into_them(self):
        # A time limit of 0 would end every job the moment it was sent, after the quota was spent.
        self.write_raw(json.dumps({"timeout_s": 0, "chat_timeout_s": -5, "backup_keep": 100000}))
        data = settings.load(self.path)
        self.assertEqual((data["timeout_s"], data["chat_timeout_s"], data["backup_keep"]), (30, 60, 200))
        self.write_raw(json.dumps({"timeout_s": 5000, "chat_timeout_s": 90, "backup_keep": 0}))
        data = settings.load(self.path)
        self.assertEqual((data["timeout_s"], data["chat_timeout_s"], data["backup_keep"]), (900, 90, 1))

    def test_save_then_load_round_trips_chinese_text(self):
        data = dict(settings.DEFAULTS, output_dir="D:\\渲染\\输出", timeout_s=240)
        settings.save(self.path, data)
        self.assertEqual(settings.load(self.path), data)
        self.assertFalse(os.path.exists(self.path + ".tmp"))

    def test_default_output_dir_is_under_documents(self):
        path = settings.default_output_dir()
        self.assertTrue(os.path.isabs(path))
        self.assertEqual(os.path.basename(path), "AIImageStudio")


class ModelMismatchTest(unittest.TestCase):
    def test_no_warning_when_the_chosen_model_ran_or_it_is_unknown(self):
        self.assertEqual(settings.model_mismatch("gemini-4-neon-high", "gemini-4-neon-high"), "")
        self.assertEqual(settings.model_mismatch("gemini-4-neon-high", ""), "")

    def test_warning_names_both_models(self):
        text = settings.model_mismatch("gemini-4-neon-high", "gemini-4-hydrogen-tiered-high")
        self.assertIn(settings.model_label("gemini-4-neon-high"), text)
        self.assertNotEqual(settings.model_label("gemini-4-neon-high"), "gemini-4-neon-high")
        self.assertIn("gemini-4-hydrogen-tiered-high", text)


class CodexSettingsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "settings.json")

    def tearDown(self):
        self.tmp.cleanup()

    def load_stored(self, stored):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(stored, f)
        return settings.load(self.path)

    def test_codex_is_off_until_chosen_and_both_its_models_start_on_sol_medium(self):
        data = settings.load(self.path)
        self.assertEqual((data["engine"], data["chat_engine"]), ("antigravity", "antigravity"))
        self.assertEqual((data["codex_model"], data["codex_chat_model"]), ("gpt-6.2-sol:medium", "gpt-6.2-sol:medium"))

    def test_stored_choices_outside_the_lists_fall_back_to_the_defaults(self):
        data = self.load_stored({"engine": "codex", "codex_model": "gpt-6.2-astra:high",
                                 "chat_engine": "midjourney", "codex_chat_model": "gpt-6.2-astra:ultra",
                                 "model": "gpt-6.2-sol:low"})
        self.assertEqual((data["engine"], data["codex_model"]), ("codex", "gpt-6.2-astra:high"))
        self.assertEqual((data["chat_engine"], data["codex_chat_model"]), ("antigravity", "gpt-6.2-sol:medium"))
        self.assertEqual(data["model"], "gemini-4-hydrogen-medium")

    def test_a_codex_mismatch_names_codex_and_both_models(self):
        text = settings.model_mismatch("gpt-6.2-sol:medium", "gpt-6.2-astra:high")
        self.assertIn("Codex", text)
        self.assertIn("GPT-6.2-Sol（Medium）", text)
        self.assertIn("GPT-6.2-Astra（High）", text)


if __name__ == "__main__":
    unittest.main()
