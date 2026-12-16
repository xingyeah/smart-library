"""HTTP API handlers for Daily Briefing, feeds, feedback, memory, and wishlist sync."""

import datetime
import json
import logging
from pathlib import Path
import re
import sqlite3
import threading
from typing import Any, Dict, List, Optional

import config
from database import DB_PATH, get_conn, write_tx
import deepseek_client
from briefing import BriefingLeaseConflict
from briefing import feeds as feed_mod
from briefing import fetch, run_daily, select, store, wishlist
from briefing.fetch import _utc_iso
from http_api.responses import ProblemSpec, send_json, send_problem
from zlibfetch.settings import SettingsError

logger = logging.getLogger("http_api.briefing")

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_VALID_SIGNALS = ("useful", "shallow", "off_topic")


def _problem(status: int, code: str, title: str, detail: str, fix: str = "") -> ProblemSpec:
    return ProblemSpec(status=status, code=code, title=title, detail=detail, fix=fix)


def _valid_iso_date(raw: str) -> bool:
    if not _DATE_RE.match(raw):
        return False
    try:
        datetime.date.fromisoformat(raw)
        return True
    except ValueError:
        return False


def _load_books_map(conn: Any, bids: List[int]) -> Dict[int, Dict[str, Any]]:
    if not bids:
        return {}
    marks = ",".join("?" for _ in sorted(set(bids)))
    rows = conn.execute(
        f"SELECT id, title, author, category, cover_path, reading_status, is_deleted FROM books WHERE id IN ({marks})",
        sorted(set(bids)),
    ).fetchall()
    return {int(r["id"]): dict(r) for r in rows}


def _apply_book_map(books_raw: List[Dict[str, Any]], by_id: Dict[int, Dict[str, Any]]) -> List[Dict[str, Any]]:
    hydrated: List[Dict[str, Any]] = []
    for entry in books_raw:
        bid = int(entry["book_id"]) if str(entry.get("book_id") or "").isdigit() else 0
        book = by_id.get(bid)
        copy_e = dict(entry)
        if book:
            copy_e.update(
                {
                    "title": book["title"],
                    "author": book["author"],
                    "category": book["category"],
                    "cover_path": book["cover_path"],
                    "reading_status": book["reading_status"],
                    "is_deleted": int(book["is_deleted"] or 0),
                    "is_want": str(book["reading_status"] or "") == "want",
                }
            )
        else:
            copy_e["is_deleted"] = 1
        hydrated.append(copy_e)
    return hydrated


def _parse_slot_payload(raw_json: str) -> Dict[str, Any]:
    try:
        payload = json.loads(raw_json or "{}")
    except json.JSONDecodeError:
        return {"slot_status": "empty_pool", "books": [], "sources": [], "missing_books": []}
    payload["sources"] = [
        {**dict(src), "url": feed_mod.sanitize_http_url_display(src.get("url"))}
        for src in (payload.get("sources") or [])
    ]
    return payload


def _hydrate_issue_slots(conn: Any, run_id: int, db_path: Path = DB_PATH) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT slot_index, slot_type, topic, thread_key, payload_json, created_at "
        "FROM daily_briefings WHERE run_id = ? ORDER BY slot_index ASC",
        (run_id,),
    ).fetchall()
    parsed_rows = [(row, _parse_slot_payload(row["payload_json"])) for row in rows]
    all_bids = [
        int(b["book_id"])
        for _, p in parsed_rows
        for b in (p.get("books") or [])
        if str(b.get("book_id") or "").isdigit()
    ]
    all_missing = [m for _, p in parsed_rows for m in (p.get("missing_books") or [])]
    by_id = _load_books_map(conn, all_bids)
    hydrated_missing = wishlist.hydrate_missing_books(db_path, all_missing, conn=conn) if all_missing else []
    offset = 0
    slots: List[Dict[str, Any]] = []
    for row, payload in parsed_rows:
        m_len = len(payload.get("missing_books") or [])
        payload["books"] = _apply_book_map(payload.get("books") or [], by_id)
        payload["missing_books"] = hydrated_missing[offset : offset + m_len]
        offset += m_len
        slots.append(
            {
                "slot_index": int(row["slot_index"]),
                "slot_type": row["slot_type"],
                "topic": row["topic"],
                "thread_key": row["thread_key"],
                "payload": payload,
                "created_at": row["created_at"],
            }
        )
    return slots


