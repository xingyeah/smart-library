"""Cross-day topic thread aggregation and deterministic evolution diff over daily_briefings."""

import datetime
import json
from typing import Any, Dict, List

DEFAULT_THREAD_DAYS = 30
MAX_THREAD_DAYS = 180


def normalize_thread_key(thread_key: Any, topic: Any) -> str:
    """Resolve canonical grouping key using thread_key when present, else normalized topic."""
    raw_key = str(thread_key or "").strip().lower()
    if raw_key:
        return raw_key
    return str(topic or "").strip().lower()


def _parse_payload(raw_json: Any) -> Dict[str, Any]:
    try:
        parsed = json.loads(str(raw_json or "{}"))
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _load_recent_rows(conn: Any, cutoff_date: str) -> List[Any]:
    return conn.execute(
        """
        SELECT db.run_id, db.brief_date, db.slot_index, db.slot_type, db.topic, db.thread_key, db.payload_json
        FROM daily_briefings db
        JOIN (
            SELECT brief_date, MAX(run_id) AS latest_run_id
            FROM daily_briefings
            WHERE brief_date >= ?
            GROUP BY brief_date
        ) latest
          ON db.brief_date = latest.brief_date AND db.run_id = latest.latest_run_id
        ORDER BY db.brief_date ASC, db.slot_index ASC
        """,
        (cutoff_date,),
    ).fetchall()


def _entry_from_row(row: Any) -> Dict[str, Any]:
    payload = _parse_payload(row["payload_json"])
    books = payload.get("books") if isinstance(payload.get("books"), list) else []
    sources = payload.get("sources") if isinstance(payload.get("sources"), list) else []
    book_titles = [str(b.get("title") or "").strip() for b in books if isinstance(b, dict) and b.get("title")]
    return {
        "brief_date": str(row["brief_date"]),
        "run_id": int(row["run_id"]),
        "slot_index": int(row["slot_index"]),
        "slot_type": str(row["slot_type"] or "interest"),
        "domain": str(payload.get("domain") or ""),
        "topic": str(row["topic"] or "").strip(),
        "summary": str(payload.get("phenomenon") or "").strip()[:240],
        "source_count": len(sources),
        "book_titles": book_titles[:4],
    }


def _build_thread_summary(entries: List[Dict[str, Any]], key: str) -> Dict[str, Any]:
    first = entries[0]
    latest = entries[-1]
    domains = sorted({e["domain"] for e in entries if e["domain"]})
    all_books: List[str] = []
    seen_books = set()
    for entry in entries:
        for title in entry["book_titles"]:
            if title not in seen_books:
                seen_books.add(title)
                all_books.append(title)
    if len(entries) == 1:
        diff_text = f"{first['brief_date']} 首次出现"
    else:
        diff_text = f"{first['brief_date']} → {latest['brief_date']} 共出现 {len(entries)} 次"
        if len(domains) > 1:
            diff_text += f"，跨越 {' / '.join(domains)}"
    return {
        "thread_key": key,
        "title": latest["topic"] or first["topic"] or key,
        "count": len(entries),
        "first_date": first["brief_date"],
        "latest_date": latest["brief_date"],
        "domains": domains,
        "book_count": len(all_books),
        "diff_summary": diff_text,
        "entries": entries,
    }


def aggregate_threads(conn: Any, days: int = DEFAULT_THREAD_DAYS) -> Dict[str, Any]:
    """Group latest-run daily briefing cards by thread_key/topic over the last N days."""
    clamped_days = max(1, min(MAX_THREAD_DAYS, int(days)))
    cutoff = (datetime.date.today() - datetime.timedelta(days=clamped_days - 1)).isoformat()
    rows = _load_recent_rows(conn, cutoff)
    buckets: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        key = normalize_thread_key(row["thread_key"], row["topic"])
        if not key:
            continue
        buckets.setdefault(key, []).append(_entry_from_row(row))
    threads = [_build_thread_summary(entries, key) for key, entries in buckets.items()]
    threads.sort(key=lambda item: item["latest_date"], reverse=True)
    threads.sort(key=lambda item: item["count"], reverse=True)
    return {"days": clamped_days, "cutoff_date": cutoff, "thread_count": len(threads), "threads": threads}
