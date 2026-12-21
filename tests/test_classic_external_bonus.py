"""A classic_score rebuild keeps what the channel enricher added from external ratings."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import classic_scorer  # noqa: E402
import database  # noqa: E402
from enrichers.scheduler import compute_external_bonus  # noqa: E402

RATING, VOTES = 9.0, 5000


class ClassicExternalBonusTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "c.db"
        database.init_db(self.db_path)
        for patch in (
            mock.patch.object(classic_scorer, "get_conn", lambda: database.get_conn(self.db_path)),
            mock.patch.object(classic_scorer, "init_db", lambda: None),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.conn = database.get_conn(self.db_path)
        self.addCleanup(self.conn.close)
        cur = self.conn.execute(
            "INSERT INTO books (dedup_key, title, norm_title, author, norm_author, primary_format, primary_path, language) "
            "VALUES ('k', '某书', '某书', '作者', '作者', 'epub', '/x.epub', 'zh-CN')")
        self.book_id = cur.lastrowid
        self.conn.execute("INSERT INTO book_files (book_id, original_path, format, is_primary) VALUES (?, '/x.epub', 'epub', 1)",
                          (self.book_id,))
        self.conn.commit()

    def score(self):
        classic_scorer.backfill_languages_and_classic_scores(only_ids={self.book_id})
        return self.conn.execute("SELECT classic_score FROM books WHERE id = ?", (self.book_id,)).fetchone()[0]

    def add_external(self, source):
        self.conn.execute(
            "INSERT INTO book_external_meta (book_id, source, external_id, rating, votes, status) VALUES (?, ?, 'x', ?, ?, 'success')",
            (self.book_id, source, RATING, VOTES))
        self.conn.commit()

    def test_external_rating_survives_a_rebuild_and_is_not_added_twice(self):
        base = self.score()
        self.add_external("google_books")
        bonus = compute_external_bonus(RATING, VOTES)
        self.assertGreater(bonus, 0)
        expected = round(min(99.5, max(10.0, base + bonus)), 2)
        self.assertEqual(self.score(), expected)
        self.assertEqual(self.score(), expected)

    def test_a_douban_answer_is_not_counted_twice_when_the_book_carries_its_rating(self):
        self.conn.execute("UPDATE books SET douban_rating = ?, douban_votes = ? WHERE id = ?", (RATING, VOTES, self.book_id))
        self.conn.commit()
        with_own = self.score()
        self.add_external("douban")
        self.assertEqual(self.score(), with_own)


if __name__ == "__main__":
    unittest.main()
