"""Is a wishlist book already in the library? Read-only against library.db."""

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from enrichers.base import search_title
from zlibfetch.booklist import BookEntry
from zlibfetch.textnorm import authors_overlap, norm_text, split_title

MIN_PREFIX_CHARS = 8  # a shorter title is too likely to open an unrelated one
MIN_EXACT_TITLE_CHARS = 15  # a long title with its subtitle is one book whoever the wishlist names as author
MIN_PREFIX_RATIO = 0.5  # 'AI Native' is not 'AI Native Software Delivery'
UNKNOWN_AUTHOR = "未知作者"


@dataclass
class LibraryBook:
    """Titles are normalised once at load: comparing 800 wishlist books with 20k library books must stay cheap."""

    book_id: int
    title: str
    author: str
    english_norm: str
    chinese_norm: str
    subtitle_norm: str


@dataclass
class LibraryMatch:
    """`is_confirmed` is True when title and author both agree; otherwise only the title does."""

    book_id: int
    title: str
    is_confirmed: bool


def load_library_books(db_path: Path) -> List[LibraryBook]:
    """Every non-deleted book. Raises sqlite3.Error when the database cannot be opened."""
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT id, title, COALESCE(subtitle, ''), COALESCE(author, '') FROM books WHERE is_deleted = 0"
        ).fetchall()
    finally:
        connection.close()
    return [_library_book(*row) for row in rows]


def _library_book(book_id: int, title: str, subtitle: str, author: str) -> LibraryBook:
    return LibraryBook(
        book_id=book_id,
        title=title,
        author=author,
        english_norm=norm_text(search_title(title)),
        chinese_norm=norm_text(title.split(" (", maxsplit=1)[0]),
        subtitle_norm=norm_text(subtitle),
    )


def _is_title_hit(entry_norm: str, library_norm: str) -> bool:
    if not entry_norm or not library_norm:
        return False
    if entry_norm == library_norm:
        return True
    shorter, longer = sorted((entry_norm, library_norm), key=len)
    is_long_enough = len(shorter) >= MIN_PREFIX_CHARS and len(shorter) / len(longer) >= MIN_PREFIX_RATIO
    return is_long_enough and longer.startswith(shorter)


@dataclass
class _EntryNorms:
    full: str
    main: str
    chinese: str


def _is_name_hit(norms: _EntryNorms, book: LibraryBook) -> bool:
    if _is_title_hit(norms.full, book.english_norm) or _is_title_hit(norms.main, book.english_norm):
        return True
    return bool(norms.chinese) and norms.chinese in (book.chinese_norm, book.subtitle_norm)


def _is_exact_long_title(norms: _EntryNorms, book: LibraryBook) -> bool:
    return len(norms.full) >= MIN_EXACT_TITLE_CHARS and norms.full == book.english_norm


def _has_author_overlap(entry: BookEntry, book: LibraryBook) -> bool:
    if not entry.authors or book.author in ("", UNKNOWN_AUTHOR):
        return False
    return authors_overlap(entry.authors, book.author)


def find_library_match(entry: BookEntry, books: List[LibraryBook]) -> Optional[LibraryMatch]:
    """A confirmed match wins over a title-only one; None when no library title agrees."""
    norms = _EntryNorms(entry.key, split_title(entry.english_title)[0], norm_text(entry.chinese_title))
    title_only: Optional[LibraryMatch] = None
    for book in books:
        if not _is_name_hit(norms, book):
            continue
        if _is_exact_long_title(norms, book) or _has_author_overlap(entry, book):
            return LibraryMatch(book.book_id, book.title, True)
        title_only = title_only or LibraryMatch(book.book_id, book.title, False)
    return title_only
