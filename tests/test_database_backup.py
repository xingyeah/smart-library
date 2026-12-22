"""Database backups: a half-written copy never counts as a backup, and the age check sees only finished ones."""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import database  # noqa: E402


class BackupDatabaseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "data" / "library.db"
        self.db_path.parent.mkdir()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("CREATE TABLE t (x)")
        patcher = mock.patch.object(database, "DB_PATH", self.db_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.backup_dir = Path(tmp.name) / "backups"

    def test_age_ignores_partial_copies_and_backup_leaves_none(self):
        self.backup_dir.mkdir()
        (self.backup_dir / "library-20260101-000000.db.partial").write_bytes(b"half")
        self.assertEqual(database.newest_backup_age_sec(), float("inf"))

        dest = database.backup_database()

        self.assertTrue(dest.is_file())
        self.assertLess(database.newest_backup_age_sec(), 60)
        self.assertEqual(sorted(p.name for p in self.backup_dir.glob("*.partial")), ["library-20260101-000000.db.partial"])
        with sqlite3.connect(dest) as conn:
            self.assertEqual(conn.execute("SELECT name FROM sqlite_master").fetchone()[0], "t")


if __name__ == "__main__":
    unittest.main()
