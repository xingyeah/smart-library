"""Briefing feeds, memory and wishlist endpoints."""

import sqlite3
from typing import Any, Dict, List, Optional

import config
from database import DB_PATH, get_conn, write_tx
from briefing import feeds as feed_mod
from briefing import fetch as fetch_mod, gmail_imap, opml as opml_mod, select, wishlist
from briefing.fetch import _utc_iso
from http_api.handlers.briefing import _problem
from http_api.responses import send_json, send_problem
from zlibfetch.settings import SettingsError


def _redact_feed(item: Dict[str, Any]) -> Dict[str, Any]:
    cleaned = dict(item)
    cleaned["url"] = feed_mod.redact_url_userinfo(cleaned.get("url"))
    cleaned["last_error"] = feed_mod.redact_url_userinfo(cleaned.get("last_error"))
    return cleaned


def handle_get_briefing_feeds(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """GET /api/briefing/feeds: List feeds with redacted URL/diagnostics and proxy/Gmail status."""
    conn = get_conn()
    try:
        items = feed_mod.list_feeds(conn)
    finally:
        conn.close()
    email_addr, app_pwd = gmail_imap.load_gmail_credentials()
    send_json(
        handler,
        {
            "feeds": [_redact_feed(item) for item in items],
            "proxy_configured": bool(config.get_briefing_proxy()),
            "gmail_configured": bool(email_addr and app_pwd),
            "gmail_email_masked": gmail_imap.mask_email(email_addr) if email_addr else "",
        },
    )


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
        created = feed_mod.add_feed(DB_PATH, spec)
    except sqlite3.IntegrityError:
        send_problem(handler, _problem(400, "briefing_duplicate_feed", "Duplicate feed URL", "This RSS/Atom URL already exists."))
        return
    except (ValueError, OSError) as exc:
        send_problem(handler, _problem(400, "briefing_invalid_feed", "Invalid feed parameters", str(exc)))
        return
    send_json(handler, {"ok": True, "feed": _redact_feed(created)})


def _parse_feed_id(raw_id: Any) -> Optional[int]:
    if isinstance(raw_id, (bool, float)):
        return None
    try:
        feed_id = int(raw_id)
    except (TypeError, ValueError):
        return None
    return feed_id if feed_id > 0 else None


def _feed_action_test_gmail(handler: Any, body: Dict[str, Any]) -> None:
    try:
        proxy_url = fetch_mod.validate_proxy_url(config.get_briefing_proxy())
    except ValueError as exc:
        send_problem(handler, _problem(400, "briefing_invalid_config", "Invalid briefing proxy", str(exc)))
        return
    label = str(body.get("label") or "Newsletter").strip()
    send_json(handler, gmail_imap.test_gmail_connection(label=label, proxy_url=proxy_url))


def _feed_action_update_min_chars(handler: Any, feed_id: int, body: Dict[str, Any]) -> None:
    try:
        min_chars = feed_mod.validate_min_body_chars(body.get("min_body_chars"))
    except ValueError as exc:
        send_problem(handler, _problem(400, "briefing_invalid_feed", "Invalid min_body_chars", str(exc)))
        return
    with write_tx(DB_PATH) as conn:
        updated = feed_mod.update_feed_min_chars(conn, feed_id, min_chars)
    if not updated:
        send_problem(handler, _problem(404, "briefing_feed_not_found", "Feed not found", f"No feed with id={feed_id}."))
        return
    send_json(handler, {"ok": True, "feed": _redact_feed(updated)})


def handle_get_briefing_feeds_opml(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """GET /api/briefing/feeds/opml: Export non-Gmail briefing feeds as OPML 2.0 XML."""
    conn = get_conn()
    try:
        items = feed_mod.list_feeds(conn)
    finally:
        conn.close()
    xml_bytes = opml_mod.export_opml(items).encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", "application/xml; charset=utf-8")
    handler.send_header("Content-Disposition", 'attachment; filename="briefing-feeds.opml"')
    handler.send_header("Content-Length", str(len(xml_bytes)))
    handler.end_headers()
    handler.wfile.write(xml_bytes)


def _feed_action_import_opml(handler: Any, body: Dict[str, Any]) -> None:
    raw_opml = body.get("opml")
    pool = str(body.get("pool") or "interest").strip()
    if not isinstance(raw_opml, str) or not raw_opml.strip():
        send_problem(handler, _problem(400, "briefing_invalid_opml", "Missing OPML content", "Provide non-empty 'opml' XML text."))
        return
    try:
        result = opml_mod.import_opml(DB_PATH, raw_opml, default_pool=pool)
    except ValueError as exc:
        send_problem(handler, _problem(400, "briefing_invalid_opml", "Invalid OPML", str(exc)))
        return
    send_json(handler, {"ok": True, **result})


def _feed_action_delete(handler: Any, feed_id: int) -> None:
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


def handle_post_briefing_feeds(handler: Any, qs: Dict[str, List[str]], body: Dict[str, Any]) -> None:
    """POST /api/briefing/feeds: Add, update min_body_chars, toggle, or delete RSS feeds."""
    action = str(body.get("action") or "add").strip()
    if action == "add":
        _feed_action_add(handler, body)
        return
    if action == "test_gmail":
        _feed_action_test_gmail(handler, body)
        return
    if action == "import_opml":
        _feed_action_import_opml(handler, body)
        return
    if action not in ("toggle", "update_min_chars", "delete"):
        send_problem(handler, _problem(400, "briefing_invalid_feed_action", "Unknown feed action", f"Unsupported action={action!r}."))
        return
    feed_id = _parse_feed_id(body.get("id"))
    if feed_id is None:
        send_problem(handler, _problem(400, "briefing_invalid_feed", "Invalid feed id", "Feed id must be a positive integer."))
        return
    if action == "update_min_chars":
        _feed_action_update_min_chars(handler, feed_id, body)
        return
    if action == "delete":
        _feed_action_delete(handler, feed_id)
        return
    with write_tx(DB_PATH) as conn:
        updated = feed_mod.toggle_feed(conn, feed_id, bool(body.get("is_enabled", True)))
    if not updated:
        send_problem(handler, _problem(404, "briefing_feed_not_found", "Feed not found", f"No feed with id={feed_id}."))
        return
    send_json(handler, {"ok": True, "feed": _redact_feed(updated)})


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
    if action == "reconcile":
        send_json(handler, {"ok": True, **wishlist.reconcile_all_wishlist(DB_PATH)})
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
