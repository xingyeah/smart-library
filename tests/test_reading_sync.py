"""KOReader and the reader pages share one place per book: the place read last wins. Temp DB and files only."""

import json
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import database  # noqa: E402
import reading_position  # noqa: E402
import reading_sync  # noqa: E402
from reading_position import SavedPlace, find_share, save_place  # noqa: E402
from reading_sync import SyncError, parse_items, sync_books  # noqa: E402

MS = 1000
HOUR = 3600
CHAPTERS = {
    "OPS/one.xhtml": " ".join(f"First chapter sentence number {i}." for i in range(200)),
    "OPS/two.xhtml": " ".join(f"Second chapter sentence number {i}." for i in range(200)),
}
WORDS = "Second chapter sentence number 150. Second chapter sentence number 151."


def write_epub(path: Path) -> None:
    items = "".join(f'<item id="c{i}" href="{name[4:]}" media-type="application/xhtml+xml"/>' for i, name in enumerate(CHAPTERS))
    refs = "".join(f'<itemref idref="c{i}"/>' for i in range(len(CHAPTERS)))
    with zipfile.ZipFile(path, "w") as epub:
        epub.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="OPS/book.opf"/></rootfiles></container>')
        epub.writestr("OPS/book.opf", f"<package><manifest>{items}</manifest><spine>{refs}</spine></package>")
        for name, text in CHAPTERS.items():
            # Another app may break the words elsewhere, or not at all
            epub.writestr(name, f"<html><body><p>{text.replace('150.', '150<b>.</b>')}</p></body></html>")


class FindShareTest(unittest.TestCase):
    def test_words_are_found_whatever_the_spacing(self):
        self.assertAlmostEqual(find_share("a" * 50 + "The quick brown fox", "The  quick\nbrown fo\u00adx", 0), 50 / 66)

    def test_closest_of_several_places_wins(self):
        text = "The same words" + "x" * 1000 + "The same words"
        self.assertEqual(find_share(text, "The same words", 0.1), 0)
        self.assertGreater(find_share(text, "The same words", 0.9), 0.9)

    def test_later_words_help_when_the_first_ones_differ(self):
        self.assertAlmostEqual(find_share("y" * 100 + "and then the rest of it goes on for a good while",
                                          "[Note 12: see page 9]and then the rest of it goes on for a good while", 0), 0.6, 1)

    def test_missing_or_too_few_words(self):
        self.assertIsNone(find_share("Something else entirely", "The quick brown fox", 0))
        self.assertIsNone(find_share("Something else entirely", "else", 0))


class ReadingSyncTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "t.db"
        database.init_db(self.db_path)
        real_get_conn = database.get_conn
        for name, value in (("get_conn", lambda: real_get_conn(self.db_path)), ("enqueue_book_summary_refresh", mock.Mock())):
            patch = mock.patch.object(reading_sync, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        epub = Path(tmp.name) / "book.epub"
        write_epub(epub)
        self.size = epub.stat().st_size
        self.now = int(time.time())
        with real_get_conn(self.db_path) as conn:
            conn.executemany(
                "INSERT INTO books (id, dedup_key, title, norm_title, primary_format, primary_path, file_size) VALUES (?, ?, 't', 't', ?, ?, ?)",
                [(1, "a", "epub", str(epub), self.size), (2, "b", "pdf", "", 500)])
        self.conn = lambda: real_get_conn(self.db_path)

    def row(self, book_id):
        with self.conn() as conn:
            return conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()

    def sync(self, book_id=2, size=500, **known):
        return sync_books(parse_items([{"id": book_id, "size": size, **known}]))[0]

    def read_on_page(self, position, seconds_ago=0):
        with self.conn() as conn:
            save_place(conn, 1 if position.get("pdf_page") is None else 2,
                       SavedPlace(position, 0.5, reading_sync._as_text(self.now - seconds_ago)))

    def test_pdf_page_from_koreader_is_what_the_reader_page_opens(self):
        answer = self.sync(read_at=self.now * MS, place={"page": 30, "pages": 120})
        self.assertEqual((answer["progress"], answer["read_at"]), (0.25, self.now * MS))
        self.assertNotIn("place", answer)  # KOReader is there already
        self.assertEqual(json.loads(self.row(2)["read_pos"])["pdf_page"], 30)
        self.assertEqual(self.row(2)["reading_status"], "reading")

    def test_place_read_elsewhere_since_comes_back(self):
        self.read_on_page({"chapter_idx": 0, "offset": 0.0, "pdf_page": 77, "label": "", "text": ""})
        answer = self.sync(read_at=(self.now - HOUR) * MS)
        self.assertEqual(answer["place"], {"page": 77})

    def test_older_place_neither_overwrites_nor_is_kept(self):
        self.read_on_page({"chapter_idx": 0, "offset": 0.0, "pdf_page": 77, "label": "", "text": ""})
        answer = self.sync(read_at=(self.now - HOUR) * MS, place={"page": 3, "pages": 120})
        self.assertEqual(answer["place"], {"page": 77})
        self.assertEqual(json.loads(self.row(2)["read_pos"])["pdf_page"], 77)

    def test_clock_that_is_ahead_does_not_win_for_ever(self):
        self.sync(read_at=(self.now + 24 * HOUR) * MS, place={"page": 3, "pages": 120})
        self.assertLessEqual(self.row(2)["last_opened_at"], reading_sync._as_text(time.time()))

    def test_epub_place_is_found_by_its_words(self):
        answer = self.sync(1, self.size, read_at=self.now * MS, place={"source": "two.xhtml", "text": WORDS, "offset": 0.1})
        saved = json.loads(self.row(1)["read_pos"])
        self.assertEqual((saved["chapter_idx"], saved["text"]), (1, WORDS))
        self.assertAlmostEqual(saved["offset"], 0.75, 1)  # not the 0.1 of the other layout
        self.assertAlmostEqual(answer["progress"], 0.87, 1)

    def test_epub_place_goes_back_with_the_file_of_the_chapter(self):
        self.read_on_page({"chapter_idx": 1, "offset": 0.4, "pdf_page": None, "label": "", "text": WORDS})
        self.assertEqual(self.sync(1, self.size)["place"], {"source": "OPS/two.xhtml", "text": WORDS, "offset": 0.4})

    def test_opening_at_the_saved_place_keeps_its_words(self):
        position = {"chapter_idx": 1, "offset": 0.4, "pdf_page": None, "label": "", "text": WORDS}
        self.read_on_page(position, seconds_ago=60)
        self.read_on_page({**position, "text": ""})
        self.assertEqual(json.loads(self.row(1)["read_pos"])["text"], WORDS)
        self.read_on_page({**position, "offset": 0.5, "text": ""})
        self.assertEqual(json.loads(self.row(1)["read_pos"])["text"], "")

    def test_latest_finished_mark_wins(self):
        self.assertTrue(self.sync(is_finished=True, marked_at=(self.now - HOUR) * MS)["is_finished"])
        self.assertTrue(self.sync(is_finished=False, marked_at=(self.now - 2 * HOUR) * MS)["is_finished"])
        self.assertFalse(self.sync(is_finished=False, marked_at=self.now * MS)["is_finished"])
        self.assertEqual(self.row(2)["reading_status"], "reading")

    def test_not_finished_leaves_other_marks_alone(self):
        with self.conn() as conn:
            conn.execute("UPDATE books SET reading_status = 'want' WHERE id = 2")
        self.sync(is_finished=False, marked_at=self.now * MS)
        self.assertEqual(self.row(2)["reading_status"], "want")

    def test_same_number_in_another_library_is_left_alone(self):
        self.assertEqual(self.sync(2, 501, read_at=self.now * MS, place={"page": 3, "pages": 9}), {"id": 2, "is_unknown": True})
        self.assertEqual(self.sync(99, 500), {"id": 99, "is_unknown": True})
        self.assertIsNone(self.row(2)["read_pos"])

    def test_malformed_books_are_refused(self):
        for items in (None, [], [{}], ["x"], [{"id": 1, "size": 1, "place": {}}], [{"id": 1, "size": 1, "place": 5}],
                      [{"id": "x", "size": 1}], [{"id": 1, "size": 1}] * 201):
            with self.assertRaises(ValueError, msg=str(items)[:60]):
                parse_items(items)
        self.assertTrue(issubclass(SyncError, ValueError))


if __name__ == "__main__":
    unittest.main()
