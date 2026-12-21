"""Single-slot reground endpoint of the daily briefing."""

import json
import logging
from typing import Any, Dict, List, Optional, Tuple

import config
from database import DB_PATH, get_conn, write_tx
import deepseek_client
from briefing import ground, select, wishlist
from briefing.fetch import _utc_iso
from http_api.handlers.briefing import _problem, _valid_iso_date, _hydrate_issue_slots
from http_api.responses import ProblemSpec, send_json, send_problem

logger = logging.getLogger("http_api.briefing_reground")


def _parse_slot_target(body: Dict[str, Any]) -> Tuple[Optional[int], Optional[int], str, Optional[ProblemSpec]]:
    raw_idx = body.get("slot_index")
    if raw_idx is None or isinstance(raw_idx, bool):
        return None, None, "", _problem(400, "briefing_invalid_slot", "Invalid slot_index", "slot_index must be a non-negative integer.")
    try:
        slot_index = int(raw_idx)
    except (TypeError, ValueError):
        return None, None, "", _problem(400, "briefing_invalid_slot", "Invalid slot_index", "slot_index must be an integer.")
    if slot_index < 0:
        return None, None, "", _problem(400, "briefing_invalid_slot", "Invalid slot_index", "slot_index must be >= 0.")
    raw_run = body.get("run_id")
    run_id: Optional[int] = None
    if raw_run is not None and raw_run != "":
        if isinstance(raw_run, bool):
            return None, None, "", _problem(400, "briefing_invalid_run_id", "Invalid run_id", "run_id must be a positive integer.")
        try:
            run_id = int(raw_run)
        except (TypeError, ValueError):
            return None, None, "", _problem(400, "briefing_invalid_run_id", "Invalid run_id", "run_id must be a positive integer.")
        if run_id <= 0:
            return None, None, "", _problem(400, "briefing_invalid_run_id", "Invalid run_id", "run_id must be > 0.")
    brief_date = str(body.get("brief_date") or "").strip()
    if brief_date and not _valid_iso_date(brief_date):
        return None, None, "", _problem(400, "briefing_invalid_date", "Invalid brief_date", f"Expected YYYY-MM-DD, got {brief_date!r}.")
    return slot_index, run_id, brief_date, None


def _load_target_slot_row(conn: Any, slot_index: int, run_id: Optional[int], brief_date: str) -> Optional[Any]:
    if run_id is not None:
        return conn.execute(
            "SELECT * FROM daily_briefings WHERE run_id = ? AND slot_index = ?",
            (run_id, slot_index),
        ).fetchone()
    if brief_date:
        run_row = conn.execute(
            "SELECT id FROM briefing_runs WHERE brief_date = ? AND status = 'ready' ORDER BY id DESC LIMIT 1",
            (brief_date,),
        ).fetchone()
    else:
        run_row = conn.execute(
            "SELECT id FROM briefing_runs WHERE status = 'ready' ORDER BY brief_date DESC, id DESC LIMIT 1"
        ).fetchone()
    if not run_row:
        return None
    return conn.execute(
        "SELECT * FROM daily_briefings WHERE run_id = ? AND slot_index = ?",
        (int(run_row["id"]), slot_index),
    ).fetchone()


def _reground_settings(no_llm: bool) -> Tuple[Optional[Dict[str, Any]], Optional[ProblemSpec]]:
    """The model and spend cap a reground runs with, or the problem that rules it out."""
    try:
        model = config.get_briefing_model()
        cap_cny = config.get_briefing_cap_cny()
    except ValueError as exc:
        return None, _problem(400, "briefing_invalid_config", "Invalid briefing configuration", str(exc))
    if not no_llm and not deepseek_client.api_key():
        return None, _problem(400, "briefing_api_key_missing", "DeepSeek API key missing", "Configure DEEPSEEK_API_KEY or pass no_llm=true.")
    if not no_llm and deepseek_client.today_cost(("briefing",)) >= cap_cny:
        return None, _problem(429, "briefing_cap_reached", "Daily briefing spend cap reached", f"Spent >= CNY {cap_cny:.2f} today.")
    return {"model": model, "cap_cny": cap_cny, "no_llm": no_llm}, None


