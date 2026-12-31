"""Keeps KOReader at the same place as the library's own reader pages.

KOReader sends what it knows about each of its books and gets back what the library knows. The place read last wins,
and so does the latest "finished" mark.
"""

import calendar
import json
import os
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from auto_summary_refresher import enqueue_book_summary_refresh
from database import get_conn, write_tx
from reading_position import EpubPlace, SavedPlace, epub_place, save_place, saved_epub_place, saved_pdf_place

MAX_SYNC_BOOKS = 200
MS = 1000
FINISHED = "read"
READING = "reading"
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


class SyncError(ValueError):
    """The posted books are malformed; nothing was written."""


@dataclass(frozen=True)
class SyncItem:
    """One book as KOReader knows it. Times are seconds since 1970, 0 for never."""

    book_id: int
    file_size: int
    read_at: float
    place: Optional[Dict[str, Any]]  # only sent when KOReader has read on
    is_finished: Optional[bool]  # only sent when it has changed in KOReader
    marked_at: float


def _seconds(value: Any) -> float:
    """Milliseconds from another clock; a time in the future would win for ever, so it counts as now."""
    return min(max(0.0, float(value or 0) / MS), time.time())


def _parse_place(place: Any) -> Optional[Dict[str, Any]]:
    if place is None:
        return None
    if not isinstance(place, dict):
        raise SyncError("place must be an object")
    if place.get("page"):
        return {"page": max(1, int(place["page"])), "pages": max(0, int(place.get("pages") or 0))}
    if not place.get("source"):
        raise SyncError("place needs a page or a source")
    return {"source": str(place["source"]), "text": str(place.get("text") or ""),
            "offset": min(1.0, max(0.0, float(place.get("offset") or 0)))}


def parse_items(items: Any) -> List[SyncItem]:
    if not isinstance(items, list) or not 0 < len(items) <= MAX_SYNC_BOOKS:
        raise SyncError(f"books must be a list of 1 to {MAX_SYNC_BOOKS}")
    try:
        return [SyncItem(book_id=int(item["id"]), file_size=int(item["size"]), read_at=_seconds(item.get("read_at")),
                         place=_parse_place(item.get("place")), is_finished=item.get("is_finished"),
                         marked_at=_seconds(item.get("marked_at"))) for item in items]
    except (KeyError, TypeError, AttributeError) as error:
        raise SyncError(f"malformed book: {error!r}") from error


def _load_rows(book_ids: List[int]) -> Dict[int, Any]:
    conn = get_conn()
    try:
        marks = ",".join("?" for _ in book_ids)
        rows = conn.execute(f"SELECT * FROM books WHERE is_deleted = 0 AND id IN ({marks})", book_ids).fetchall()
        return {row["id"]: row for row in rows}
    finally:
        conn.close()


def _is_same_file(row: Any, size: int) -> bool:
    """In another library, the same number is another book."""
    if row["file_size"] == size:
        return True
    paths = [path for path in (row["archived_path"], row["primary_path"]) if path and os.path.exists(path)]
    return any(os.path.getsize(path) == size for path in paths)


def _to_saved(row: Any, place: Dict[str, Any]) -> Optional[SavedPlace]:
    if "page" in place:
        return saved_pdf_place(place["page"], place["pages"])
    return saved_epub_place(row, EpubPlace(**place))


def _as_text(seconds: float) -> str:
    return time.strftime(TIME_FORMAT, time.gmtime(seconds))


def _as_seconds(text: Optional[str]) -> int:
    return calendar.timegm(time.strptime(text, TIME_FORMAT)) if text else 0


def _apply(conn: Any, item: SyncItem, saved: Optional[SavedPlace]) -> bool:
    """Returns whether the book has been read on."""
    is_saved = saved is not None and save_place(conn, item.book_id, saved.read_at(_as_text(item.read_at)))
    if item.is_finished is not None:
        # Taking the mark away says nothing about a book that is not finished here
        conn.execute(
            "UPDATE books SET reading_status = ?, marked_at = ? "
            "WHERE id = ? AND (marked_at IS NULL OR marked_at <= ?) AND (? OR reading_status = ?)",
            (FINISHED if item.is_finished else READING, _as_text(item.marked_at), item.book_id,
             _as_text(item.marked_at), item.is_finished, FINISHED),
        )
    return is_saved


def _to_place(row: Any) -> Optional[Dict[str, Any]]:
    position = json.loads(row["read_pos"]) if row["read_pos"] else {}
    if position.get("pdf_page"):
        return {"page": position["pdf_page"]}
    place = epub_place(row, position) if row["primary_format"] == "epub" and position else None
    return {"source": place.source, "text": place.text, "offset": place.offset} if place else None


def _describe(row: Any, item: SyncItem) -> Dict[str, Any]:
    read_at = _as_seconds(row["last_opened_at"])
    answer = {"id": item.book_id, "progress": row["read_progress"], "read_at": read_at * MS,
              "is_finished": row["reading_status"] == FINISHED}
    # KOReader counts in whole seconds as well, see TIME_FORMAT
    if read_at > int(item.read_at):
        answer["place"] = _to_place(row)
    return answer


def sync_books(items: List[SyncItem]) -> List[Dict[str, Any]]:
    """Saves what is newer in KOReader. Returns {id, progress, read_at, is_finished} for each book, with `place` when
    it has been read elsewhere since; {id, is_unknown} for one that is not in this library."""
    ids = [item.book_id for item in items]
    rows = _load_rows(ids)
    known = [item for item in items if item.book_id in rows and _is_same_file(rows[item.book_id], item.file_size)]
    changed = [(item, _to_saved(rows[item.book_id], item.place) if item.place and item.read_at else None)
               for item in known if item.place or item.is_finished is not None]
    if changed:
        with write_tx(conn_factory=get_conn) as conn:
            read_ids = [item.book_id for item, saved in changed if _apply(conn, item, saved)]
        for book_id in read_ids:
            enqueue_book_summary_refresh(book_id)
        rows = _load_rows(ids)
    known_ids = {item.book_id for item in known}
    return [_describe(rows[item.book_id], item) if item.book_id in known_ids and item.book_id in rows
            else {"id": item.book_id, "is_unknown": True} for item in items]
