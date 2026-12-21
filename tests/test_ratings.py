"""The one score shown per book, combined from every external rating."""

import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from ratings import composite_rating  # noqa: E402
from search.shelf import _empty_shelf_order, _rating_sources  # noqa: E402


class CompositeRatingTest(unittest.TestCase):
    def test_few_votes_stay_near_the_prior(self):
        self.assertEqual(composite_rating([{"rating": 10.0, "votes": 1}]), 7.7)
        self.assertEqual(composite_rating([{"rating": 6.2, "votes": 11}]), 6.8)

    def test_many_votes_keep_their_rating(self):
        self.assertEqual(composite_rating([{"rating": 9.0, "votes": 20000}]), 9.0)

    def test_sources_are_weighted_by_votes(self):
        both = [{"source": "douban", "rating": 8.0, "votes": 990}, {"source": "google_books", "rating": 10.0, "votes": 10}]
        self.assertEqual(composite_rating(both), 8.0)

    def test_no_rating_above_zero_gives_none(self):
        self.assertIsNone(composite_rating([]))
        self.assertIsNone(composite_rating([{"rating": 0.0, "votes": 0}]))


class BrowseOrderMatchesTheCardScoreTest(unittest.TestCase):
    """The shelf's SQL ordering and the score on the card must rank books the same way."""

    # (own Douban rating, votes, [(source, rating, votes)]) per book
    BOOKS = [
        (8.5, 500, []),                                              # Douban on the book row only
        (0, 0, [("google_books", 9.0, 40)]),                         # an external row only
        (8.0, 900, [("google_books", 10.0, 10)]),                    # the row and an external one together
        (7.0, 300, [("douban", 9.5, 3000)]),                         # a Douban row stands for the book-row rating
        (0, 0, []),                                                  # unrated
        (6.0, 0, [("google_books", 7.0, 2)]),                        # unknown vote count counts as one reader
    ]

    def test_same_order_as_composite_rating(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE books (id INTEGER PRIMARY KEY, douban_rating REAL, douban_votes INT, classic_score REAL)")
        conn.execute("CREATE TABLE book_external_meta (book_id INT, source TEXT, rating REAL, votes INT, status TEXT)")
        expected = {}
        for book_id, (douban, votes, rows) in enumerate(self.BOOKS, start=1):
            conn.execute("INSERT INTO books VALUES (?, ?, ?, 50)", (book_id, douban, votes))
            external = [{"source": src, "rating": r, "votes": v} for src, r, v in rows]
            for item in external:
                conn.execute("INSERT INTO book_external_meta VALUES (?, ?, ?, ?, 'success')",
                             (book_id, item["source"], item["rating"], item["votes"]))
            book = {"douban_rating": douban, "douban_votes": votes}
            expected[book_id] = composite_rating(_rating_sources(book, external)) or 0
        join_sql, order_by = _empty_shelf_order("ext_rating")
        by_sql = [r["id"] for r in conn.execute(f"SELECT b.id FROM books b {join_sql} ORDER BY {order_by}")]
        by_card = sorted(expected, key=lambda i: (-expected[i], -i))
        conn.close()
        self.assertEqual(by_sql, by_card)


if __name__ == "__main__":
    unittest.main()
