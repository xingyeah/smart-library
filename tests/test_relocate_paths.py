"""relocate_paths: rule parsing, prefix rewriting and Library/ relinking, on a throwaway database and folder."""

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import relocate_paths  # noqa: E402

SCHEMA = """
CREATE TABLE books (id INTEGER PRIMARY KEY, primary_path TEXT, archived_path TEXT, is_deleted INTEGER DEFAULT 0);
CREATE TABLE book_files (id INTEGER PRIMARY KEY, book_id INTEGER, original_path TEXT, archived_path TEXT);
CREATE TABLE conflict_inbox (id INTEGER PRIMARY KEY, file_path TEXT);
CREATE TABLE file_ops_log (id INTEGER PRIMARY KEY, src_path TEXT, dst_path TEXT);
"""


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA)
    return conn


class ParseRulesTests(unittest.TestCase):
    def test_longest_prefix_first_and_trailing_slash_dropped(self):
        rules = relocate_paths.parse_rules(["/a=/x/", "/a/b/=/y"])
        self.assertEqual(rules, [("/a/b", "/y"), ("/a", "/x")])

    def test_rejects_relative_missing_and_duplicate(self):
        for raw in (["a=/x"], ["/a"], ["/a=x"], ["/a=/x", "/a/=/y"]):
            with self.assertRaises(ValueError, msg=raw):
                relocate_paths.parse_rules(raw)


class RewritePathsTests(unittest.TestCase):
    def test_rewrites_under_prefix_only_once_and_keeps_wildcard_characters(self):
        conn = _db()
        conn.executemany("INSERT INTO books (primary_path, archived_path) VALUES (?, ?)", [
            ("/old/lib/A_100%.epub", "/old/lib/Library/A/A_100%.epub"),
            ("/old/library2/B.epub", ""),          # shares the text prefix but not the folder
            ("/elsewhere/C.epub", None),
        ])
        rules = relocate_paths.parse_rules(["/old/lib=/new/lib", "/old/lib/Library=/disk/Library", "/new=/never"])
        self.assertEqual(relocate_paths.count_matches(conn, rules)[("books", "primary_path", "/old/lib")], 1)
        changed = relocate_paths.rewrite_paths(conn, rules)
        rows = conn.execute("SELECT primary_path, archived_path FROM books ORDER BY id").fetchall()
        self.assertEqual(changed, 2)
        self.assertEqual(rows[0], ("/new/lib/A_100%.epub", "/disk/Library/A/A_100%.epub"))
        self.assertEqual(rows[1], ("/old/library2/B.epub", ""))
        self.assertEqual(rows[2], ("/elsewhere/C.epub", None))


class RelinkAndVerifyTests(unittest.TestCase):
    def test_relink_creates_missing_hardlinks_and_verify_counts_missing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = Path(tmp) / "Library"
            src = Path(tmp) / "books" / "A.epub"
            src.parent.mkdir()
            src.write_text("book")
            conn = _db()
            conn.execute("INSERT INTO books (id, primary_path, archived_path) VALUES (1, ?, ?)",
                         (str(src), str(library / "A" / "A.epub")))
            conn.executemany("INSERT INTO book_files (book_id, original_path, archived_path) VALUES (1, ?, ?)", [
                (str(src), str(library / "A" / "A.epub")),
                (str(Path(tmp) / "gone.pdf"), str(library / "A" / "gone.pdf")),
                (str(src), str(Path(tmp) / "outside" / "A.epub")),   # not under Library/: left alone
            ])
            with mock.patch.object(relocate_paths, "LIBRARY_DIR", library):
                stats = relocate_paths.relink_library(conn)
                again = relocate_paths.relink_library(conn)
            self.assertEqual(stats, {"present": 0, "created": 1, "source_missing": 1, "failed": 0})
            self.assertEqual(again["present"], 1)
            self.assertTrue(os.path.samefile(src, library / "A" / "A.epub"))
            src.unlink()   # the source goes; the Library/ hardlink now holds the only copy
            with mock.patch.object(relocate_paths, "LIBRARY_DIR", library):
                self.assertEqual(relocate_paths.library_only_files(conn), [os.path.join("A", "A.epub")])
            src.write_text("book")
            count, shown = relocate_paths.find_missing(conn)
            self.assertEqual(count, 3)   # gone.pdf twice (source and link) and the never-created outside link
            self.assertTrue(any("gone.pdf" in line for line in shown))


if __name__ == "__main__":
    unittest.main()
