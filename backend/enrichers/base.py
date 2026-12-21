import abc
import re
import ssl
import unicodedata
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from search.authors import split_authors
from search.hanzi import to_simplified


@dataclass
class EnrichedBookMeta:
    """Standardized metadata structure returned by external book channel enrichers."""

    source: str
    external_id: str = ""
    rating: float = 0.0  # Normalized to 10.0 scale
    raw_rating: float = 0.0  # Original platform scale (e.g. 5.0)
    votes: int = 0
    description: str = ""
    reviews: List[Dict[str, Any]] = field(default_factory=list)
    cover_url: str = ""
    status: str = "success"  # success, not_found, error

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


MIN_CJK_PREFIX_CHARS = 3  # a shorter Chinese title is too common to be taken as the start of a longer one
MIN_CJK_NAME_SUBSTRING_CHARS = 3  # likewise for a Chinese name held inside a longer one
_BILINGUAL_TITLE = re.compile(r"^[^()]*[\u4e00-\u9fff][^()]*\s\((.*[A-Za-z]{2}.*)\)\s*$")
_UNKNOWN_AUTHORS = {"", "未知作者", "unknown", "佚名"}


def search_title(title: str) -> str:
    """Title to look a book up by: the English original of a '中文 (English)' title, since the Chinese part
    is often a translation made up locally that matches unrelated Chinese books ('领导有方')."""
    m = _BILINGUAL_TITLE.match(title or "")
    return m.group(1).strip() if m else (title or "").strip()


def _norm(text: str) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", to_simplified(text or "").lower())


def _spaced(text: str) -> str:
    """Lower case, simplified, every run of punctuation or space as one space: word and subtitle boundaries kept."""
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", to_simplified(text or "").lower()).strip()


def titles_match(candidate: str, ours: str) -> bool:
    """Same book by title: equal after normalising, or one is the other plus a subtitle that starts at a word or
    punctuation boundary ('Lead Well' is a prefix of 'Lead Well: 5 Mindsets', but 'Tiny' is not of 'Tiny Habits')."""
    a, b = _norm(candidate), _norm(ours)
    if len(a) < 2 or len(b) < 2:
        return False
    if a == b:
        return True
    spaced_a, spaced_b = _spaced(candidate), _spaced(ours)
    shorter, longer = sorted((spaced_a, spaced_b), key=len)
    if longer.startswith(shorter + " "):
        return True
    return (a.startswith(b) or b.startswith(a)) and _is_cjk_prefix(a, b)


def _is_cjk_prefix(a: str, b: str) -> bool:
    """A CJK title has no spaces to mark where a subtitle starts, so a prefix counts when the shorter side is
    CJK and at least MIN_CJK_PREFIX_CHARS long ('三体' alone is too short to be the start of '三体问题')."""
    shorter = a if len(a) <= len(b) else b
    return bool(re.fullmatch(r"[\u4e00-\u9fff]+", shorter)) and len(shorter) >= MIN_CJK_PREFIX_CHARS


def _latin_words(text: str) -> set:
    """Words of three or more letters, accents folded ('Dikötter' is 'dikotter')."""
    folded = "".join(ch for ch in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(ch))
    return {w for w in re.findall(r"[a-z]{3,}", folded.lower())}


def _hanzi_names(text: str) -> set:
    return {"".join(re.findall(r"[\u4e00-\u9fff]", to_simplified(name))) for name in split_authors(text)} - {""}


def authors_match(candidate: str, ours: str) -> bool:
    """True when either author is unknown, else when they are the same person: the Latin names share their words
    (two of them, when both sides give two or more: 'John Smith' is not 'John Doe'), or the Chinese names are the
    same after simplifying, one holding the other with at least three characters."""
    if _norm(candidate) in _UNKNOWN_AUTHORS or _norm(ours) in _UNKNOWN_AUTHORS:
        return True
    words_c, words_o = _latin_words(candidate), _latin_words(ours)
    if words_c and words_o:
        return len(words_c & words_o) >= min(2, len(words_c), len(words_o))
    return any(
        x == y or (min(len(x), len(y)) >= MIN_CJK_NAME_SUBSTRING_CHARS and (x in y or y in x))
        for x in _hanzi_names(candidate) for y in _hanzi_names(ours)
    )


@dataclass
class BookQuery:
    """Encapsulates search parameters for external channel lookups."""

    isbn: str = ""
    title: str = ""
    author: str = ""
    lang: str = "zh-CN"


class BaseBookEnricher(abc.ABC):
    """Abstract interface defining contract for external channel enrichers."""

    source_name: str = "base"

    def __init__(self, timeout_sec: float = 6.0) -> None:
        self.timeout_sec = timeout_sec

    def _get_ssl_context(self) -> Optional[ssl.SSLContext]:
        try:
            import certifi
            return ssl.create_default_context(cafile=certifi.where())
        except Exception:
            return ssl.create_default_context()

    @abc.abstractmethod
    def fetch(self, query: BookQuery) -> Optional[EnrichedBookMeta]:
        """Query the external channel and return standardized EnrichedBookMeta."""
        pass
