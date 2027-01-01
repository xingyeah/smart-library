"""Multi-client bookshelf sync pool: idempotent report, source preservation, deleted-book filtering, validation."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import database  # noqa: E402
import shelf_sync  # noqa: E402
from http_api.handlers import shelf_sync as shelf_sync_handler  # noqa: E402


def _insert_book(
    conn,
    book_id: int,
    title: str,
    author: str = "作者A",
    primary_format: str = "pdf",
    file_size: int = 1024,
    is_deleted: int = 0,
) -> None:
    conn.execute(
        """
        INSERT INTO books (
            id, dedup_key, title, norm_title, author, norm_author,
            primary_format, file_size, is_deleted
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (book_id, f"key-{book_id}", title, title.lower(), author, author.lower(), primary_format, file_size, is_deleted),
    )


def _report(device_id, device_name, book_ids):
    return {"device_id": device_id, "device_name": device_name, "book_ids": book_ids}


class ShelfSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "library.db"
        database.init_db(self.db_path)
        with database.write_tx(self.db_path) as conn:
            _insert_book(conn, 101, "深入理解计算机系统", "Randal E. Bryant", "PDF", 18_400_000)
            _insert_book(conn, 102, "置身事内", "兰小欢", "epub", 2_100_000)
            _insert_book(conn, 103, "已删除的书", "无名", "pdf", 512, is_deleted=1)

    def test_report_is_idempotent_and_preserves_first_source_device(self):
        first = shelf_sync.report_shelf_books(
            _report("dev-iphone", "iPhone 16 Pro", [101, 101, 999, 103]), db_path=self.db_path, now_ms=1000
        )
        self.assertEqual(first, {"ok": True, "reported": 1, "server_time": 1000})

        second = shelf_sync.report_shelf_books(
            _report("dev-ereader", "讯飞阅文", [101, 102]), db_path=self.db_path, now_ms=2000
        )
        self.assertEqual(second, {"ok": True, "reported": 2, "server_time": 2000})

        listed = shelf_sync.list_shelf_sync_books(db_path=self.db_path, now_ms=3000)
        self.assertTrue(listed["ok"])
        self.assertEqual(listed["server_time"], 3000)
        self.assertEqual([b["book_id"] for b in listed["books"]], [102, 101])

        book_101 = listed["books"][1]
        self.assertEqual(book_101["added_by_device_id"], "dev-iphone")
        self.assertEqual(book_101["added_by_device_name"], "iPhone 16 Pro")
        self.assertEqual(book_101["added_at"], 1000)
        self.assertEqual(book_101["format"], "pdf")
        self.assertEqual(book_101["file_size"], 18_400_000)

        conn = database.get_conn(self.db_path)
        try:
            row = conn.execute("SELECT last_reported_at FROM shelf_sync_books WHERE book_id = 101").fetchone()
            self.assertEqual(int(row["last_reported_at"]), 2000)
        finally:
            conn.close()

    def test_list_excludes_books_deleted_after_being_reported(self):
        shelf_sync.report_shelf_books(_report("dev-a", "A", [101, 102]), db_path=self.db_path, now_ms=1000)
        with database.write_tx(self.db_path) as conn:
            conn.execute("UPDATE books SET is_deleted = 1 WHERE id = 101")

        listed = shelf_sync.list_shelf_sync_books(db_path=self.db_path, now_ms=2000)
        self.assertEqual([b["book_id"] for b in listed["books"]], [102])

    def test_validation_rejects_bad_payloads(self):
        with self.assertRaises(shelf_sync.ShelfSyncError):
            shelf_sync.report_shelf_books(_report("", "A", [101]), db_path=self.db_path)
        with self.assertRaises(shelf_sync.ShelfSyncError):
            shelf_sync.report_shelf_books(_report("dev-a", "A", "101"), db_path=self.db_path)
        with self.assertRaises(shelf_sync.ShelfSyncError):
            shelf_sync.report_shelf_books(_report("dev-a", "A", [0]), db_path=self.db_path)
        with self.assertRaises(shelf_sync.ShelfSyncError):
            shelf_sync.report_shelf_books(_report("dev-a", "A", [True]), db_path=self.db_path)

    def test_http_handlers_return_400_on_error_and_200_on_success(self):
        captured = []

        def fake_send_json(handler, payload, status=200):
            captured.append((status, payload))

        with (
            mock.patch.object(shelf_sync_handler, "send_json", fake_send_json),
            mock.patch.object(shelf_sync, "DB_PATH", self.db_path),
            mock.patch("shelf_sync.write_tx", lambda db_path=None: database.write_tx(self.db_path)),
            mock.patch("shelf_sync.get_conn", lambda db_path=None: database.get_conn(self.db_path)),
        ):
            shelf_sync_handler.handle_post_shelf_sync_report(None, {}, {"device_id": "", "book_ids": [101]})
            shelf_sync_handler.handle_post_shelf_sync_report(
                None, {}, {"device_id": "dev-a", "device_name": "iPhone", "book_ids": [101]}
            )
            shelf_sync_handler.handle_get_shelf_sync_books(None, {}, {})

        self.assertEqual(captured[0][0], 400)
        self.assertFalse(captured[0][1]["ok"])
        self.assertEqual(captured[1][0], 200)
        self.assertEqual(captured[1][1]["reported"], 1)
        self.assertEqual(captured[2][0], 200)
        self.assertEqual([b["book_id"] for b in captured[2][1]["books"]], [101])

    def test_book_groups_sync_uses_lww_and_cold_start_backfill(self):
        # Device A reports book 101 without groups first.
        shelf_sync.report_shelf_books(_report("dev-a", "A", [101]), db_path=self.db_path, now_ms=1000)

        # Device B backfills groups (updated_at=1) when server has no groups yet.
        shelf_sync.report_shelf_books(
            {
                "device_id": "dev-b",
                "device_name": "B",
                "book_ids": [101],
                "book_groups": {"101": {"groups": ["技术", "必读书", "技术"], "updated_at": 1}},
            },
            db_path=self.db_path,
            now_ms=2000,
        )
        listed = shelf_sync.list_shelf_sync_books(db_path=self.db_path, now_ms=2500)
        self.assertEqual(listed["books"][0]["groups"], ["必读书", "技术"])
        self.assertEqual(listed["books"][0]["groups_updated_at"], 1)

        # Device A updates groups with a newer timestamp -> wins.
        shelf_sync.report_shelf_books(
            {
                "device_id": "dev-a",
                "device_name": "A",
                "book_ids": [],
                "book_groups": {"101": {"groups": ["精选"], "updated_at": 5000}},
            },
            db_path=self.db_path,
            now_ms=5000,
        )
        # Stale update from Device B (updated_at=3000) -> ignored.
        shelf_sync.report_shelf_books(
            {
                "device_id": "dev-b",
                "device_name": "B",
                "book_ids": [],
                "book_groups": {"101": {"groups": ["旧分组"], "updated_at": 3000}},
            },
            db_path=self.db_path,
            now_ms=6000,
        )
        listed = shelf_sync.list_shelf_sync_books(db_path=self.db_path, now_ms=7000)
        self.assertEqual(listed["books"][0]["groups"], ["精选"])
        self.assertEqual(listed["books"][0]["groups_updated_at"], 5000)

        # Clearing groups with a newer timestamp -> clears cleanly (including Lua empty-table `{}` payload).
        shelf_sync.report_shelf_books(
            {
                "device_id": "dev-a",
                "device_name": "A",
                "book_ids": {},
                "book_groups": {"101": {"groups": {}, "updated_at": 8000}},
            },
            db_path=self.db_path,
            now_ms=8000,
        )
        listed = shelf_sync.list_shelf_sync_books(db_path=self.db_path, now_ms=9000)
        self.assertEqual(listed["books"][0]["groups"], [])
        self.assertEqual(listed["books"][0]["groups_updated_at"], 8000)


if __name__ == "__main__":
    unittest.main()
