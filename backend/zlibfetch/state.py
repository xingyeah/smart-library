"""What was decided and done for each wishlist book, so a rerun never repeats a search or a download."""

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

STATUS_IN_LIBRARY = "in_library"
STATUS_MAYBE_IN_LIBRARY = "maybe_in_library"
STATUS_DOWNLOADED = "downloaded"
STATUS_NOT_FOUND = "not_found"
STATUS_NEEDS_REVIEW = "needs_review"
STATUS_FAILED = "failed"
STATUS_NOT_IN_LIBRARY = "not_in_library"  # a person ruled out the library book it matched: search zlib for it
STATUS_PLANNED = "planned"  # dry run only: would be downloaded; never stored

_SCHEMA = """
CREATE TABLE IF NOT EXISTS zlib_books (
    key TEXT PRIMARY KEY,
    english_title TEXT NOT NULL,
    chinese_title TEXT NOT NULL DEFAULT '',
    authors TEXT NOT NULL DEFAULT '[]',
    sources TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    chosen TEXT,
    review TEXT NOT NULL DEFAULT '[]',
    file_path TEXT NOT NULL DEFAULT '',
    library_book TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
)
"""


@dataclass
class StateRecord:
    key: str
    english_title: str
    status: str
    chinese_title: str = ""
    authors: List[str] = field(default_factory=list)
    sources: List[str] = field(default_factory=list)
    attempts: int = 0
    chosen: Optional[Dict[str, Any]] = None
    review: List[Dict[str, Any]] = field(default_factory=list)
    file_path: str = ""
    library_book: str = ""
    note: str = ""


_FIELDS = [
    "key", "english_title", "chinese_title", "authors", "sources", "status", "attempts",
    "chosen", "review", "file_path", "library_book", "note",
]
_JSON_FIELDS = {"authors", "sources", "chosen", "review"}


class StateStore:
    """SQLite file; every save is committed at once so an interrupted run loses nothing."""

    def __init__(self, path: Path):
        self._connection = sqlite3.connect(path)
        self._connection.execute(_SCHEMA)
        self._connection.commit()

    def close(self) -> None:
        self._connection.close()

    def get(self, key: str) -> Optional[StateRecord]:
        row = self._connection.execute(f"SELECT {', '.join(_FIELDS)} FROM zlib_books WHERE key = ?", (key,)).fetchone()
        return self._record_from_row(row) if row else None

    def all_records(self) -> List[StateRecord]:
        rows = self._connection.execute(f"SELECT {', '.join(_FIELDS)} FROM zlib_books ORDER BY updated_at").fetchall()
        return [self._record_from_row(row) for row in rows]

    def save(self, record: StateRecord) -> None:
        values = [json.dumps(getattr(record, name), ensure_ascii=False) if name in _JSON_FIELDS else getattr(record, name)
                  for name in _FIELDS]
        placeholders = ", ".join("?" for _ in _FIELDS)
        updates = ", ".join(f"{name} = excluded.{name}" for name in _FIELDS[1:])
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self._connection.execute(
            f"INSERT INTO zlib_books ({', '.join(_FIELDS)}, updated_at) VALUES ({placeholders}, ?) "
            f"ON CONFLICT(key) DO UPDATE SET {updates}, updated_at = excluded.updated_at",
            (*values, timestamp),
        )
        self._connection.commit()

    @staticmethod
    def _record_from_row(row: tuple) -> StateRecord:
        values = {name: json.loads(value) if name in _JSON_FIELDS else value for name, value in zip(_FIELDS, row)}
        return StateRecord(**values)