def _load_feedback_map(conn: Any, brief_date: str) -> Dict[str, Dict[str, Any]]:
    rows = conn.execute(
        "SELECT slot_index, topic, signal, note, updated_at FROM briefing_feedback WHERE brief_date = ?",
        (brief_date,),
    ).fetchall()
    return {str(int(r["slot_index"])): dict(r) for r in rows}


def _project_latest_run(run_row: Any) -> Optional[Dict[str, Any]]:
    if not run_row:
        return None
    d = dict(run_row)
    d["retry_after_seconds"] = 0
    if d.get("status") == "running":
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        if store.is_lease_expired(str(d.get("lease_expires_at") or ""), now_utc):
            d["status"] = "lease_expired"
            d["degraded_reason"] = "lease_expired"
        else:
            exp = store._parse_utc_iso(str(d.get("lease_expires_at") or ""))
            rem = int((exp - now_utc).total_seconds()) if exp else 30
            d["retry_after_seconds"] = max(3, min(180, rem))
    return d


def handle_get_briefing_today(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """GET /api/briefing/today: Return today's latest ready briefing or fallback + live run state."""
    today_str = datetime.date.today().isoformat()
    try:
        cap_cny = config.get_briefing_cap_cny()
    except ValueError as exc:
        send_problem(handler, _problem(400, "briefing_invalid_config", "Invalid briefing configuration", str(exc), "Fix local/config.json or environment overrides."))
        return
    conn = get_conn()
    try:
        latest_row = conn.execute(
            "SELECT * FROM briefing_runs WHERE brief_date = ? ORDER BY id DESC LIMIT 1",
            (today_str,),
        ).fetchone()
        if not latest_row or latest_row["status"] != "running":
            cross_running = conn.execute("SELECT * FROM briefing_runs WHERE status = 'running' ORDER BY id DESC LIMIT 1").fetchone()
            if cross_running and (not latest_row or not store.is_lease_expired(str(cross_running["lease_expires_at"] or ""))):
                latest_row = cross_running
        latest_run = _project_latest_run(latest_row)
        ready_row = conn.execute(
            "SELECT * FROM briefing_runs WHERE brief_date = ? AND status = 'ready' ORDER BY id DESC LIMIT 1",
            (today_str,),
        ).fetchone()
        is_fallback = False
        if not ready_row:
            ready_row = conn.execute("SELECT * FROM briefing_runs WHERE status = 'ready' ORDER BY brief_date DESC, id DESC LIMIT 1").fetchone()
            is_fallback = ready_row is not None
        effective_date = str(ready_row["brief_date"]) if ready_row else today_str
        slots = _hydrate_issue_slots(conn, int(ready_row["id"]), DB_PATH) if ready_row else []
        feedback = _load_feedback_map(conn, effective_date) if ready_row else {}
    finally:
        conn.close()
    send_json(
        handler,
        {
            "today": today_str,
            "brief_date": effective_date if ready_row else None,
            "is_fallback": is_fallback,
            "fallback_from": effective_date if is_fallback else None,
            "latest_run": latest_run,
            "slots": slots,
            "feedback": feedback,
            "wishlist_sync": wishlist.get_sync_status(),
            "cap_cny": cap_cny,
            "spent_cny": round(deepseek_client.today_cost(("briefing",)), 4),
        },
    )


def handle_get_briefing_archive(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """GET /api/briefing/archive[?date=YYYY-MM-DD]: List available briefing dates or load one date."""
    req_date = (qs.get("date") or [""])[0].strip()
    if req_date and not _valid_iso_date(req_date):
        send_problem(handler, _problem(400, "briefing_invalid_date", "Invalid archive date", f"Expected YYYY-MM-DD, got {req_date!r}", "Pass a valid ?date=YYYY-MM-DD query parameter."))
        return
    conn = get_conn()
    try:
        date_rows = conn.execute(
            "SELECT DISTINCT brief_date FROM briefing_runs WHERE status = 'ready' ORDER BY brief_date DESC LIMIT 90"
        ).fetchall()
        available_dates = [str(r["brief_date"]) for r in date_rows]
        if not req_date:
            send_json(handler, {"available_dates": available_dates, "brief_date": None, "slots": [], "feedback": {}})
            return
        run_row = conn.execute(
            "SELECT * FROM briefing_runs WHERE brief_date = ? AND status = 'ready' ORDER BY id DESC LIMIT 1",
            (req_date,),
        ).fetchone()
        slots = _hydrate_issue_slots(conn, int(run_row["id"]), DB_PATH) if run_row else []
        feedback = _load_feedback_map(conn, req_date) if run_row else {}
    finally:
        conn.close()
    send_json(handler, {"available_dates": available_dates, "brief_date": req_date if run_row else None, "slots": slots, "feedback": feedback})


def _execute_refresh_worker(opts: run_daily.DailyRunOptions, run_id: int, brief_date: str, model: str) -> None:
    try:
        res = run_daily._execute_stages(opts, model, brief_date)
        store.finalize_briefing_run(
            opts.db_path,
            store.BriefingOutcome(
                run_id=run_id,
                brief_date=brief_date,
                slots=res["slots"],
                cost_cny=res["cost_cny"],
                degraded_reason=res["degraded_reason"],
            ),
        )
    except deepseek_client.DailyCapReached as exc:
        store.mark_run_cap_reached(opts.db_path, run_id, str(exc))
    except BaseException as exc:
        logger.exception("Background briefing refresh run_id=%s failed", run_id)
        store.mark_run_failed(opts.db_path, run_id, str(exc))


def handle_post_briefing_refresh(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """POST /api/briefing/refresh: Synchronously check budget & acquire lease, then run in background."""
    force = bool(body.get("force"))
    try:
        config.get_briefing_wishlist_path()
        fetch.validate_proxy_url(config.get_briefing_proxy())
        model = config.get_briefing_model()
        cap = config.get_briefing_cap_cny()
    except ValueError as exc:
        send_problem(handler, _problem(400, "briefing_invalid_config", "Invalid briefing configuration", str(exc), "Fix local/config.json or environment overrides."))
        return
    if not deepseek_client.api_key():
        send_problem(handler, _problem(400, "briefing_api_key_missing", "DeepSeek API key missing", "Configure DEEPSEEK_API_KEY or run CLI --no-llm.", "Set DEEPSEEK_API_KEY in env or database settings."))
        return
    if deepseek_client.today_cost(("briefing",)) >= cap:
        send_problem(handler, _problem(429, "briefing_cap_reached", "Daily briefing spend cap reached", f"Spent >= CNY {cap:.2f} today.", "Raise ai_briefing_cap_cny or wait until tomorrow."))
        return
    try:
        run_id, brief_date, already_ready = store.acquire_briefing_lease(
            store.LeaseRequest(db_path=DB_PATH, trigger_source="manual", force=force)
        )
    except BriefingLeaseConflict as exc:
        send_problem(
            handler,
            ProblemSpec(
                status=409,
                code="briefing_lease_conflict",
                title="Briefing refresh already running",
                detail=str(exc),
                fix="Wait for current run to finish or retry after lease expires.",
                context={"run_id": exc.run_id, "lease_expires_at": exc.lease_expires_at},
            ),
        )
        return
    if already_ready:
        send_json(handler, {"ok": True, "already_ready": True, "run_id": run_id, "brief_date": brief_date}, 200)
        return
    opts = run_daily.DailyRunOptions(force=force, trigger_source="manual", db_path=DB_PATH)
    try:
        threading.Thread(target=_execute_refresh_worker, args=(opts, run_id, brief_date, model), daemon=True).start()
    except Exception as exc:
        store.mark_run_failed(DB_PATH, run_id, str(exc))
        raise
    send_json(handler, {"ok": True, "already_ready": False, "run_id": run_id, "brief_date": brief_date, "status": "running"}, 202)


def handle_post_briefing_feedback(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """POST /api/briefing/feedback: Upsert user feedback signal and optional note for one briefing slot."""
    brief_date = str(body.get("brief_date") or "").strip()
    signal = str(body.get("signal") or "").strip()
    topic = str(body.get("topic") or "").strip()[:120]
    note = str(body.get("note") or "").strip()
    raw_idx = body.get("slot_index")
    if not _valid_iso_date(brief_date) or signal not in _VALID_SIGNALS or raw_idx is None or isinstance(raw_idx, bool):
        send_problem(handler, _problem(400, "briefing_invalid_feedback", "Invalid feedback payload", "Require brief_date (YYYY-MM-DD), slot_index, and valid signal.", "Pick useful, shallow, or off_topic."))
        return
    try:
        slot_index = int(raw_idx)
    except (TypeError, ValueError):
        send_problem(handler, _problem(400, "briefing_invalid_feedback", "Invalid slot_index", "slot_index must be an integer."))
        return
    if slot_index < 0 or len(note) > 500:
        send_problem(handler, _problem(400, "briefing_invalid_feedback", "Feedback constraints failed", "slot_index must be >= 0 and note <= 500 characters."))
        return
    now_iso = _utc_iso()
    with write_tx(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO briefing_feedback (brief_date, slot_index, topic, signal, note, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(brief_date, slot_index) DO UPDATE SET "
            "topic = excluded.topic, signal = excluded.signal, note = excluded.note, updated_at = excluded.updated_at",
            (brief_date, slot_index, topic, signal, note, now_iso),
        )
    send_json(handler, {"ok": True, "feedback": {"brief_date": brief_date, "slot_index": slot_index, "topic": topic, "signal": signal, "note": note, "updated_at": now_iso}})


def _redact_feed(item: Dict[str, Any]) -> Dict[str, Any]:
    cleaned = dict(item)
    cleaned["url"] = feed_mod.redact_url_userinfo(cleaned.get("url"))
    cleaned["last_error"] = feed_mod.redact_url_userinfo(cleaned.get("last_error"))
    return cleaned


def handle_get_briefing_feeds(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """GET /api/briefing/feeds: List feeds with redacted URL/diagnostics and proxy_configured flag."""
    conn = get_conn()
    try:
        items = feed_mod.list_feeds(conn)
    finally:
        conn.close()
    send_json(handler, {"feeds": [_redact_feed(item) for item in items], "proxy_configured": bool(config.get_briefing_proxy())})


def _feed_action_add(handler: Any, body: Dict[str, Any]) -> None:
    try:
        min_chars = int(body.get("min_body_chars") or 150)
    except (TypeError, ValueError):
        send_problem(handler, _problem(400, "briefing_invalid_feed", "Invalid min_body_chars", "min_body_chars must be an integer."))
        return
    spec = feed_mod.FeedSpec(
        name=str(body.get("name") or ""),
        url=str(body.get("url") or ""),
        pool=str(body.get("pool") or "interest"),
        category=str(body.get("category") or ""),
        min_body_chars=min_chars,
    )
    try:
        with write_tx(DB_PATH) as conn:
            created = feed_mod.add_feed(conn, spec)
    except sqlite3.IntegrityError:
        send_problem(handler, _problem(400, "briefing_duplicate_feed", "Duplicate feed URL", "This RSS/Atom URL already exists."))
        return
    except (ValueError, OSError) as exc:
        send_problem(handler, _problem(400, "briefing_invalid_feed", "Invalid feed parameters", str(exc)))
        return
    send_json(handler, {"ok": True, "feed": _redact_feed(created)})


def handle_post_briefing_feeds(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """POST /api/briefing/feeds: Add, toggle, or delete RSS feeds with built-in protection."""
    action = str(body.get("action") or "add").strip()
    if action == "add":
        _feed_action_add(handler, body)
        return
    if action not in ("toggle", "delete"):
        send_problem(handler, _problem(400, "briefing_invalid_feed_action", "Unknown feed action", f"Unsupported action={action!r}."))
        return
    raw_id = body.get("id")
    if isinstance(raw_id, bool):
        send_problem(handler, _problem(400, "briefing_invalid_feed", "Invalid feed id", "Feed id must be a positive integer."))
        return
    try:
        feed_id = int(raw_id)
    except (TypeError, ValueError):
        send_problem(handler, _problem(400, "briefing_invalid_feed", "Invalid feed id", "Feed id must be a positive integer."))
        return
    if feed_id <= 0:
        send_problem(handler, _problem(400, "briefing_invalid_feed", "Invalid feed id", "Feed id must be a positive integer."))
        return
    if action == "toggle":
        with write_tx(DB_PATH) as conn:
            updated = feed_mod.toggle_feed(conn, feed_id, bool(body.get("is_enabled", True)))
        if not updated:
            send_problem(handler, _problem(404, "briefing_feed_not_found", "Feed not found", f"No feed with id={feed_id}."))
            return
        send_json(handler, {"ok": True, "feed": _redact_feed(updated)})
        return
    try:
        with write_tx(DB_PATH) as conn:
            deleted = feed_mod.delete_feed(conn, feed_id)
    except ValueError as exc:
        send_problem(handler, _problem(400, "builtin_protected", "Built-in feed protected", str(exc), "Disable built-in feeds instead of deleting them."))
        return
    if not deleted:
        send_problem(handler, _problem(404, "briefing_feed_not_found", "Feed not found", f"No feed with id={feed_id}."))
        return
    send_json(handler, {"ok": True, "deleted_id": feed_id})


def _memory_payload(row: Any) -> Dict[str, Any]:
    summary = str((row["summary_text"] if row else "") or "")
    override = str((row["manual_override"] if row else "") or "")
    return {
        "summary_text": summary,
        "manual_override": override,
        "last_distilled_at": str((row["last_distilled_at"] if row else "") or ""),
        "active_source": "manual" if override.strip() else "auto",
    }


def handle_get_briefing_memory(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """GET /api/briefing/memory: Read auto-distilled summary and optional manual override."""
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM briefing_memory WHERE id = 1").fetchone()
    finally:
        conn.close()
    send_json(handler, {"memory": _memory_payload(row)})


def _apply_memory_action(conn: Any, action: str, body: Dict[str, Any], now_iso: str) -> None:
    if action == "save":
        override = str(body.get("manual_override") or "").strip()[:2000]
        conn.execute("UPDATE briefing_memory SET manual_override = ?, updated_at = ? WHERE id = 1", (override, now_iso))
        return
    scope = str(body.get("scope") or "override").strip()
    conn.execute("UPDATE briefing_memory SET manual_override = '', updated_at = ? WHERE id = 1", (now_iso,))
    if scope == "all":
        conn.execute("UPDATE briefing_memory SET summary_text = '', last_distilled_at = '', updated_at = ? WHERE id = 1", (now_iso,))
    else:
        select.distill_briefing_memory(conn, persist=True)


def handle_post_briefing_memory(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """POST /api/briefing/memory: Save manual override or reset override/all with zero-LLM re-distill."""
    action = str(body.get("action") or "save").strip()
    if action not in ("save", "reset"):
        send_problem(handler, _problem(400, "briefing_invalid_memory_action", "Unknown memory action", f"Unsupported action={action!r}."))
        return
    if action == "reset":
        scope = str(body.get("scope") or "override").strip()
        if scope not in ("override", "all"):
            send_problem(handler, _problem(400, "briefing_invalid_memory_scope", "Invalid memory reset scope", f"Unsupported scope={scope!r}.", "Pass scope='override' or 'all'."))
            return
    with write_tx(DB_PATH) as conn:
        _apply_memory_action(conn, action, body, _utc_iso())
        row = conn.execute("SELECT * FROM briefing_memory WHERE id = 1").fetchone()
    send_json(handler, {"ok": True, "memory": _memory_payload(row)})


def handle_post_briefing_wishlist(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """POST /api/briefing/wishlist: Add & probe missing book or launch isolated background sync."""
    action = str(body.get("action") or "add").strip()
    if action == "add":
        try:
            res = wishlist.add_to_briefing_wishlist(DB_PATH, body)
        except ValueError as exc:
            send_problem(handler, _problem(400, "briefing_invalid_wishlist", "Invalid wishlist request", str(exc)))
            return
        send_json(handler, res)
        return
    if action == "sync":
        try:
            res = wishlist.start_wishlist_sync(DB_PATH)
        except SettingsError as exc:
            send_problem(handler, _problem(400, "briefing_wishlist_not_configured", "Zlib download folder not configured", str(exc), "Set zlib_download_dir in local/config.json."))
            return
        except ValueError as exc:
            send_problem(handler, _problem(400, "briefing_wishlist_malformed", "Briefing wishlist file invalid", str(exc), "Ensure briefing wishlist file exists with `## 待确认` heading."))
            return
        except RuntimeError:
            send_problem(handler, _problem(409, "briefing_sync_conflict", "Wishlist sync already running", "Another wishlist sync job is currently active."))
            return
        send_json(handler, res, 202)
        return
    send_problem(handler, _problem(400, "briefing_invalid_wishlist_action", "Unknown wishlist action", f"Unsupported action={action!r}."))
