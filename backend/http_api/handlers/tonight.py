import logging
from typing import Any, Dict, List

from database import get_conn
from http_api.responses import send_json
from search.shelf import attach_ai_meta, format_book_row
from search_history import SearchHistoryError
from skips import SkipError, record_skip, undo_skip
from tonight_search import TonightSearchError, record_search_want, reset_search, tonight_search, undo_search_want
from http_api.handlers.books import get_similar_books
from skips import recently_skipped_ids
from tonight import (
    SIMILAR_POOL, TONIGHT_PICKS, continue_reading_row, other_reading_count, similar_picks, tonight_picks,
)

logger = logging.getLogger("http_api.tonight")

MAX_SEEN_IDS = 500


def _seen_ids(raw: str) -> List[int]:
    """The book ids of a comma-separated `seen` parameter; anything that is not a number is left out."""
    ids = [int(part) for part in raw.split(",") if part.strip().isdigit()]
    return ids[:MAX_SEEN_IDS]


def _similar_to_current(conn: Any, current: Dict[str, Any], excluded: List[int]) -> List[Dict[str, Any]]:
    """The books nearest to the one being read; a failed vector search leaves the picks to the interests alone."""
    try:
        neighbours = get_similar_books(int(current["id"]), top_k=SIMILAR_POOL)
    except Exception:
        logger.exception("Similar books failed: book_id=%s", current["id"])
        return []
    left_out = set(excluded) | recently_skipped_ids()
    return similar_picks(conn, current, [book for book in neighbours if int(book["id"]) not in left_out])


def handle_get_tonight(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """GET /api/tonight[?seen=1,2,3]: {continue, other_reading, picks}. `seen` lists the picks already shown, so
    'another batch' brings new books; `continue` and `other_reading` are only worth asking for on the first batch.
    The first picks are the books nearest to the one being read, the rest come from the interests."""
    seen = _seen_ids((qs.get("seen") or [""])[0])
    conn = get_conn()
    try:
        row = continue_reading_row(conn)
        current = attach_ai_meta([format_book_row(row)], conn)[0] if row else None
        other = other_reading_count(conn, current is not None)
        excluded = seen + ([int(current["id"])] if current else [])
        similar = _similar_to_current(conn, current, excluded) if current else []
    finally:
        conn.close()
    shown = excluded + [int(book["id"]) for book in similar]
    picks = similar + tonight_picks(shown, TONIGHT_PICKS - len(similar))
    send_json(handler, {"continue": current, "other_reading": other, "picks": picks})


def _body_book_id(body: Dict[str, Any]) -> int:
    book_id = body.get("book_id")
    if not isinstance(book_id, int) or isinstance(book_id, bool):
        raise SkipError("book_id must be an integer")
    return book_id


def handle_post_skip(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """POST /api/skips: {book_id, context: 'tonight' | 'search', query?}. Keeps the skip."""
    try:
        record_skip(_body_book_id(body), str(body.get("context") or ""), str(body.get("query") or ""))
    except SkipError as error:
        send_json(handler, {"error": str(error)}, 400)
        return
    send_json(handler, {"ok": True})


def handle_post_skip_undo(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """POST /api/skips/undo: {book_id}. Takes back the latest skip of the book."""
    try:
        send_json(handler, {"ok": undo_skip(_body_book_id(body))})
    except SkipError as error:
        send_json(handler, {"error": str(error)}, 400)


BAD_REQUEST_ERRORS = (SearchHistoryError, TonightSearchError, SkipError)


def handle_post_tonight_search(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """POST /api/tonight/search: {query}. The next batch for the sentence: {query, items, exhausted}."""
    try:
        send_json(handler, tonight_search(body.get("query")))
    except BAD_REQUEST_ERRORS as error:
        send_json(handler, {"error": str(error)}, 400)


def handle_post_tonight_search_reset(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """POST /api/tonight/search/reset: {query}. Brings the sentence's skipped books back."""
    try:
        reset_search(body.get("query"))
    except BAD_REQUEST_ERRORS as error:
        send_json(handler, {"error": str(error)}, 400)
        return
    send_json(handler, {"ok": True})


def handle_post_search_want(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """POST /api/tonight/search/want: {book_id, query}. Keeps that the book was wanted from that sentence."""
    try:
        record_search_want(_body_book_id(body), body.get("query"))
    except BAD_REQUEST_ERRORS as error:
        send_json(handler, {"error": str(error)}, 400)
        return
    send_json(handler, {"ok": True})


def handle_post_search_want_undo(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """POST /api/tonight/search/want/undo: {book_id}. Takes back the latest want record of the book."""
    try:
        send_json(handler, {"ok": undo_search_want(_body_book_id(body))})
    except BAD_REQUEST_ERRORS as error:
        send_json(handler, {"error": str(error)}, 400)
