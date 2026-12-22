"""zlibfetch.ingest: the inbox goes through stage 1, stage 2 and title translation, in that order, and stops on a failure."""

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from zlibfetch import ingest
from zlibfetch.ingest import IngestError, IngestPlan, count_inbox_books, run_ingest


class IngestFlowTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        root = Path(self.folder.name)
        self.inbox, self.dest = root / "inbox", root / "待处理电子书"
        self.inbox.mkdir()
        self.dest.mkdir()
        self.db = root / "library.db"
        connection = sqlite3.connect(self.db)
        connection.execute("CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT, is_deleted INTEGER DEFAULT 0)")
        connection.execute("CREATE TABLE title_repair (book_id INTEGER PRIMARY KEY, old_title TEXT, en_title TEXT, en_source TEXT, zh_title TEXT, status TEXT DEFAULT 'planned')")
        connection.execute("INSERT INTO books (id, title) VALUES (1, '旧书 (Old Book)')")
        connection.commit()
        connection.close()
        self.plan = IngestPlan(self.inbox, self.dest, self.db)
        self.calls = []
        for patch in (
            mock.patch.object(ingest, "BACKUP_DIR", root / "backups"),
            mock.patch.object(ingest, "CATALOG_CSV_PATH", root / "none.csv"),
            mock.patch.object(ingest, "CATALOG_XLSX_PATH", root / "none.xlsx"),
            mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "test"}),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def runner(self, fail_on: str = ""):
        def run(command):
            name = Path(command[2]).name + (" " + command[3] if Path(command[2]).name == "repair_titles.py" else "")
            self.calls.append(name)
            if name == "update_pipeline.py":
                connection = sqlite3.connect(self.db)
                connection.execute("INSERT INTO books (id, title) VALUES (2, 'The New Book'), (3, '另一本 (Another)')")
                connection.commit()
                connection.close()
            return 1 if name.startswith(fail_on) and fail_on else 0
        return run

    def test_steps_run_in_order_and_only_new_english_titles_are_queued(self):
        (self.inbox / "a.epub").write_bytes(b"x")
        waiting = run_ingest(self.plan, self.runner(), log=lambda message: None)
        self.assertEqual(waiting, 1)
        self.assertEqual(self.calls, ["stage1_organize.py", "update_pipeline.py", "repair_titles.py translate", "repair_titles.py apply"])
        queued = sqlite3.connect(self.db).execute("SELECT book_id FROM title_repair").fetchall()
        self.assertEqual(queued, [(2,)])

    def test_empty_inbox_skips_stage_1_but_still_runs_stage_2(self):
        run_ingest(self.plan, self.runner(), log=lambda message: None)
        self.assertEqual(self.calls[0], "update_pipeline.py")

    def test_no_new_books_skips_title_translation(self):
        def quiet(command):
            self.calls.append(Path(command[2]).name)
            return 0
        run_ingest(self.plan, quiet, log=lambda message: None)
        self.assertEqual(self.calls, ["update_pipeline.py"])

    def test_a_failed_step_stops_the_run_with_its_name(self):
        (self.inbox / "a.epub").write_bytes(b"x")
        with self.assertRaises(IngestError) as raised:
            run_ingest(self.plan, self.runner(fail_on="stage1"), log=lambda message: None)
        self.assertIn("stage 1", str(raised.exception))
        self.assertEqual(self.calls, ["stage1_organize.py"])

    def test_missing_api_key_stops_before_anything_runs(self):
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}):
            with self.assertRaises(IngestError):
                run_ingest(self.plan, self.runner(), log=lambda message: None)
        self.assertEqual(self.calls, [])

    def test_inbox_count_ignores_hidden_and_underscore_folders(self):
        (self.inbox / "a.epub").write_bytes(b"x")
        (self.inbox / ".DS_Store").write_bytes(b"x")
        (self.inbox / "_skip").mkdir()
        (self.inbox / "_skip" / "b.pdf").write_bytes(b"x")
        self.assertEqual(count_inbox_books(self.inbox), 1)

    def test_backup_copies_the_database(self):
        copy = ingest.back_up_library(self.plan)
        self.assertEqual(sqlite3.connect(copy).execute("SELECT COUNT(*) FROM books").fetchone()[0], 1)

    def test_backup_keeps_only_the_newest_sets(self):
        backups = ingest.BACKUP_DIR
        backups.mkdir()
        for stamp in ("20260101-000000", "20260102-000000", "20260103-000000"):
            (backups / f"library.db.bak-{stamp}-pre-ingest").write_bytes(b"db")
            (backups / f"catalog.bak-{stamp}-pre-ingest.csv").write_bytes(b"csv")
        (backups / "library-20260101-000000.db").write_bytes(b"daily")  # the daily backups are not ours to prune

        ingest.back_up_library(self.plan)

        names = sorted(p.name for p in backups.iterdir())
        self.assertNotIn("library.db.bak-20260101-000000-pre-ingest", names)
        self.assertNotIn("catalog.bak-20260101-000000-pre-ingest.csv", names)
        self.assertIn("catalog.bak-20260102-000000-pre-ingest.csv", names)
        self.assertIn("library-20260101-000000.db", names)
        self.assertEqual(len([n for n in names if n.startswith("library.db.bak-")]), ingest.PRE_INGEST_BACKUPS_KEPT)


if __name__ == "__main__":
    unittest.main()
