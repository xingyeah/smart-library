"""The place a book is open at: how it is saved, and how it is found again in the text of an EPUB chapter.

A place is a chapter and how far down it the reader is. Apps lay out a chapter differently, so the first words on the
screen are kept with it; where they are found, they are exact.
"""

import json
import os
import re
import zipfile
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Optional

from book_reader.epub import build_epub_structure
from book_reader.payload import cache_get, cache_put
from ebook_parser import strip_html
from ebook_parser.safe_io import safe_zip_read

MAX_TEXT_CHARS = 200
MAX_LABEL_CHARS = 80
# Pieces of the words are tried one by one: a note or an image may split them in one app and not in the other
PIECE_CHARS = 40
PIECE_STARTS = (0, 20, 40)
MIN_PIECE_CHARS = 8

_INVISIBLE = re.compile(r"[\s\u00ad\u200b\ufeff]+")


@dataclass(frozen=True)
class SavedPlace:
    """What books.read_pos, read_progress and last_opened_at hold; `progress` None keeps the saved one."""

    position: Dict[str, Any]
    progress: Optional[float]
    opened: str = ""  # UTC, as SQLite writes it

    def read_at(self, opened: str) -> "SavedPlace":
        return replace(self, opened=opened)


@dataclass(frozen=True)
class EpubPlace:
    """A place as an app that opens the EPUB file itself knows it: the chapter's file, not its number."""

    source: str
    text: str
    offset: float


def _squeeze(text: str) -> str:
    return _INVISIBLE.sub("", text)


def find_share(chapter_text: str, words: str, near: float) -> Optional[float]:
    """How far into the chapter `words` are, 0 to 1; the occurrence closest to the share `near` if there are
    several. None when they are not there."""
    text, wanted = _squeeze(chapter_text), _squeeze(words)
    for start in PIECE_STARTS:
        piece = wanted[start:start + PIECE_CHARS]
        if len(piece) < MIN_PIECE_CHARS:
            break
        found = [match.start() for match in re.finditer(re.escape(piece), text)]
        if found:
            closest = min(found, key=lambda index: abs(index - near * len(text)))
            return max(0, closest - start) / len(text)
    return None


def _readable_path(row: Any) -> Optional[str]:
    return next((path for path in (row["archived_path"], row["primary_path"]) if path and os.path.exists(path)), None)


def _chapters(row: Any, path: str) -> List[Dict[str, Any]]:
    return build_epub_structure(int(row["id"]), path, cache_get, cache_put)["chapters"]


def _chapter_of(chapters: List[Dict[str, Any]], source: str) -> Optional[Dict[str, Any]]:
    return next((c for c in chapters if c["file"] == source or c["file"].endswith("/" + source)), None)


def saved_epub_place(row: Any, place: EpubPlace) -> Optional[SavedPlace]:
    """`place` as the reader page saves it. None when the book's file is out of reach or has no such chapter."""
    path = _readable_path(row)
    chapters = _chapters(row, path) if path else []
    chapter = _chapter_of(chapters, place.source)
    if not path or not chapter:
        return None
    with zipfile.ZipFile(path) as epub:
        text = strip_html(safe_zip_read(epub, chapter["file"]).decode("utf-8", errors="ignore"))
    share = find_share(text, place.text, place.offset)
    offset = place.offset if share is None else share
    total = sum(c["chars"] for c in chapters)
    before = sum(c["chars"] for c in chapters[:chapter["index"]])
    progress = min(1.0, (before + offset * chapter["chars"]) / total) if total else None
    position = {"chapter_idx": chapter["index"], "offset": round(offset, 5), "pdf_page": None,
                "label": chapter["title"][:MAX_LABEL_CHARS], "text": place.text[:MAX_TEXT_CHARS]}
    return SavedPlace(position, progress)


def saved_pdf_place(page: int, page_count: int) -> SavedPlace:
    position = {"chapter_idx": 0, "offset": 0.0, "pdf_page": page, "label": f"P.{page}", "text": ""}
    return SavedPlace(position, min(1.0, page / page_count) if page_count else None)


def epub_place(row: Any, position: Dict[str, Any]) -> Optional[EpubPlace]:
    """The reverse of `saved_epub_place`."""
    path = _readable_path(row)
    chapters = _chapters(row, path) if path else []
    index = int(position.get("chapter_idx") or 0)
    if index >= len(chapters):
        return None
    return EpubPlace(chapters[index]["file"], str(position.get("text") or ""), float(position.get("offset") or 0))


def _with_known_text(conn: Any, book_id: int, position: Dict[str, Any]) -> Dict[str, Any]:
    """A page that has just opened the book at its saved place knows no words yet: those saved still fit."""
    if position.get("text"):
        return position
    row = conn.execute("SELECT read_pos FROM books WHERE id = ?", (book_id,)).fetchone()
    try:
        saved = json.loads(row["read_pos"]) if row and row["read_pos"] else {}
    except ValueError:
        saved = {}
    is_same = all(saved.get(key) == position.get(key) for key in ("chapter_idx", "offset", "pdf_page"))
    return {**position, "text": saved.get("text") or ""} if is_same else position


def save_place(conn: Any, book_id: int, place: SavedPlace) -> bool:
    """Saves the place unless the book has been read since `place.opened`."""
    opened = place.opened
    position = _with_known_text(conn, book_id, place.position)
    cursor = conn.execute(
        "UPDATE books SET last_opened_at = ?, read_progress = COALESCE(?, read_progress), read_pos = ?, "
        # Opening a book that was not being read marks it as reading: that is a mark, made at this opening.
        # Listed before reading_status so the CASE sees the status as it was (SQLite evaluates SET in order
        # against the old row either way)
        "marked_at = CASE WHEN reading_status IN ('read', 'reading') THEN marked_at ELSE ? END, "
        "reading_status = CASE WHEN reading_status IN ('read', 'reading') THEN reading_status ELSE 'reading' END "
        "WHERE id = ? AND (last_opened_at IS NULL OR last_opened_at <= ?)",
        (opened, place.progress, json.dumps(position, ensure_ascii=False), opened, book_id, opened),
    )
    return cursor.rowcount > 0
