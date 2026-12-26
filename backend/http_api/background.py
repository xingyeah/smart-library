import datetime
import logging
import threading
import time
from typing import Any, Dict, List, Optional

import config
from archiver import run_organize_pipeline
from briefing import BriefingLeaseConflict, run_daily, store
from database import DB_PATH, backup_database, get_conn, newest_backup_age_sec
import deepseek_client
from http_api import state
from http_api.handlers.briefing import _execute_refresh_worker
from jobs import reindex_in_background, spawn_reindex
from zlibfetch.pull import PullError, book_list_url, pull_book_list

DAILY_BACKUP_MIN_AGE_SEC = 20 * 3600
BOOK_LIST_PULL_INTERVAL_SEC = 24 * 3600
BOOK_LIST_RETRY_SEC = 3600  # the computer that has the list may be asleep

logger = logging.getLogger("http_api.background")
_bg_stop = threading.Event()
_next_book_list_pull = 0.0


def stop_background_daemons() -> None:
    """Signal scheduler and backup daemons to stop waiting."""
    _bg_stop.set()


def start_background_organize(
    limit_per_dir: Optional[int] = None,
    run_type: str = "manual",
    enable_ocr: bool = False,
) -> Dict[str, Any]:
    """Trigger background library file scan and metadata ingestion."""
    with state._organize_lock:
        if state._organize_state["running"]:
            return {"status": "already_running", "progress": state._organize_state["progress"]}
        state._organize_state["running"] = True
        state._organize_state["started_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        state._organize_state["progress"] = {"status": "scanning"}

    def _progress_cb(stats: Dict[str, Any]) -> None:
        with state._organize_lock:
            state._organize_state["progress"] = dict(stats)

    def _run() -> None:
        try:
            res = run_organize_pipeline(
                limit_per_dir=limit_per_dir,
                run_type=run_type,
                enable_ocr=enable_ocr,
                max_workers=6,
                progress_callback=_progress_cb,
            )
            with state._organize_lock:
                state._organize_state["last_result"] = res
                state._organize_state["progress"] = res
        except Exception:
            logger.exception("Error in background organize pipeline")
        finally:
            with state._organize_lock:
                state._organize_state["running"] = False

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return {"status": "started", "run_type": run_type}


def scheduler_tick(now_ts: float) -> bool:
    """One scheduler check; returns True when it started a scheduled organize run."""
    conn = get_conn()
    try:
        cfg = conn.execute("SELECT * FROM user_interest_config WHERE id = 1").fetchone()
        if not cfg or not cfg["schedule_enabled"]:
            return False
        interval_sec = max(1, int(cfg["schedule_interval_hours"] or 24)) * 3600
        try:
            last_ts = float(cfg["last_scheduled_at"] or "")
        except ValueError:
            last_ts = None
        # Never recorded (or unreadable): start the clock now; the first run comes one interval later
        due = last_ts is not None and now_ts - last_ts >= interval_sec
        if last_ts is None or due:
            conn.execute(
                "UPDATE user_interest_config SET last_scheduled_at = ? WHERE id = 1",
                (str(now_ts),),
            )
            conn.commit()
    finally:
        conn.close()
    if due:
        start_background_organize(limit_per_dir=None, run_type="scheduled", enable_ocr=True)
    return due


def briefing_scheduler_tick(now_dt: datetime.datetime) -> bool:
    """Trigger one daily briefing run at/after configured local HH:MM when no run exists today."""
    try:
        sched = config.get_briefing_schedule_config()
        if not sched["enabled"] or now_dt.strftime("%H:%M") < sched["time"]:
            return False
        cap_cny = config.get_briefing_cap_cny()
        model = config.get_briefing_model()
    except ValueError:
        return False
    today_str = datetime.date.today().isoformat()
    conn = get_conn()
    try:
        existing = conn.execute("SELECT id FROM briefing_runs WHERE brief_date = ? LIMIT 1", (today_str,)).fetchone()
        if existing:
            return False
    finally:
        conn.close()
    if not deepseek_client.api_key() or deepseek_client.today_cost(("briefing",)) >= cap_cny:
        return False
    try:
        run_id, brief_date, already_ready = store.acquire_briefing_lease(
            store.LeaseRequest(db_path=DB_PATH, trigger_source="schedule", force=False)
        )
    except (BriefingLeaseConflict, ValueError):
        return False
    if already_ready:
        return False
    opts = run_daily.DailyRunOptions(trigger_source="schedule", db_path=DB_PATH)
    try:
        threading.Thread(target=_execute_refresh_worker, args=(opts, run_id, brief_date, model), daemon=True).start()
    except Exception as exc:
        store.mark_run_failed(DB_PATH, run_id, str(exc))
        raise
    return True


def book_list_tick(now_ts: float) -> bool:
    """Pull the other computer's wishlist once a day (and after a restart); True when a new copy arrived."""
    global _next_book_list_pull
    if now_ts < _next_book_list_pull or not book_list_url():
        return False
    _next_book_list_pull = now_ts + BOOK_LIST_RETRY_SEC
    try:
        pull_book_list()
    except PullError as exc:
        logger.warning("Wishlist not pulled, next try in an hour: %s", exc)
        return False
    _next_book_list_pull = now_ts + BOOK_LIST_PULL_INTERVAL_SEC
    return True


def scheduler_daemon() -> None:
    """Checks every 60s whether a book organization, the daily briefing or the wishlist pull is due."""
    while not _bg_stop.is_set():
        if _bg_stop.wait(60):
            break
        try:
            scheduler_tick(time.time())
        except Exception:
            logger.exception("Scheduler tick failed in background daemon")
        try:
            briefing_scheduler_tick(datetime.datetime.now())
        except Exception:
            logger.exception("Briefing scheduler tick failed in background daemon")
        try:
            book_list_tick(time.time())
        except Exception:
            logger.exception("Wishlist pull failed in background daemon")


def backup_daemon() -> None:
    """Daily consistent DB snapshot into backups/ (first one at startup unless a recent one exists)."""
    while not _bg_stop.is_set():
        try:
            # Restarts (updates, a crash loop under launchd) must not each add a copy: the rotation keeps only the
            # newest 7, so a burst of restarts would replace a week of history with copies of the same minute.
            if newest_backup_age_sec() >= DAILY_BACKUP_MIN_AGE_SEC:
                backup_database()
        except Exception:
            logger.exception("Database backup failed in background daemon")
        if _bg_stop.wait(24 * 3600):
            break
