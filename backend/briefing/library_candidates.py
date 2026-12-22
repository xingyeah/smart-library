"""Which library books might be a briefing's suggested ("missing") book: cheap candidates for the exact matcher."""

import logging
import re
import sqlite3
from typing import Any, Dict, List

from zlibfetch.library import LibraryBook, _library_book
from zlibfetch.textnorm import norm_text

logger = logging.getLogger("briefing.library_candidates")

_EN_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "into", "that", "this", "your", "how",
    "why", "what", "when", "who", "are", "was", "but", "not", "you", "other", "new",
})
MAX_TITLE_FRAGMENTS = 12
LIKE_FRAGMENTS_USED = 8
FTS_ROWS_PER_QUERY = 60
LIKE_ROWS = 120


def _item_fragments(item: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    title_en = str(item.get("title_en") or "").strip()
    if title_en:
        en_tokens = [t for t in re.findall(r"[A-Za-z0-9]{3,}", title_en) if t.lower() not in _EN_STOPWORDS]
        if not en_tokens:
            en_tokens = re.findall(r"[A-Za-z0-9]{3,}", title_en)
        out.extend(en_tokens[:3])
    title_zh = str(item.get("title_zh") or "").strip()
    if title_zh:
        out.extend(re.findall(r"[\u4e00-\u9fff]{2,}", title_zh)[:3])
    return out


def _item_fts_queries(item: Dict[str, Any]) -> List[str]:
    queries: List[str] = []
    title_en = str(item.get("title_en") or "").strip()
    if title_en:
        en_tokens = [t for t in re.findall(r"[A-Za-z0-9]{3,}", title_en) if t.lower() not in _EN_STOPWORDS][:3]
        if not en_tokens:
            en_tokens = re.findall(r"[A-Za-z0-9]{3,}", title_en)[:3]
        if en_tokens:
            queries.append(" ".join(f'"{t.replace(chr(34), chr(34) * 2)}"*' for t in en_tokens[:2]))
    title_zh = str(item.get("title_zh") or "").strip()
    if title_zh:
        zh_tokens = re.findall(r"[\u4e00-\u9fff]{2,}", title_zh)[:2]
        if zh_tokens:
            queries.append(" ".join(f'"{t}"*' for t in zh_tokens))
    return queries


def _extract_title_fragments(missing_books: List[Dict[str, Any]]) -> List[str]:
    seen: List[str] = []
    for item in missing_books:
        for tok in _item_fragments(item):
            if tok not in seen:
                seen.append(tok)
    return seen[:MAX_TITLE_FRAGMENTS]


def _fts_rows(conn: Any, fts_expr: str) -> List[Any]:
    """Books matching one FTS expression; [] when the index rejects it (the caller falls back to LIKE)."""
    try:
        return conn.execute(
            "SELECT b.id, b.title, COALESCE(b.subtitle, ''), COALESCE(b.author, '') "
            # CROSS JOIN pins books_fts as the outer loop: older SQLite (macOS 13) otherwise walks books by id
            # for the ORDER BY and re-runs the MATCH per row, which took ~90s per request.
            "FROM books_fts f CROSS JOIN books b ON b.id = f.rowid "
            f"WHERE b.is_deleted = 0 AND books_fts MATCH ? ORDER BY b.id DESC LIMIT {FTS_ROWS_PER_QUERY}",
            (fts_expr,),
        ).fetchall()
    except sqlite3.OperationalError as exc:
        logger.debug("books_fts candidate query skipped, falling back to LIKE: %s", exc)
        return []


def _query_exact_and_fts(conn: Any, norms: List[str], missing_books: List[Dict[str, Any]]) -> Dict[int, LibraryBook]:
    by_id: Dict[int, LibraryBook] = {}
    if norms:
        marks = ",".join("?" for _ in norms)
        for r in conn.execute(
            f"SELECT id, title, COALESCE(subtitle, ''), COALESCE(author, '') FROM books WHERE is_deleted = 0 AND COALESCE(norm_title, '') IN ({marks})",
            norms,
        ).fetchall():
            by_id[int(r[0])] = _library_book(*r)
    fts_exprs = [expr for item in missing_books for expr in _item_fts_queries(item)]
    for r in (row for expr in fts_exprs for row in _fts_rows(conn, expr)):
        by_id[int(r[0])] = _library_book(*r)
    return by_id


def load_candidate_library_books(conn: Any, missing_books: List[Dict[str, Any]]) -> List[LibraryBook]:
    """Query candidate books via norm_title + books_fts without full 20k+ scans on HTTP GET."""
    norms = [norm_text(raw) for item in missing_books for raw in (item.get("title_en"), item.get("title_zh")) if norm_text(raw)]
    frags = _extract_title_fragments(missing_books)
    if not norms and not frags:
        return []
    by_id = _query_exact_and_fts(conn, norms, missing_books)
    if by_id or not frags:
        return list(by_id.values())
    clauses = ["(title LIKE ? OR COALESCE(subtitle, '') LIKE ? OR COALESCE(norm_title, '') LIKE ?)" for _ in frags[:LIKE_FRAGMENTS_USED]]
    params = [v for frag in frags[:LIKE_FRAGMENTS_USED] for v in (f"%{frag}%", f"%{frag}%", f"%{frag.lower()}%")]
    sql = (
        "SELECT id, title, COALESCE(subtitle, ''), COALESCE(author, '') "
        f"FROM books WHERE is_deleted = 0 AND ({' OR '.join(clauses)}) ORDER BY id DESC LIMIT {LIKE_ROWS}"
    )
    return [_library_book(*r) for r in conn.execute(sql, params).fetchall()]
