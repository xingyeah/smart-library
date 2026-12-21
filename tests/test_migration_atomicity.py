"""A migration and its version bump land together or not at all, and the v15 table rebuild can be retried."""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import database  # noqa: E402
import migrations  # noqa: E402

LATEST_VERSION = migrations._MIGRATIONS[-1][0]
OLD_FEEDBACK_TABLE = """
    CREATE TABLE briefing_feedback (
        id INTEGER PRIMARY KEY AUTOINCREMENT, brief_date TEXT NOT NULL, slot_index INTEGER NOT NULL,
        topic TEXT NOT NULL DEFAULT '', signal TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
        UNIQUE(brief_date, slot_index)
    )
"""


class MigrationAtomicityTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "m.db"
        database.init_db(self.db_path)
        self.conn = database.get_conn(self.db_path)
        self.addCleanup(self.conn.close)

    def version(self):
        return self.conn.execute("PRAGMA user_version").fetchone()[0]

    def test_a_failing_migration_leaves_no_trace(self):
        def half_done(conn):
            conn.execute("CREATE TABLE half_done (id INTEGER)")
            raise RuntimeError("power cut")

        with mock.patch.object(migrations, "_MIGRATIONS", [(LATEST_VERSION + 1, half_done)]):
            with self.assertRaises(RuntimeError):
                migrations.apply_migrations(self.conn)
        self.assertEqual(self.version(), LATEST_VERSION)
        tables = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertNotIn("half_done", tables)

    def test_v15_resumes_after_a_leftover_from_an_earlier_crash(self):
        self.conn.execute("DROP TABLE briefing_feedback")
        self.conn.execute(OLD_FEEDBACK_TABLE)
        self.conn.execute(
            "INSERT INTO briefing_feedback (brief_date, slot_index, topic, signal, updated_at) "
            "VALUES ('2026-12-01', 1, 'a', 'useful', 'now')")
        self.conn.execute("CREATE TABLE briefing_feedback_v15 (leftover INTEGER)")
        self.conn.execute("PRAGMA user_version = 14")
        self.conn.commit()
        migrations.apply_migrations(self.conn)
        self.assertEqual(self.version(), LATEST_VERSION)
        schema = self.conn.execute("SELECT sql FROM sqlite_master WHERE name = 'briefing_feedback'").fetchone()[0]
        self.assertIn("UNIQUE(brief_date, slot_index, topic)", schema)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM briefing_feedback").fetchone()[0], 1)

    def test_a_second_runner_does_not_apply_a_migration_twice(self):
        calls = []
        pending = (LATEST_VERSION + 1, lambda conn: calls.append(1))
        with mock.patch.object(migrations, "_MIGRATIONS", [pending]):
            migrations.apply_migrations(self.conn)
            migrations.apply_migrations(self.conn)
        self.assertEqual(calls, [1])


if __name__ == "__main__":
    unittest.main()