def _ground_slot_row(row: Any, payload: Dict[str, Any], settings: Dict[str, Any]) -> Tuple[Dict[str, Any], float]:
    """Run the book grounding again for a stored slot; raises what ground_slot raises."""
    search_lines = list(payload.get("search_lines") or []) or select._normalize_search_lines(
        [str(row["topic"] or ""), str(payload.get("phenomenon") or "")[:60]],
        str(row["topic"] or ""),
    )
    exempt_ids = tuple(int(b["book_id"]) for b in (payload.get("books") or []) if str(b.get("book_id") or "").isdigit())
    profile = select.build_user_profile_context(DB_PATH, persist_memory=False)
    slot_in = {"slot_type": row["slot_type"], "topic": row["topic"], "search_lines": search_lines, "payload": payload}
    gctx = ground.GroundContext(
        db_path=DB_PATH,
        no_llm=settings["no_llm"],
        model=settings["model"],
        memory_overlay=profile["memory_overlay"],
        exempt_book_ids=exempt_ids,
    )
    return ground.ground_slot(slot_in, gctx, profile["excluded_categories"])


def _store_regrounded(row: Any, grounded: Dict[str, Any], slot_cost: float) -> None:
    """Write the new payload and its cost into the slot in place, then queue its missing books for the download list."""
    with write_tx(DB_PATH) as wconn:
        wconn.execute(
            "UPDATE daily_briefings SET payload_json = ?, created_at = ? WHERE id = ?",
            (json.dumps(grounded["payload"], ensure_ascii=False), _utc_iso(), int(row["id"])),
        )
        wconn.execute(
            "UPDATE briefing_runs SET cost_cny = ROUND(COALESCE(cost_cny, 0) + ?, 6) WHERE id = ?",
            (float(slot_cost), int(row["run_id"])),
        )
    try:
        wishlist.auto_export_missing_books(DB_PATH, str(row["brief_date"]), [grounded])
    except Exception as exc:
        logger.warning("Auto-export after reground failed: %s", exc)


def _hydrated_slot(row: Any, slot_index: int) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    try:
        slots = _hydrate_issue_slots(conn, int(row["run_id"]), DB_PATH)
    finally:
        conn.close()
    return next((s for s in slots if int(s["slot_index"]) == slot_index), None)


def handle_post_briefing_reground(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """POST /api/briefing/reground: Re-run book grounding for one slot in place using latest book summaries."""
    slot_index, run_id, brief_date, err = _parse_slot_target(body)
    if err or slot_index is None:
        send_problem(handler, err or _problem(400, "briefing_invalid_slot", "Invalid slot_index", "Missing slot_index."))
        return
    settings, problem = _reground_settings(bool(body.get("no_llm")))
    if problem or settings is None:
        send_problem(handler, problem)
        return
    conn = get_conn()
    try:
        row = _load_target_slot_row(conn, slot_index, run_id, brief_date)
    finally:
        conn.close()
    if not row:
        send_problem(handler, _problem(404, "briefing_slot_not_found", "Briefing slot not found", "No matching briefing slot exists for re-grounding."))
        return
    payload = json.loads(row["payload_json"] or "{}")
    if payload.get("slot_status") == "empty_pool":
        send_problem(handler, _problem(409, "briefing_empty_slot", "Empty slot cannot re-ground", "No RSS sources exist on this slot."))
        return
    try:
        grounded, slot_cost = _ground_slot_row(row, payload, settings)
    except deepseek_client.DailyCapReached as exc:
        send_problem(handler, _problem(429, "briefing_cap_reached", "Daily briefing spend cap reached", str(exc)))
        return
    except Exception as exc:
        logger.exception("Single-slot briefing reground failed row_id=%s", row["id"])
        send_problem(handler, _problem(502, "briefing_reground_failed", "Single-slot re-ground failed", str(exc)))
        return
    _store_regrounded(row, grounded, slot_cost)
    send_json(handler, {
        "ok": True,
        "run_id": int(row["run_id"]),
        "brief_date": str(row["brief_date"]),
        "slot": _hydrated_slot(row, slot_index),
        "slot_cost_cny": round(float(slot_cost), 6),
        "spent_cny": round(deepseek_client.today_cost(("briefing",)), 4),
        "cap_cny": settings["cap_cny"],
    })
