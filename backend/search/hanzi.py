"""Traditional → simplified Chinese through the system ICU transform (CoreFoundation), for search keys only."""

import ctypes
import ctypes.util
import functools
import logging
import sys
from typing import Any, Dict, List, Optional

CF_UTF8 = 0x08000100
ICU_TRANSFORM_ID = "Traditional-Simplified"
LOGGER = logging.getLogger(__name__)


def _bind_core_foundation(cf: Any) -> None:
    cf.CFStringCreateWithBytes.restype = ctypes.c_void_p
    cf.CFStringCreateWithBytes.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32, ctypes.c_bool]
    cf.CFStringCreateMutableCopy.restype = ctypes.c_void_p
    cf.CFStringCreateMutableCopy.argtypes = [ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p]
    cf.CFStringTransform.restype = ctypes.c_bool
    cf.CFStringTransform.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool]
    cf.CFStringGetLength.restype = ctypes.c_long
    cf.CFStringGetLength.argtypes = [ctypes.c_void_p]
    cf.CFStringGetMaximumSizeForEncoding.restype = ctypes.c_long
    cf.CFStringGetMaximumSizeForEncoding.argtypes = [ctypes.c_long, ctypes.c_uint32]
    cf.CFStringGetCString.restype = ctypes.c_bool
    cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
    cf.CFRelease.restype = None
    cf.CFRelease.argtypes = [ctypes.c_void_p]


def _load_core_foundation() -> Optional[Any]:
    """CoreFoundation, or None off macOS or when it cannot be loaded (search then keeps traditional text as is)."""
    if sys.platform != "darwin":
        return None
    path = ctypes.util.find_library("CoreFoundation")
    if not path:
        return None
    try:
        cf = ctypes.CDLL(path)
        _bind_core_foundation(cf)
    except (OSError, AttributeError):
        LOGGER.warning("CoreFoundation unavailable; traditional-Chinese queries are not simplified", exc_info=True)
        return None
    return cf


def _create_cf_string(text: str) -> Optional[int]:
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError:
        return None
    return _CF.CFStringCreateWithBytes(None, data, len(data), CF_UTF8, False)


_CF = _load_core_foundation()
_TRANSFORM = _create_cf_string(ICU_TRANSFORM_ID) if _CF else None


def _read_cf_string(cf_string: int) -> Optional[str]:
    size = _CF.CFStringGetMaximumSizeForEncoding(_CF.CFStringGetLength(cf_string), CF_UTF8) + 1
    buffer = ctypes.create_string_buffer(size)
    if not _CF.CFStringGetCString(cf_string, buffer, size, CF_UTF8):
        return None
    return buffer.value.decode("utf-8")


# GB2312 characters the ICU table rewrites that are traditional-only in current use; the other 11 it rewrites are
# standard simplified (俱乐部, 著作, 乾坤, 大阪, 哪吒, 摔跤) and must stay.
TRADITIONAL_IN_GB2312 = frozenset("後於麽夥徵菸摺")


def _is_simplified_form(char: str) -> bool:
    if char in TRADITIONAL_IN_GB2312:
        return False
    try:
        char.encode("gb2312")
    except UnicodeEncodeError:
        return False
    return True


@functools.lru_cache(maxsize=4096)
def to_simplified(text: str) -> str:
    """`text` with traditional characters made simplified; unchanged where the system transform is unavailable.

    Only characters outside GB2312 (plus TRADITIONAL_IN_GB2312) are converted: the ICU table also rewrites some
    standard simplified characters (俱乐部 → 具乐部).
    """
    if all(_is_simplified_form(char) for char in text):
        return text
    return "".join(char if _is_simplified_form(char) else _transform_icu(char) for char in text)


def to_traditional(text: str) -> str:
    """`text` in traditional characters, for adding search variants only: one simplified character can stand for
    several traditional ones (发 → 發/髮), so the result is one likely spelling, never a replacement."""
    return _transform_icu(text, reverse=True)


@functools.lru_cache(maxsize=4096)
def _transform_icu(text: str, reverse: bool = False) -> str:
    # A NUL would end the C string read back, dropping the rest of the query
    if not text or _CF is None or not _TRANSFORM or "\x00" in text:
        return text
    source = _create_cf_string(text)
    if not source:
        return text
    mutable = None
    try:
        mutable = _CF.CFStringCreateMutableCopy(None, 0, source)
        if not mutable or not _CF.CFStringTransform(mutable, None, _TRANSFORM, reverse):
            LOGGER.debug("ICU %s transform failed", ICU_TRANSFORM_ID)
            return text
        return _read_cf_string(mutable) or text
    finally:
        _CF.CFRelease(source)
        if mutable:
            _CF.CFRelease(mutable)


def _is_cjk_char(ch: str) -> bool:
    return "\u4e00" <= ch <= "\u9fff" or "\u3400" <= ch <= "\u4dbf"


def _is_traditional_form(ch: str) -> bool:
    try:
        ch.encode("big5")
        return True
    except UnicodeEncodeError:
        return False


def _build_trad_char_map(reference: str) -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    for ch in reference:
        simp = to_simplified(ch)
        if simp != ch and simp not in mapping:
            mapping[simp] = ch
    return mapping


def preserve_script(proposed: str, reference: str, fallback: str = "") -> str:
    """Keep `proposed` in the same Chinese script (Simplified vs Traditional) as `reference`."""
    if not proposed or not reference:
        return proposed
    trad_map = _build_trad_char_map(reference)
    if not trad_map:
        if any(_is_cjk_char(ch) for ch in reference):
            return to_simplified(proposed)
        return proposed

    restored = "".join(
        trad_map[ch]
        if ch in trad_map
        else (_transform_icu(ch, reverse=True) if _is_cjk_char(ch) and not _is_traditional_form(ch) else ch)
        for ch in proposed
    )
    if fallback and to_simplified(fallback) != fallback and to_simplified(restored) == restored:
        return fallback
    return restored


def original_spelling(term: str, original: str, simplified: str) -> str:
    """The span of `original` that `term` (found in `simplified`) came from; '' when it is not there or is unchanged."""
    start = simplified.lower().find(term.lower())
    if start < 0:
        return ""
    variant = original[start:start + len(term)]
    return "" if variant.lower() == term.lower() else variant


def _variants(terms: List[str], original: str, simplified: str) -> List[str]:
    found = (original_spelling(term, original, simplified) for term in terms)
    return list(dict.fromkeys(v for v in found if v and v not in terms))


def with_traditional_variants(intent: Dict[str, Any], original: str, simplified: str) -> Dict[str, Any]:
    """Adds the original spellings of the query's terms, title and exclusions (the transform keeps one char per char).

    Variants go first in `synonym_terms`: callers read only its head ([:6]), and a variant is what finds books
    written in traditional script.
    """
    if len(original) != len(simplified):
        return intent
    variants = _variants(intent["primary_terms"], original, simplified)
    merged = variants + [s for s in intent["synonym_terms"] if s not in variants]
    intent["synonym_terms"] = merged
    if "expanded_terms" in intent:
        intent["expanded_terms"] = merged
    intent["negative_terms"] = intent["negative_terms"] + _variants(intent["negative_terms"], original, simplified)
    title = intent.get("explicit_title") or ""
    intent["explicit_title_variant"] = original_spelling(title, original, simplified) if title else ""
    return intent
