"""Z-Library search results: parsing, grading against a wishlist book, and choosing the file to download."""

import re
from dataclasses import dataclass
from enum import IntEnum
from typing import Any, Dict, List, Optional

from zlibfetch.booklist import BookEntry
from zlibfetch.textnorm import authors_overlap, fold_number_words, norm_text, split_title

ENGLISH = "english"
# Best first; the same order picks the file when several editions qualify
FORMAT_PRIORITY = {"epub": 4, "azw3": 3, "mobi": 2, "pdf": 1}
WEAK_TITLE_WORD_SHARE = 0.6
MIN_DISTINCT_SUBTITLE_CHARS = 25  # a subtitle this long names the book even when the main title was reworded
_SIZE_UNITS = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3}
_SIZE_TEXT = re.compile(r"([\d.]+)\s*([KMG]?B)", re.I)
_WORD = re.compile(r"[a-z0-9]+")


class Grade(IntEnum):
    """How well a candidate fits the wishlist book; only HIGH is downloaded without asking."""

    NONE = 0
    WEAK = 1
    TITLE_ONLY = 2
    HIGH = 3


@dataclass
class Candidate:
    zlib_id: str
    name: str
    authors: List[str]
    year: str
    extension: str
    size_bytes: int
    language: str = "English"

    def to_dict(self) -> Dict[str, Any]:
        return dict(self.__dict__)

    @staticmethod
    def from_dict(raw: Dict[str, Any]) -> "Candidate":
        return Candidate(**raw)


def parse_size(text: str) -> int:
    match = _SIZE_TEXT.search(text or "")
    if not match:
        return 0
    return int(float(match.group(1)) * _SIZE_UNITS[match.group(2).upper()])


def candidate_from_search_row(row: Dict[str, Any]) -> Candidate:
    return Candidate(
        zlib_id=str(row.get("id", "")),
        name=str(row.get("name", "")),
        authors=[str(author) for author in row.get("authors") or []],
        year=str(row.get("year", "")),
        extension=str(row.get("extension", "")).lower(),
        size_bytes=parse_size(str(row.get("size", ""))),
        language=str(row.get("language", "")),
    )


def _is_same_title(entry: BookEntry, candidate: Candidate) -> bool:
    entry_title, candidate_title = fold_number_words(entry.english_title), fold_number_words(candidate.name)
    if norm_text(candidate_title) == norm_text(entry_title):
        return True
    entry_main, entry_sub = split_title(entry_title)
    candidate_main, candidate_sub = split_title(candidate_title)
    if _is_reworded_main_title(entry_main, candidate_main) and _share_distinct_subtitle(entry_sub, candidate_sub):
        return True
    if not entry_main or entry_main != candidate_main:
        return False
    # A subtitle one side lacks or shortens is the same book; two different subtitles are not
    return not (entry_sub and candidate_sub) or entry_sub.startswith(candidate_sub) or candidate_sub.startswith(entry_sub)


def _is_reworded_main_title(entry_main: str, candidate_main: str) -> bool:
    """'Steve Jobs' inside 'Steve Jobs in Exile' counts; 'Volume 2' against 'Volume 3' does not."""
    shorter, longer = sorted((entry_main, candidate_main), key=len)
    return bool(shorter) and shorter in longer


def _share_distinct_subtitle(entry_sub: str, candidate_sub: str) -> bool:
    shorter, longer = sorted((entry_sub, candidate_sub), key=len)
    return len(shorter) >= MIN_DISTINCT_SUBTITLE_CHARS and shorter in longer


def _is_similar_title(entry: BookEntry, candidate: Candidate) -> bool:
    entry_words = set(_WORD.findall(norm_words(entry.english_title.split(":")[0])))
    candidate_words = set(_WORD.findall(norm_words(candidate.name.split(":")[0])))
    if not entry_words or not candidate_words:
        return False
    return len(entry_words & candidate_words) / len(entry_words | candidate_words) >= WEAK_TITLE_WORD_SHARE


def norm_words(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower())


def grade_candidate(entry: BookEntry, candidate: Candidate) -> Grade:
    """HIGH needs the same title, a shared author surname and a known author on the wishlist side."""
    if candidate.language.lower() != ENGLISH or candidate.extension not in FORMAT_PRIORITY:
        return Grade.NONE
    has_author = bool(entry.authors) and authors_overlap(entry.authors, " ".join(candidate.authors))
    if _is_same_title(entry, candidate):
        return Grade.HIGH if has_author else Grade.TITLE_ONLY
    if has_author and _is_similar_title(entry, candidate):
        return Grade.WEAK
    return Grade.NONE


def _preference(candidate: Candidate) -> tuple:
    return (FORMAT_PRIORITY[candidate.extension], candidate.size_bytes)


def pick_best(candidates: List[Candidate]) -> Optional[Candidate]:
    """Best format first (epub, azw3, mobi, pdf), then the largest file."""
    return max(candidates, key=_preference, default=None)


def rank_for_review(entry: BookEntry, candidates: List[Candidate], limit: int) -> List[Candidate]:
    """Up to `limit` distinct near-misses, best grade first."""
    graded = [(grade_candidate(entry, candidate), candidate) for candidate in candidates]
    near = [pair for pair in graded if pair[0] > Grade.NONE]
    near.sort(key=lambda pair: (pair[0], _preference(pair[1])), reverse=True)
    unique: Dict[str, Candidate] = {}
    for _, candidate in near:
        unique.setdefault(candidate.zlib_id, candidate)
    return list(unique.values())[:limit]
