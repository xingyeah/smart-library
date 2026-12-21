"""Daily Briefing CLI orchestrator with Agent-Ready structured error contract."""

import argparse
from dataclasses import dataclass
import json
import logging
from pathlib import Path
import sys
import traceback
from typing import Any, Dict, List

_THIS_DIR = str(Path(__file__).resolve().parent)
_BACKEND_DIR = str(Path(__file__).resolve().parents[1])
# Strip backend/briefing from sys.path so stdlib `import select` is never shadowed by briefing/select.py.
sys.path[:] = [_BACKEND_DIR] + [p for p in sys.path if p not in (_THIS_DIR, _BACKEND_DIR)]

import config
from database import DB_PATH, init_db
import deepseek_client
from briefing import (
    BriefingBudgetError,
    BriefingConfigError,
    BriefingEmptyPoolError,
    BriefingError,
    BriefingLeaseConflict,
)
from briefing import feeds, fetch, ground, select, store, wishlist

EXIT_OK = 0
EXIT_UNEXPECTED = 1
EXIT_CONFIG = 2
EXIT_LEASE_CONFLICT = 3
EXIT_BUDGET_OR_KEY = 4
EXIT_EMPTY_POOL = 5


@dataclass(frozen=True)
class DailyRunOptions:
    """Validated runtime options for one Daily Briefing pipeline execution."""

    force: bool = False
    dry_run: bool = False
    no_llm: bool = False
    skip_fetch: bool = False
    window_hours: int = 36
    cooldown_days: int = 14
    json_output: bool = False
    trigger_source: str = "cli"
    db_path: Path = DB_PATH


def _log_briefing_trace(code: str, detail: str, trace_text: str) -> None:
    clean_detail = feeds.redact_url_userinfo(detail)
    clean_trace = feeds.redact_url_userinfo(trace_text)
    try:
        log_dir = config.DATA_DIR / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        with (log_dir / "briefing.log").open("a", encoding="utf-8") as fh:
            fh.write(f"[{code}] {clean_detail}\n{clean_trace}\n")
    except OSError as exc:
        logging.getLogger("briefing").warning("Failed writing briefing.log: %s", exc)


def _emit_agent_error(payload: Dict[str, Any], exit_code: int) -> int:
    clean_what = feeds.redact_url_userinfo(payload.get("what") or "")
    clean_trace = feeds.redact_url_userinfo(payload.get("trace") or "")
    trace_lines = clean_trace.strip().splitlines()
    compact_trace = "\n".join(trace_lines[-5:]) if trace_lines else ""
    _log_briefing_trace(str(payload.get("code") or "briefing_error"), clean_what, clean_trace)
    out = {
        "code": payload.get("code"),
        "what": clean_what,
        "fix": payload.get("fix"),
        "recovery": payload.get("recovery"),
        "context": payload.get("context") or {},
        "trace": compact_trace,
    }
    sys.stderr.write(json.dumps(out, ensure_ascii=False) + "\n")
    return exit_code


def _validate_preconditions(opts: DailyRunOptions) -> str:
    if opts.window_hours <= 0 or opts.window_hours > 24 * 30:
        raise BriefingConfigError("briefing_invalid_window", f"window_hours out of range: {opts.window_hours}", "Pass --window-hours between 1 and 720.")
    if opts.cooldown_days < 0 or opts.cooldown_days > 365:
        raise BriefingConfigError("briefing_invalid_cooldown", f"cooldown_days out of range: {opts.cooldown_days}", "Pass --cooldown-days between 0 and 365.")
    config.get_briefing_wishlist_path()
    config.get_briefing_cap_cny()
    fetch.validate_proxy_url(config.get_briefing_proxy())
    if opts.no_llm:
        return ""
    model = config.get_briefing_model()
    if not deepseek_client.api_key():
        raise BriefingBudgetError(
            "briefing_api_key_missing",
            "DEEPSEEK_API_KEY is missing and --no-llm was not set",
            "Set DEEPSEEK_API_KEY or pass --no-llm for rule-based fallback.",
        )
    return model


