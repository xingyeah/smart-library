"""Multi-client bookshelf sync pool for KOReader devices.

Each KOReader client reports the library book IDs it has downloaded into its local
`Books/my-smart-library/` folder. The server keeps a deduplicated pool keyed by `book_id`
preserving the original source device and timestamp, and serves the active pool so other
clients can filter against their own local files and ignore lists.
"""

import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from config import DB_PATH
from database import get_conn, write_tx
from search.shelf import load_ai_meta

MAX_DEVICE_ID_CHARS = 128
MAX_DEVICE_NAME_CHARS = 128
MAX_REPORT_BATCH = 500
DEFAULT_DEVICE_NAME = "未知设备"


class ShelfSyncError(ValueError):
    """Raised when a shelf-sync request payload is invalid."""


def _now_ms(now_ms: Optional[int]) -> int:
    return int(now_ms) if now_ms is not None else int(time.time() * 1000)


def _normalize_device_id(raw: Any) -> str:
    if not isinstance(raw, str):
        raise ShelfSyncError("device_id must be a non-empty string")
    value = raw.strip()[:MAX_DEVICE_ID_CHARS]
    if not value:
        raise ShelfSyncError("device_id must be a non-empty string")
    return value


def _normalize_device_name(raw: Any) -> str:
    if not isinstance(raw, str):
        return DEFAULT_DEVICE_NAME
    value = raw.strip()[:MAX_DEVICE_NAME_CHARS]
    return value or DEFAULT_DEVICE_NAME


def _normalize_book_ids(raw: Any) -> List[int]:
    if not isinstance(raw, list):
        raise ShelfSyncError("book_ids must be a list of positive integers")
    if len(raw) > MAX_REPORT_BATCH:
        raise ShelfSyncError(f"book_ids exceeds max batch size ({MAX_REPORT_BATCH})")
    unique_ids: List[int] = []
    seen = set()
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
            raise ShelfSyncError("book_ids must contain only positive integers")
        if item not in seen:
            seen.add(item)
            unique_ids.append(item)
    return unique_ids


def report_shelf_books(
    report: Dict[str, Any],
    *,
    db_path: Path = DB_PATH,
    now_ms: Optional[int] = None,
) -> Dict[str, Any]:
    """Record downloaded library book IDs in the global sync pool (idempotent upsert).

    `report` is the client's unchecked payload: device_id, device_name, book_ids. Raises ShelfSyncError if invalid.
    """
    norm_device_id = _normalize_device_id(report.get("device_id"))
    norm_device_name = _normalize_device_name(report.get("device_name"))
    norm_book_ids = _normalize_book_ids(report.get("book_ids"))
    timestamp = _now_ms(now_ms)

    if not norm_book_ids:
        return {"ok": True, "reported": 0, "server_time": timestamp}

    with write_tx(db_path=db_path) as conn:
        placeholders = ",".join("?" for _ in norm_book_ids)
        rows = conn.execute(
            f"SELECT id FROM books WHERE id IN ({placeholders}) AND is_deleted = 0",
            norm_book_ids,
        ).fetchall()
        valid_ids = [int(row["id"]) for row in rows]
        if valid_ids:
            conn.executemany(
                """
                INSERT INTO shelf_sync_books (
                    book_id, added_by_device_id, added_by_device_name, added_at, last_reported_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(book_id) DO UPDATE SET last_reported_at = excluded.last_reported_at
                """,
                [(bid, norm_device_id, norm_device_name, timestamp, timestamp) for bid in valid_ids],
            )

    return {"ok": True, "reported": len(valid_ids), "server_time": timestamp}


def list_shelf_sync_books(
    *,
    db_path: Path = DB_PATH,
    now_ms: Optional[int] = None,
) -> Dict[str, Any]:
    """Return all active books in the global sync pool, newest first."""
    timestamp = _now_ms(now_ms)
    conn = get_conn(db_path=db_path)
    try:
        rows = conn.execute(
            """
            SELECT
                s.book_id,
                s.added_by_device_id,
                s.added_by_device_name,
                s.added_at,
                b.title,
                b.author,
                b.primary_format,
                b.file_size
            FROM shelf_sync_books s
            JOIN books b ON b.id = s.book_id
            WHERE b.is_deleted = 0
            ORDER BY s.added_at DESC, s.book_id DESC
            """
        ).fetchall()
        book_ids = [int(row["book_id"]) for row in rows]
        ai_meta = load_ai_meta(conn, book_ids) if book_ids else {}
        books = []
        for row in rows:
            bid = int(row["book_id"])
            clean_title = (ai_meta.get(bid) or {}).get("clean_title") or ""
            books.append(
                {
                    "book_id": bid,
                    "title": clean_title or (row["title"] or ""),
                    "author": row["author"] or "",
                    "format": (row["primary_format"] or "").strip().lower(),
                    "file_size": int(row["file_size"] or 0),
                    "added_by_device_id": row["added_by_device_id"],
                    "added_by_device_name": row["added_by_device_name"],
                    "added_at": int(row["added_at"]),
                }
            )
        return {"ok": True, "server_time": timestamp, "books": books}
    finally:
        conn.close()
