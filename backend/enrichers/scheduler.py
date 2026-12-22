import logging
import math
import re
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import database
from config import COVERS_DIR, DB_PATH, MIN_EXTERNAL_VOTES
from enrichers.base import BaseBookEnricher, BookQuery, EnrichedBookMeta, search_title
from enrichers.douban import DoubanBlockedError, DoubanEnricher
from enrichers.google_books import GoogleBooksEnricher
from enrichers.open_library import OpenLibraryEnricher

logger = logging.getLogger("enrichers.scheduler")


# A channel that could not be asked (cooling down, or the request failed), unlike a channel that found nothing
CHANNEL_UNANSWERED = object()
# Marker for a book some channel could not be asked about; it is tried again after this many days
RETRY_STATUS = "retry"
RETRY_UNANSWERED_AFTER_DAYS = 7
IDLE_WAIT_SEC = 60.0  # nothing to enrich, or the last step failed


class CircuitBreakerManager:
    """Manages channel-level circuit breaker cooldowns to prevent cascading stalls."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cooldowns: Dict[str, float] = {}

    def is_available(self, channel: str) -> bool:
        with self._lock:
            deadline = self._cooldowns.get(channel, 0.0)
            return time.time() >= deadline

    def trigger_cooldown(self, channel: str, duration_sec: float = 300.0) -> None:
        with self._lock:
            self._cooldowns[channel] = time.time() + duration_sec
            logger.warning("Circuit breaker tripped for '%s': cooldown %ds", channel, duration_sec)


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def compute_external_bonus(rating: float, votes: int) -> float:
    """Calculate normalized bonus for classic_score based on 10-point scale and vote volume."""
    if rating <= 0.0 or votes < MIN_EXTERNAL_VOTES:
        return 0.0
    vote_weight = math.log10(max(10, min(100000, votes)))
    score_delta = max(0.0, rating - 6.5) * 2.5 + vote_weight * 1.2
    return round(min(25.0, score_delta), 2)


COVER_DOWNLOAD_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
}


def _download_channel_cover(source: str, external_id: str, cover_url: str) -> Optional[str]:
    """Download cover from external channel and return web path."""
    if not (external_id and cover_url):
        return None
    safe_id = re.sub(r"[^a-zA-Z0-9_\-]", "_", external_id)[:40]
    fname = f"ext_{source}_{safe_id}.jpg"
    dest = COVERS_DIR / fname
    if dest.exists() and dest.stat().st_size > 0:
        return f"/covers/{fname}"
    headers = dict(COVER_DOWNLOAD_HEADERS)
    if "douban" in source or "douban" in cover_url:
        headers["Referer"] = "https://book.douban.com/"
    try:
        req = urllib.request.Request(cover_url, headers=headers)
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            content = resp.read()
            if content.startswith((b"\xff\xd8\xff", b"\x89PNG", b"RIFF")):
                dest.write_bytes(content)
                return f"/covers/{fname}"
    except Exception:
        # Download failure is non-fatal; leave cover missing for text fallback
        logging.getLogger(__name__).debug("cover download failed; card falls back to the text placeholder", exc_info=True)
    return None


class MultiSourceSlowEnricher:
    """Adaptive multi-channel slow background daemon enriching ratings, descriptions and reviews."""

    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self.cb = CircuitBreakerManager()
        self.douban = DoubanEnricher()
        self.google_books = GoogleBooksEnricher()
        self.open_library = OpenLibraryEnricher()

    def has_open_channel(self) -> bool:
        """False while every channel is cooling down (offline, all blocked): no book can get an answer then."""
        return any(self.cb.is_available(e.source_name) for e in (self.douban, self.google_books, self.open_library))

    def _select_channel_order(self, lang: str) -> List[BaseBookEnricher]:
        """Route priority based on language."""
        if lang.startswith("zh"):
            return [self.douban, self.google_books, self.open_library]
        # Douban ahead of Open Library: Open Library times out often, and a book it leaves unanswered
        # should still get Douban's answer
        return [self.google_books, self.douban, self.open_library]

    def _attempt_channel_fetch(
        self, enricher: BaseBookEnricher, row: Any, lang: str
    ) -> Any:
        """The channel's answer (a result, or None for a miss), or CHANNEL_UNANSWERED when it is cooling down or
        failed: that is no evidence the book is missing."""
        ch = enricher.source_name
        if not self.cb.is_available(ch):
            return CHANNEL_UNANSWERED
        try:
            query = BookQuery(
                isbn=str(row["isbn"] or ""),
                title=search_title(str(row["title"] or "")),
                author=str(row["author"] or ""),
                lang=lang,
            )
            return enricher.fetch(query)
        except Exception as e:
            logger.warning("Channel '%s' failed for book #%s: %s", ch, row["id"], e)
            cooldown = 600.0 if isinstance(e, DoubanBlockedError) else 300.0
            self.cb.trigger_cooldown(ch, duration_sec=cooldown)
            return CHANNEL_UNANSWERED

    def _update_book_records(self, bid: int, res: EnrichedBookMeta, current_score: float) -> None:
        """Persist metadata to book_external_meta and update books classic score, summary & cover."""
        database.upsert_external_meta(
            self.db_path, book_id=bid, source=res.source, external_id=res.external_id,
            rating=res.rating, raw_rating=res.raw_rating, votes=res.votes,
            description=res.description, reviews=res.reviews, status=res.status,
        )
        conn = database.get_conn(self.db_path)
        try:
            book_row = conn.execute("SELECT classic_score, summary, cover_path FROM books WHERE id = ?", (bid,)).fetchone()
        finally:
            conn.close()

        base_score = float(book_row["classic_score"] or current_score) if book_row else current_score
        new_score = round(min(99.5, max(10.0, base_score + compute_external_bonus(res.rating, res.votes))), 2)
        curr_sum = (book_row["summary"] or "").strip() if book_row else ""
        curr_cover = (book_row["cover_path"] or "").strip() if book_row else ""
        new_cover = curr_cover
        if not curr_cover and res.cover_url:
            new_cover = _download_channel_cover(res.source, res.external_id, res.cover_url) or ""

        with database.write_tx(self.db_path) as conn:
            if len(curr_sum) < 50 and len(res.description) >= 60:
                conn.execute(
                    "UPDATE books SET classic_score = ?, summary = ?, summary_source = ?, cover_path = ? WHERE id = ?",
                    (new_score, res.description, f"ext_{res.source}", new_cover, bid),
                )
            else:
                conn.execute("UPDATE books SET classic_score = ?, cover_path = ? WHERE id = ?", (new_score, new_cover, bid))
        if res.rating > 0:
            from auto_summary_refresher import enqueue_book_summary_refresh

            enqueue_book_summary_refresh(bid)

    def _record_channel_answers(self, row: Any, lang: str, current_score: float) -> Tuple[int, bool, bool]:
        """Ask every channel and store each success. Returns (successes, any channel unanswered, Douban said missing)."""
        success_count = 0
        has_unanswered_channel = False
        douban_said_missing = False
        for enricher in self._select_channel_order(lang):
            res = self._attempt_channel_fetch(enricher, row, lang)
            has_unanswered_channel = has_unanswered_channel or res is CHANNEL_UNANSWERED
            douban_said_missing = douban_said_missing or (res is None and enricher is self.douban)
            if res is not CHANNEL_UNANSWERED and res and res.status == "success":
                self._update_book_records(int(row["id"]), res, current_score)
                success_count += 1
        return success_count, has_unanswered_channel, douban_said_missing

    def enrich_book_row(self, row: Any) -> bool:
        """Process a candidate book row across all applicable channels and aggregate metadata."""
        lang = (row["language"] or "zh-CN").lower()
        current_score = float(row["classic_score"] or 50.0)
        success_count, has_unanswered_channel, douban_said_missing = self._record_channel_answers(
            row, lang, current_score
        )
        if success_count > 0:
            return True
        # not_found is permanent (the book is never picked again), so it needs every channel's answer; without
        # them the book waits RETRY_UNANSWERED_AFTER_DAYS instead of blocking the queue head.
        # Exception: a Chinese-titled book Douban does not know is not worth waiting for the others.
        needs_other_channels = has_unanswered_channel and not (
            douban_said_missing and lang.startswith("zh") and _has_cjk(str(row["title"] or ""))
        )
        database.upsert_external_meta(
            self.db_path,
            book_id=int(row["id"]),
            source="none",
            status=RETRY_STATUS if needs_other_channels else "not_found",
        )
        return False


_slow_enricher_thread: Optional[threading.Thread] = None
_slow_enricher_stop = threading.Event()


def _fetch_next_enrich_candidate(conn) -> Any:
    return conn.execute(
        """
        SELECT b.* FROM books b
        WHERE b.is_anthology = 0 AND b.is_deleted = 0
          AND NOT EXISTS (
              SELECT 1 FROM book_external_meta em
              WHERE em.book_id = b.id
                AND NOT (em.source = 'none' AND em.status = ? AND em.fetched_at < datetime('now', ?))
          )
        ORDER BY b.classic_score DESC, b.id ASC LIMIT 1
        """,
        (RETRY_STATUS, f"-{RETRY_UNANSWERED_AFTER_DAYS} days"),
    ).fetchone()


def stop_background_slow_enricher() -> None:
    """Signal the slow enricher daemon thread to stop."""
    _slow_enricher_stop.set()


def _enrich_next_book(enricher: MultiSourceSlowEnricher, db_path: Path, interval_sec: float) -> float:
    """Enrich the next candidate; returns how long to wait before the next one."""
    if not enricher.has_open_channel():
        # Taking a book now would mark it "retry in 7 days" without asking anyone: an offline night did that
        # to ~7000 books
        return IDLE_WAIT_SEC
    conn = database.get_conn(db_path)
    try:
        row = _fetch_next_enrich_candidate(conn)
    finally:
        conn.close()

    if not row:
        return IDLE_WAIT_SEC
    try:
        enricher.enrich_book_row(row)
    except Exception as e:
        logger.warning("Error during slow enrichment for book #%s: %s", row["id"], e)
    return interval_sec


def _enricher_daemon_loop(enricher: MultiSourceSlowEnricher, db_path: Path, interval_sec: float) -> None:
    time.sleep(15.0)
    while not _slow_enricher_stop.is_set():
        try:
            wait_sec = _enrich_next_book(enricher, db_path, interval_sec)
        except Exception:
            # A locked or full database must not end the thread: nothing would restart it before the next launch
            logger.exception("Slow enricher step failed; retrying in %ds", IDLE_WAIT_SEC)
            wait_sec = IDLE_WAIT_SEC
        _slow_enricher_stop.wait(wait_sec)


def start_background_slow_enricher(interval_sec: float = 4.0, db_path: Path = DB_PATH) -> None:
    """Start low-priority background daemon thread for multi-source slow enrichment."""
    global _slow_enricher_thread
    if _slow_enricher_thread and _slow_enricher_thread.is_alive():
        return

    enricher = MultiSourceSlowEnricher(db_path=db_path)
    _slow_enricher_thread = threading.Thread(
        target=_enricher_daemon_loop,
        args=(enricher, db_path, interval_sec),
        daemon=True,
        name="MultiSourceSlowEnricher",
    )
    _slow_enricher_thread.start()