def _execute_stages(opts: DailyRunOptions, model: str, brief_date: str) -> Dict[str, Any]:
    fetch_stats = {"feeds_total": 0, "feeds_ok": 0, "feeds_failed": 0, "items_inserted": 0}
    if not opts.skip_fetch:
        fetch_stats = fetch.fetch_all_enabled_feeds(opts.db_path)
    sel = select.select_daily_topics(
        select.SelectRequest(
            db_path=opts.db_path,
            window_hours=opts.window_hours,
            no_llm=opts.no_llm,
            dry_run=opts.dry_run,
            model=model,
        )
    )
    total_cost = float(sel.get("cost_cny") or 0.0)
    excluded_cats = list((sel.get("profile") or {}).get("excluded_categories") or [])
    gctx = ground.GroundContext(
        db_path=opts.db_path,
        cooldown_days=opts.cooldown_days,
        no_llm=opts.no_llm,
        model=model,
        memory_overlay=str((sel.get("profile") or {}).get("memory_overlay") or ""),
    )
    grounded_slots: List[Dict[str, Any]] = []
    for slot in sel["slots"]:
        grounded, slot_cost = ground.ground_slot(slot, gctx, excluded_cats)
        grounded_slots.append(grounded)
        total_cost += float(slot_cost)
    return {
        "brief_date": brief_date,
        "fetch": fetch_stats,
        "slots": grounded_slots,
        "cost_cny": round(total_cost, 6),
        "degraded_reason": sel.get("degraded_reason") or "",
    }


def complete_briefing_run(db_path: Path, run_id: int, res: Dict[str, Any]) -> int:
    """Persist finished briefing slots (res, as _execute_stages returns it) and auto-export unowned English missing_books."""
    brief_date = res["brief_date"]
    store.finalize_briefing_run(
        db_path,
        store.BriefingOutcome(
            run_id=run_id,
            brief_date=brief_date,
            slots=res["slots"],
            cost_cny=res["cost_cny"],
            degraded_reason=res["degraded_reason"],
        ),
    )
    try:
        return wishlist.auto_export_missing_books(db_path, brief_date, res["slots"])
    except Exception as exc:
        logging.getLogger("briefing").warning("Auto-export missing_books failed: %s", exc)
        return 0


def run_daily_pipeline(opts: DailyRunOptions) -> Dict[str, Any]:
    """Execute full Daily Briefing pipeline with cross-process lease safety and dry-run isolation."""
    init_db(opts.db_path)
    model = _validate_preconditions(opts)
    if opts.dry_run:
        import datetime

        res = _execute_stages(opts, model, datetime.date.today().isoformat())
        res["dry_run"] = True
        return res
    run_id, brief_date, already_ready = store.acquire_briefing_lease(
        store.LeaseRequest(db_path=opts.db_path, trigger_source=opts.trigger_source, force=opts.force)
    )
    if already_ready:
        return {"run_id": run_id, "brief_date": brief_date, "already_ready": True, "slots": []}
    try:
        res = _execute_stages(opts, model, brief_date)
        res["wishlist_exported"] = complete_briefing_run(opts.db_path, run_id, res)
        res["run_id"] = run_id
        res["already_ready"] = False
        return res
    except deepseek_client.DailyCapReached as exc:
        store.mark_run_cap_reached(opts.db_path, run_id, str(exc))
        raise BriefingBudgetError("briefing_cap_reached", str(exc), "Raise AI_BRIEFING_CAP_CNY or pass --no-llm.") from exc
    except BriefingError:
        store.mark_run_failed(opts.db_path, run_id, "briefing pipeline error")
        raise
    except Exception as exc:
        store.mark_run_failed(opts.db_path, run_id, str(exc))
        raise


