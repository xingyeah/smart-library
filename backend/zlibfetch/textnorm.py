"""Text normalisation shared by the wishlist parser, the library comparison and zlib candidate scoring."""

import re
import unicodedata
from typing import List, Set, Tuple

from search.hanzi import to_simplified

_NON_WORD = re.compile(r"[^0-9a-z一-鿿]+")
_TITLE_SPLIT = re.compile(r"[:：]")
_NAME_TOKEN = re.compile(r"[a-z]+|[一-鿿]+")
_NUMBER_WORDS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8",
    "nine": "9", "ten": "10", "eleven": "11", "twelve": "12",
}
_NUMBER_WORD = re.compile(r"\b(" + "|".join(_NUMBER_WORDS) + r")\b", re.I)
_NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "md", "phd", "dr"}


def strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def norm_text(text: str) -> str:
    """Lower-case letters, digits and Chinese characters only: punctuation, spacing, accents and script variant gone."""
    return _NON_WORD.sub("", to_simplified(strip_accents(text)).lower())


def fold_number_words(title: str) -> str:
    """'Volume Two' and 'Volume 2' are the same volume: spelled-out numbers become digits, on both sides of a comparison."""
    return _NUMBER_WORD.sub(lambda match: _NUMBER_WORDS[match.group(1).lower()], title or "")


def split_title(title: str) -> Tuple[str, str]:
    """Normalised (main title, subtitle) split at the first colon; the subtitle is '' when there is none."""
    parts = _TITLE_SPLIT.split(title or "", maxsplit=1)
    main = norm_text(parts[0])
    subtitle = norm_text(parts[1]) if len(parts) > 1 else ""
    return (main, subtitle) if main else (subtitle, "")


def _name_tokens(text: str) -> List[str]:
    return _NAME_TOKEN.findall(strip_accents(text or "").lower())


def _surname(name: str) -> str:
    """'Ally Jane "AJ" Ayers' and 'Ayers, Ally Jane' both give 'ayers'."""
    head = name.split(",", maxsplit=1)[0] if "," in name else name
    words = [word for word in _name_tokens(head) if word not in _NAME_SUFFIXES]
    if not words:
        return ""
    return words[0] if "," in name else words[-1]


def authors_overlap(entry_authors: List[str], other_authors_text: str) -> bool:
    """True when some entry author's surname is a word of the other author text, whatever the name order."""
    other_words: Set[str] = set(_name_tokens(other_authors_text))
    return any(_surname(author) in other_words for author in entry_authors if _surname(author))
