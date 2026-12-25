"""Chapter HTML: empty XHTML tags are closed, since a browser would wrap the rest of the chapter in them."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from book_reader.sanitizer import sanitize_and_format_book_html  # noqa: E402


class EmptyTagTests(unittest.TestCase):
    def test_empty_anchor_and_span_are_closed(self):
        html = sanitize_and_format_book_html('<p><a id="t1"/>One</p><span id="pg_2" /><p>Two</p>', 1)
        self.assertEqual(html, '<p><a id="t1"></a>One</p><span id="pg_2"></span><p>Two</p>')

    def test_empty_link_does_not_swallow_the_text_after_it(self):
        html = sanitize_and_format_book_html('<p><a id="b" href="#n1"/>Text</p>', 1)
        self.assertIn("</a>Text</p>", html)

    def test_void_tags_and_normal_links_stay(self):
        html = sanitize_and_format_book_html('<p>a<br/>b<hr/><a href="#x">link</a></p>', 1)
        self.assertIn("a<br/>b<hr/>", html)
        self.assertEqual(html.count("</a>"), 1)


if __name__ == "__main__":
    unittest.main()
