"""Reads the wishlist markdown: one table per source article, books deduplicated across articles."""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from search.authors import split_authors
from zlibfetch.textnorm import norm_text

UNRECOGNISED_SECTION_HEADING = "## 待确认"
BOOK_TABLE_CELL_COUNT = 6
EMPTY_CELLS = {"", "—", "-"}
HEADER_FIRST_CELL = "英文名"
_PARENTHETICAL_TITLE = re.compile(r"[（(]([^（）()]*)[）)]")
_LATIN_RUN = re.compile(r"[A-Za-z]{3}")
_CHINESE = re.compile(r"[一-鿿]")


@dataclass
class BookEntry:
    """One wanted book. `key` is the identity used in the state database."""

    english_title: str
    chinese_title: str
    authors: List[str]
    sources: List[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return norm_text(self.english_title)


@dataclass
class ParsedBookList:
    entries: List[BookEntry]
    skipped_without_english_title: int


def _english_title_of(cell: str) -> Optional[str]:
    """The English name from the first column; '中文（English）' cells yield the part in brackets."""
    if not _CHINESE.search(cell):
        return cell if _LATIN_RUN.search(cell) else None
    for inner in _PARENTHETICAL_TITLE.findall(cell):
        if _LATIN_RUN.search(inner) and not _CHINESE.search(inner):
            return inner.strip()
    return None


def _split_row(line: str) -> List[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _is_book_row(line: str) -> bool:
    return line.startswith("| ") and not line.startswith("| ---") and not line.startswith(f"| {HEADER_FIRST_CELL}")


def _merge(existing: BookEntry, duplicate: BookEntry) -> None:
    for author in duplicate.authors:
        if author not in existing.authors:
            existing.authors.append(author)
    existing.sources.extend(source for source in duplicate.sources if source not in existing.sources)


def _entry_from_cells(cells: List[str]) -> Optional[BookEntry]:
    english_title = _english_title_of(cells[0])
    if english_title is None:
        return None
    authors = [] if cells[2] in EMPTY_CELLS else split_authors(cells[2])
    return BookEntry(english_title, cells[1], authors, [cells[3]] if cells[3] else [])


def merge_entries(entries: Iterable[BookEntry]) -> List[BookEntry]:
    """Each book once, in order of first appearance, with the authors and sources of all its rows."""
    merged: Dict[str, BookEntry] = {}
    for entry in entries:
        if entry.key in merged:
            _merge(merged[entry.key], entry)
        else:
            merged[entry.key] = entry
    return list(merged.values())


def parse_book_list(path: Path) -> ParsedBookList:
    """Book rows of every article table in file order. Raises OSError when the file cannot be read."""
    entries: List[BookEntry] = []
    skipped = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith(UNRECOGNISED_SECTION_HEADING):
            break
        if not _is_book_row(line):
            continue
        cells = _split_row(line)
        entry = _entry_from_cells(cells) if len(cells) == BOOK_TABLE_CELL_COUNT else None
        if entry is None:
            skipped += 1
        else:
            entries.append(entry)
    return ParsedBookList(merge_entries(entries), skipped)
