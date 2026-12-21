"""What the briefing knows about the reader: configured interests, skips, feedback and the distilled memory."""

import datetime
import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

from database import get_conn, write_tx
from skips import recently_skipped_ids
from briefing.fetch import _utc_iso


def _parse_json_list(raw: Any) -> List[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    try:
        loaded = json.loads(raw or "[]")
        return [str(x).strip() for x in loaded if str(x).strip()] if isinstance(loaded, list) else []
    except (TypeError, json.JSONDecodeError):
        return []


def _summarize_feedback(conn: Any, cutoff_iso: str) -> Tuple[List[str], List[str]]:
    rows = conn.execute(
        "SELECT topic, signal, note FROM briefing_feedback WHERE updated_at >= ? ORDER BY updated_at DESC LIMIT 60",
        (cutoff_iso,),
    ).fetchall()
    liked, disliked = [], []
    for row in rows:
        topic = str(row["topic"] or "").strip()
        note = str(row["note"] or "").strip()
        label = f"{topic}({note})" if note else topic
        if not label:
            continue
        if row["signal"] == "useful":
            liked.append(label)
        else:
            disliked.append(f"{label}[{row['signal']}]")
    return liked[:8], disliked[:8]


def _summarize_positive_books(conn: Any) -> List[str]:
    rows = conn.execute(
        "SELECT title, category FROM books WHERE is_deleted = 0 "
        "AND (is_favorite = 1 OR user_rating >= 4 OR reading_status = 'finished') "
        "ORDER BY updated_at DESC LIMIT 30"
    ).fetchall()
    cats: Dict[str, int] = {}
    samples: List[str] = []
    for row in rows:
        cat = str(row["category"] or "").strip()
        if cat and cat != "未分类":
            cats[cat] = cats.get(cat, 0) + 1
        if len(samples) < 5 and row["title"]:
            samples.append(str(row["title"]))
    top_cats = [k for k, _ in sorted(cats.items(), key=lambda kv: kv[1], reverse=True)[:4]]
    return ([f"常读分类: {', '.join(top_cats)}"] if top_cats else []) + (
        [f"近期偏好书目: {' / '.join(samples)}"] if samples else []
    )


def distill_briefing_memory(conn: Any, persist: bool = True) -> str:
    """Zero-LLM SQL aggregation of 30d feedback and recent positive library signals."""
    cutoff_iso = _utc_iso(datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=30))
    liked, disliked = _summarize_feedback(conn, cutoff_iso)
    book_lines = _summarize_positive_books(conn)
    parts: List[str] = []
    if liked:
        parts.append("正向早报议题: " + "；".join(liked))
    if disliked:
        parts.append("需降权或规避方向: " + "；".join(disliked))
    parts.extend(book_lines)
    summary = "\n".join(parts) if parts else "暂无足够历史早报反馈，优先贴合既有兴趣配置。"
    if persist:
        now_iso = _utc_iso()
        conn.execute(
            "INSERT INTO briefing_memory (id, summary_text, last_distilled_at, updated_at) "
            "VALUES (1, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
            "summary_text = excluded.summary_text, last_distilled_at = excluded.last_distilled_at, "
            "updated_at = excluded.updated_at",
            (summary, now_iso, now_iso),
        )
    return summary


def build_user_profile_context(db_path: Path, persist_memory: bool = True) -> Dict[str, Any]:
    """Load user_interest_config, book_skips, and distilled or manual briefing memory."""
    if persist_memory:
        with write_tx(db_path) as conn:
            distilled = distill_briefing_memory(conn, persist=True)
    else:
        conn = get_conn(db_path)
        try:
            distilled = distill_briefing_memory(conn, persist=False)
        finally:
            conn.close()
    conn = get_conn(db_path)
    try:
        cfg = conn.execute("SELECT * FROM user_interest_config WHERE id = 1").fetchone()
        mem = conn.execute("SELECT summary_text, manual_override FROM briefing_memory WHERE id = 1").fetchone()
        skipped = recently_skipped_ids(conn)
    finally:
        conn.close()
    override = str((mem["manual_override"] if mem else "") or "").strip()
    effective_mem = f"人工置顶偏好:\n{override}\n\n{distilled}" if override else distilled
    return {
        "interest_prompt": str((cfg["interest_prompt"] if cfg else "") or ""),
        "preferred_categories": _parse_json_list(cfg["preferred_categories"] if cfg else "[]"),
        "excluded_categories": _parse_json_list(cfg["excluded_categories"] if cfg else "[]"),
        "memory_overlay": effective_mem,
        "skipped_count": len(skipped),
    }
