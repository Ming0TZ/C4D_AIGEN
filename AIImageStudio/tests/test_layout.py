import unittest

from imgstudio import layout


class ShareWidthTest(unittest.TestCase):
    def test_short_labels_even_out_while_long_ones_keep_their_width(self):
        natural = [30, 30, 46, 86, 98]
        widths = layout.share_width(natural, [0, 1, 2, 3, 4], 100)
        self.assertEqual(widths, [68, 69, 69, 86, 98])
        self.assertEqual(sum(widths), sum(natural) + 100)

    def test_leftover_pixels_are_spread_one_each_over_the_rightmost_buttons(self):
        widths = layout.share_width([31, 31, 42, 75, 90, 42, 42, 42, 42], list(range(9)), 140)
        self.assertEqual(widths, [58, 59, 59, 75, 90, 59, 59, 59, 59])
        self.assertEqual(sum(widths), 437 + 140)

    def test_only_growing_buttons_get_wider(self):
        self.assertEqual(layout.share_width([50, 60, 40], [0, 1], 30), [70, 70, 40])

    def test_no_spare_room_keeps_the_natural_widths(self):
        self.assertEqual(layout.share_width([50, 60], [0, 1], 0), [50, 60])
        self.assertEqual(layout.share_width([50, 60], [0, 1], -20), [50, 60])
        self.assertEqual(layout.share_width([50, 60], [], 40), [50, 60])


def unit_width(char):
    """A stand-in for the font: Chinese characters and full-width punctuation are 2 units wide, everything else 1."""
    return 2 if ord(char) >= 0x2E80 else 1


class WrapTextTest(unittest.TestCase):
    def test_chinese_breaks_between_any_two_characters(self):
        self.assertEqual(layout.wrap_text("一二三四五六", 6, unit_width), ["一二三", "四五六"])

    def test_words_break_at_spaces_and_rows_drop_the_space(self):
        self.assertEqual(layout.wrap_text("aaa bbb ccc", 7, unit_width), ["aaa bbb", "ccc"])

    def test_a_word_longer_than_a_row_breaks_anywhere(self):
        self.assertEqual(layout.wrap_text("abcdefghij", 4, unit_width), ["abcd", "efgh", "ij"])

    def test_closing_punctuation_stays_with_the_character_before_it(self):
        self.assertEqual(layout.wrap_text("一二三，四", 6, unit_width), ["一二", "三，四"])

    def test_a_character_wider_than_a_row_still_gets_a_row(self):
        self.assertEqual(layout.wrap_text("一二", 1, unit_width), ["一", "二"])

    def test_empty_text_is_one_empty_row(self):
        self.assertEqual(layout.wrap_text("", 10, unit_width), [""])

    def test_a_log_line_keeps_every_character_and_fits_its_rows(self):
        text = "[21:03:07] 生成完成：ag_20261130_210307.jpg（1376×768，用时 26 秒，Gemini 4 Hydrogen（Medium））"
        for width in (12, 20, 33, 50, 80):
            rows = layout.wrap_text(text, width, unit_width)
            self.assertEqual("".join(rows).replace(" ", ""), text.replace(" ", ""), width)
            for row in rows:
                self.assertLessEqual(sum(unit_width(c) for c in row), width, (width, row))
                self.assertFalse(row.startswith(("，", "）", " ")), (width, row))


class ScrollThumbTest(unittest.TestCase):
    def test_no_thumb_when_everything_fits(self):
        self.assertIsNone(layout.scroll_thumb(view=100, content=100, offset=0, track=80))

    def test_thumb_runs_from_the_top_of_the_track_to_the_bottom(self):
        self.assertEqual(layout.scroll_thumb(view=100, content=400, offset=0, track=80), (0, 20))
        self.assertEqual(layout.scroll_thumb(view=100, content=400, offset=300, track=80), (60, 20))
        self.assertEqual(layout.scroll_thumb(view=100, content=400, offset=150, track=80), (30, 20))

    def test_thumb_never_gets_shorter_than_the_minimum(self):
        self.assertEqual(layout.scroll_thumb(view=50, content=5000, offset=4950, track=60, minimum=16), (44, 16))


if __name__ == "__main__":
    unittest.main()
