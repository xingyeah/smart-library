"""Candidate lookup for briefing missing books: FTS must drive the join on every SQLite version."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import database  # noqa: E402
from briefing import library_candidates  # noqa: E402


class FtsCandidateQueryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        db_path = Path(self.tmp.name) / "library.db"
        database.init_db(db_path)
        self.conn = database.get_conn(db_path)
        self.addCleanup(self.conn.close)
        for book_id, title in ((1, "Mapping the Moon"), (2, "Ocean Tides")):
            self.conn.execute(
                "INSERT INTO books (id, dedup_key, title, norm_title, is_deleted) VALUES (?, ?, ?, ?, 0)",
                (book_id, f"k{book_id}", title, title.lower()),
            )
        self.conn.commit()

    def test_match_runs_through_the_fts_index_first(self):
        statements = []
        self.conn.set_trace_callback(statements.append)
        rows = library_candidates._fts_rows(self.conn, '"moon"*')
        self.conn.set_trace_callback(None)
        self.assertEqual([r[0] for r in rows], [1])
        sql = next(s for s in statements if "books_fts MATCH" in s)
        plan = self.conn.execute("EXPLAIN QUERY PLAN " + sql).fetchall()
        # The outer loop must be the FTS scan; a books scan re-runs MATCH per row (~90s on macOS 13 SQLite).
        self.assertIn("VIRTUAL TABLE", plan[0][3])


if __name__ == "__main__":
    unittest.main()
