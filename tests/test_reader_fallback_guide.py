"""Fallback guide shown when a book's file is missing: core points render as a list, never raw JSON."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from book_reader import payload  # noqa: E402


class CorePointsHtmlTest(unittest.TestCase):
    def test_json_list_becomes_escaped_items(self):
        self.assertEqual(payload._core_points_html('["一 <b>", " ", "二"]'), "<ul><li>一 &lt;b&gt;</li><li>二</li></ul>")

    def test_plain_text_and_empty_values(self):
        self.assertEqual(payload._core_points_html("旧格式文字"), "<p>旧格式文字</p>")
        self.assertEqual(payload._core_points_html(None), "<p>暂无核心要点</p>")
        self.assertEqual(payload._core_points_html("[]"), "<p>暂无核心要点</p>")


if __name__ == "__main__":
    unittest.main()
