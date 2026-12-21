"""One bad file costs only itself, and a run that dies stops showing as 'running'."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import archiver  # noqa: E402
import database  # noqa: E402


class OrganizeResilienceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db_path = Path(tmp.name) / "o.db"
        database.init_db(db_path)
        self.open_conn = lambda: database.get_conn(db_path)
        for patch in (
            mock.patch.object(archiver, "get_conn", self.open_conn),
            mock.patch("organize_support.get_conn", self.open_conn),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.conn = self.open_conn()
        self.addCleanup(self.conn.close)

    def new_run(self):
        run_id = self.conn.execute("INSERT INTO organize_runs (run_type, status) VALUES ('manual', 'running')").lastrowid
        self.conn.commit()
        return run_id

    def status_of(self, run_id):
        return self.conn.execute("SELECT status FROM organize_runs WHERE id = ?", (run_id,)).fetchone()[0]

    def test_a_failing_file_is_skipped_with_nothing_half_written(self):
        run_id = self.new_run()

        def half_then_boom(conn, item, **_):
            conn.execute("INSERT INTO organize_runs (run_type, status) VALUES ('half', 'running')")
            raise RuntimeError("UNIQUE constraint failed")

        with mock.patch.object(archiver, "upsert_enriched_book", half_then_boom):
            self.assertIsNone(archiver._upsert_one_safely(self.conn, {"file_path": "/a.epub"}, run_id))
        with mock.patch.object(archiver, "upsert_enriched_book", return_value={"action": "inserted", "book_id": 5}):
            self.assertEqual(archiver._upsert_one_safely(self.conn, {"file_path": "/b.epub"}, run_id)["book_id"], 5)
        self.conn.commit()
        half_runs = self.conn.execute("SELECT COUNT(*) FROM organize_runs WHERE run_type = 'half'").fetchone()[0]
        self.assertEqual(half_runs, 0)

    def test_a_run_that_dies_is_marked_failed_and_the_error_still_surfaces(self):
        with mock.patch.object(archiver, "discover_source_files", side_effect=OSError("disk went away")):
            with self.assertRaises(OSError):
                archiver.run_organize_pipeline(rebuild_vectors=False, enrich_ai_books=False)
        statuses = [r[0] for r in self.conn.execute("SELECT status FROM organize_runs")]
        self.assertEqual(statuses, ["failed"])

    def test_marking_failed_leaves_finished_runs_alone(self):
        done = self.new_run()
        self.conn.execute("UPDATE organize_runs SET status = 'completed' WHERE id = ?", (done,))
        self.conn.commit()
        archiver._mark_run_failed(done)
        self.assertEqual(self.status_of(done), "completed")


if __name__ == "__main__":
    unittest.main()
