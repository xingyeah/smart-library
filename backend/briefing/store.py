"""Cross-process lease management, slot validation, and atomic briefing storage."""

from dataclasses import dataclass
import datetime
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from briefing import BriefingLeaseConflict, feeds as feed_mod
from briefing.fetch import _utc_iso
from database import DB_PATH, write_tx

LEASE_DURATION_MINUTES = 15
FEED_RETENTION_DAYS = 30


@dataclass(frozen=True)
class LeaseRequest:
    """Parameters for acquiring a cross-process daily briefing run lease."""

    db_path: Path = DB_PATH
    trigger_source: str = "cli"
    force: bool = False


@dataclass(frozen=True)
class BriefingOutcome:
    """Atomic output bundle persisted when a briefing run succeeds."""

    run_id: int
    brief_date: str
    slots: List[Dict[str, Any]]
    cost_cny: float = 0.0
    degraded_reason: str = ""


def _parse_utc_iso(raw_iso: str) -> Optional[datetime.datetime]:
    text = (raw_iso or "").strip()
    if not text:
        return None
    try:
        norm = text[:-1] + "+00:00" if text.endswith("Z") else text
        dt = datetime.datetime.fromisoformat(norm)
        return dt.replace(tzinfo=datetime.timezone.utc) if dt.tzinfo is None else dt.astimezone(datetime.timezone.utc)
    except ValueError:
        return None


def is_lease_expired(lease_expires_at: str, now_utc: Optional[datetime.datetime] = None) -> bool:
    """Return True when lease timestamp is malformed or strictly older than current UTC time."""
    exp = _parse_utc_iso(lease_expires_at)
    if exp is None:
        return True
    ref = now_utc or datetime.datetime.now(datetime.timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=datetime.timezone.utc)
    else:
        ref = ref.astimezone(datetime.timezone.utc)
    return exp <= ref


def _extract_source_feed_ids(slot: Dict[str, Any]) -> List[int]:
    payload = slot.get("payload") or {}
    ids = [int(src["feed_id"]) for src in payload.get("sources") or [] if src.get("feed_id")]
    return list(dict.fromkeys(ids))


def assign_slot_indices(slots: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Assign canonical 0=public, 1..N=interest indices and enforce unique source feed per day."""
    public_slots = [s for s in slots if s.get("slot_type") == "public"]
    interest_slots = [s for s in slots if s.get("slot_type") == "interest"]
    if len(public_slots) != 1:
        raise ValueError(f"Expected exactly 1 public slot, got {len(public_slots)}")
    if not interest_slots or len(interest_slots) > 2:
        raise ValueError(f"Expected 1..2 interest slots, got {len(interest_slots)}")
    seen_feeds = set()
    ordered = public_slots + interest_slots
    assigned: List[Dict[str, Any]] = []
    for idx, slot in enumerate(ordered):
        feed_ids = set(_extract_source_feed_ids(slot))
        if feed_ids & seen_feeds:
            raise ValueError(f"Duplicate feed_id across daily slots: {sorted(feed_ids & seen_feeds)}")
        seen_feeds |= feed_ids
        copy_slot = dict(slot)
        copy_slot["slot_index"] = idx
        assigned.append(copy_slot)
    return assigned


def acquire_briefing_lease(req: LeaseRequest) -> Tuple[int, str, bool]:
    """Acquire run lease in a short IMMEDIATE transaction; return (run_id, brief_date, already_ready)."""
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    brief_date = datetime.date.today().isoformat()
    lease_expires = _utc_iso(now_utc + datetime.timedelta(minutes=LEASE_DURATION_MINUTES))
    with write_tx(req.db_path) as conn:
        active_rows = conn.execute(
            "SELECT id, lease_expires_at FROM briefing_runs WHERE status = 'running' ORDER BY id DESC"
        ).fetchall()
        for row in active_rows:
            if is_lease_expired(str(row["lease_expires_at"]), now_utc):
                conn.execute(
                    "UPDATE briefing_runs SET status = 'failed', degraded_reason = 'lease_expired', "
                    "finished_at = ? WHERE id = ?",
                    (_utc_iso(now_utc), int(row["id"])),
                )
            else:
                raise BriefingLeaseConflict(int(row["id"]), str(row["lease_expires_at"]))
        if not req.force:
            ready = conn.execute(
                "SELECT id FROM briefing_runs WHERE brief_date = ? AND status = 'ready' ORDER BY id DESC LIMIT 1",
                (brief_date,),
            ).fetchone()
            if ready:
                return int(ready["id"]), brief_date, True
        cur = conn.execute(
            "INSERT INTO briefing_runs (brief_date, trigger_source, status, lease_owner, lease_expires_at, started_at) "
            "VALUES (?, ?, 'running', 'cli', ?, ?)",
            (brief_date, req.trigger_source, lease_expires, _utc_iso(now_utc)),
        )
        return int(cur.lastrowid), brief_date, False


def finalize_briefing_run(db_path: Path, outcome: BriefingOutcome) -> None:
    """Atomically store generated daily briefing slots, mark run ready, and prune stale feed_items."""
    assigned = assign_slot_indices(outcome.slots)
    now_iso = _utc_iso()
    cutoff_iso = _utc_iso(datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=FEED_RETENTION_DAYS))
    with write_tx(db_path) as conn:
        cur = conn.execute(
            "UPDATE briefing_runs SET status = 'ready', degraded_reason = ?, cost_cny = ?, finished_at = ? "
            "WHERE id = ? AND status = 'running'",
            (outcome.degraded_reason, round(float(outcome.cost_cny), 6), now_iso, outcome.run_id),
        )
        if int(cur.rowcount or 0) != 1:
            raise BriefingLeaseConflict(outcome.run_id, now_iso)
        for slot in assigned:
            payload_str = json.dumps(slot["payload"], ensure_ascii=False)
            conn.execute(
                "INSERT INTO daily_briefings "
                "(run_id, brief_date, slot_index, slot_type, topic, thread_key, payload_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    outcome.run_id,
                    outcome.brief_date,
                    slot["slot_index"],
                    slot["slot_type"],
                    slot["topic"],
                    slot.get("thread_key", ""),
                    payload_str,
                    now_iso,
                ),
            )
        conn.execute("DELETE FROM feed_items WHERE fetched_at < ?", (cutoff_iso,))


def _set_run_failure(db_path: Path, run_id: int, status: str, reason: str) -> None:
    clean_reason = feed_mod.redact_url_userinfo(reason)[:300]
    with write_tx(db_path) as conn:
        conn.execute(
            "UPDATE briefing_runs SET status = ?, degraded_reason = ?, finished_at = ? WHERE id = ? AND status = 'running'",
            (status, clean_reason, _utc_iso(), run_id),
        )


def mark_run_failed(db_path: Path, run_id: int, reason: str = "") -> None:
    """Mark an active run failed without disturbing any prior ready issue."""
    _set_run_failure(db_path, run_id, "failed", reason)


def mark_run_cap_reached(db_path: Path, run_id: int, reason: str = "") -> None:
    """Mark an active run cap_reached without disturbing any prior ready issue."""
    _set_run_failure(db_path, run_id, "cap_reached", reason)