def _print_result(res: Dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return
    if res.get("already_ready"):
        print(f"Daily Briefing {res['brief_date']} already ready (run_id={res['run_id']}); pass --force to regenerate.")
        return
    prefix = "[DRY RUN] " if res.get("dry_run") else ""
    print(f"{prefix}Daily Briefing {res['brief_date']} (slots={len(res.get('slots') or [])}, cost=¥{res.get('cost_cny', 0):.4f})")
    for slot in res.get("slots") or []:
        books = (slot.get("payload") or {}).get("books") or []
        print(f"  - [{slot['slot_type']}] {slot['topic']} (books={len(books)})")


def add_briefing_args(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Attach Daily Briefing CLI flags cleanly to standalone or main cli.py parser."""
    parser.add_argument("--force", action="store_true", help="Force regenerate even when today's briefing is ready")
    parser.add_argument("--dry-run", action="store_true", help="Run read/synthesis preview without persisting briefing outputs")
    parser.add_argument("--no-llm", action="store_true", help="Run rule-based fallback without DeepSeek API calls")
    parser.add_argument("--skip-fetch", action="store_true", help="Skip network RSS fetch and reuse existing feed_items")
    parser.add_argument("--window-hours", type=int, default=36, help="Candidate lookback window in hours (default: 36)")
    parser.add_argument("--cooldown-days", type=int, default=14, help="Recommendation cooldown days (default: 14)")
    parser.add_argument("--json", dest="json_output", action="store_true", help="Print structured JSON result")
    return parser


def run_cli_args(args: argparse.Namespace) -> int:
    """Execute Daily Briefing CLI namespace with structured error exit codes."""
    opts = DailyRunOptions(
        force=bool(getattr(args, "force", False)),
        dry_run=bool(getattr(args, "dry_run", False)),
        no_llm=bool(getattr(args, "no_llm", False)),
        skip_fetch=bool(getattr(args, "skip_fetch", False)),
        window_hours=int(getattr(args, "window_hours", 36)),
        cooldown_days=int(getattr(args, "cooldown_days", 14)),
        json_output=bool(getattr(args, "json_output", False)),
    )
    try:
        res = run_daily_pipeline(opts)
        _print_result(res, opts.json_output)
        return EXIT_OK
    except (BriefingConfigError, ValueError) as exc:
        code = getattr(exc, "code", "briefing_invalid_config")
        fix = getattr(exc, "fix", "Check briefing config values or CLI arguments.")
        return _emit_agent_error({"code": code, "what": str(exc), "fix": fix, "recovery": "retry_with_fixed_args", "trace": traceback.format_exc()}, EXIT_CONFIG)
    except BriefingLeaseConflict as exc:
        return _emit_agent_error({"code": exc.code, "what": str(exc), "fix": exc.fix, "recovery": "wait_and_retry", "context": {"run_id": exc.run_id, "lease_expires_at": exc.lease_expires_at}}, EXIT_LEASE_CONFLICT)
    except BriefingBudgetError as exc:
        return _emit_agent_error({"code": exc.code, "what": str(exc), "fix": exc.fix, "recovery": "use_no_llm_or_raise_cap"}, EXIT_BUDGET_OR_KEY)
    except BriefingEmptyPoolError as exc:
        return _emit_agent_error({"code": exc.code, "what": str(exc), "fix": exc.fix, "recovery": "fetch_or_widen_window"}, EXIT_EMPTY_POOL)
    except Exception as exc:
        return _emit_agent_error({"code": "briefing_unexpected_error", "what": str(exc), "fix": "Inspect data/logs/briefing.log", "recovery": "report_or_retry", "trace": traceback.format_exc()}, EXIT_UNEXPECTED)


def main() -> None:
    parser = add_briefing_args(argparse.ArgumentParser(description="每日思想早报（Daily Briefing）生成器"))
    sys.exit(run_cli_args(parser.parse_args()))


if __name__ == "__main__":
    main()
