"""Integration and unit tests for Daily Briefing C2 HTTP API, wishlist loop, and scheduler."""

import datetime
import io
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import config  # noqa: E402
from database import get_conn, init_db, write_tx  # noqa: E402
import deepseek_client as ds  # noqa: E402
from http_api import background  # noqa: E402
from http_api.handlers import briefing as briefing_h  # noqa: E402
from http_api.handlers import briefing_feeds as briefing_feeds_h, briefing_reground as briefing_reground_h  # noqa: E402
from http_api.routes import build_default_router  # noqa: E402
from briefing import feeds as feed_mod, run_daily, wishlist  # noqa: E402
from zlibfetch.settings import load_settings  # noqa: E402


class _MockHttpHandler:
    """Minimal in-memory HTTP handler capturing status, headers, and JSON body."""

    def __init__(self) -> None:
        self.status = 0
        self.headers = {}
        self.wfile = io.BytesIO()

    def send_response(self, code: int) -> None:
        self.status = code

    def send_header(self, k: str, v: str) -> None:
        self.headers[k] = v

    def end_headers(self) -> None:
        return None

    def json_body(self) -> dict:
        return json.loads(self.wfile.getvalue().decode("utf-8"))


class _BriefingApiCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db_path = self.root / "library.db"
        self.data_dir = self.root / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.wl_path = self.root / "briefing_wishlist.md"
        self.cfg_path = self.root / "config.json"
        self.cfg_path.write_text("{}", encoding="utf-8")
        init_db(self.db_path)

        self.router = build_default_router()
        self._patches = [
            mock.patch.object(config, "BASE_DIR", self.root),
            mock.patch.object(config, "DATA_DIR", self.data_dir),
            mock.patch.object(config, "DB_PATH", self.db_path),
            mock.patch.object(config, "CONFIG_PATH", self.cfg_path),
            mock.patch.object(briefing_h, "DB_PATH", self.db_path),
            mock.patch.object(briefing_feeds_h, "DB_PATH", self.db_path),
            mock.patch.object(briefing_reground_h, "DB_PATH", self.db_path),
            mock.patch.object(background, "DB_PATH", self.db_path),
            mock.patch.object(briefing_h, "get_conn", lambda: get_conn(self.db_path)),
            mock.patch.object(briefing_feeds_h, "get_conn", lambda: get_conn(self.db_path)),
            mock.patch.object(briefing_reground_h, "get_conn", lambda: get_conn(self.db_path)),
            mock.patch.object(background, "get_conn", lambda: get_conn(self.db_path)),
            mock.patch.object(ds, "get_conn", lambda: get_conn(self.db_path)),
            mock.patch.object(wishlist, "get_conn", lambda p=None: get_conn(self.db_path)),
            mock.patch.object(wishlist, "write_tx", lambda p=None: write_tx(self.db_path)),
            mock.patch.dict("os.environ", {"LIBRARY_BRIEFING_WISHLIST_PATH": str(self.wl_path)}),
        ]
        for p in self._patches:
            p.start()
            self.addCleanup(p.stop)

    def _call(self, method: str, path: str, qs=None, body=None) -> _MockHttpHandler:
        h = _MockHttpHandler()
        matched = self.router.dispatch(h, method, path, qs or {}, body or {})
        self.assertTrue(matched, f"Route not matched: {method} {path}")
        return h

    def _seed_issue(self, brief_date: str, status: str = "ready", book_id: int = 10, missing_en: str = "Drift into Failure") -> int:
        with write_tx(self.db_path) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO books (id, dedup_key, title, norm_title, author, norm_author, category, reading_status, is_deleted) "
                "VALUES (?, ?, 'Systems Book', 'systems book', 'Meadows', 'meadows', '计算机与AI', 'unread', 0)",
                (book_id, f"dk-{book_id}"),
            )
            cur = conn.execute(
                "INSERT INTO briefing_runs (brief_date, trigger_source, status, lease_expires_at, started_at, finished_at) "
                "VALUES (?, 'cli', ?, '2026-12-16T01:00:00Z', '2026-12-16T00:00:00Z', '2026-12-16T00:01:00Z')",
                (brief_date, status),
            )
            run_id = int(cur.lastrowid)
            payload = {
                "slot_status": "ready",
                "phenomenon": "P",
                "mechanism": "M",
                "perspectives": ["V1"],
                "open_question": "Q?",
                "sources": [{"feed_id": 1, "feed_item_id": 1, "title": "Good", "url": "javascript:alert(1)", "feed_name": "Pub"}],
                "books": [{"book_id": book_id, "role": "核心", "why": "Match", "book_anchor": "A", "source_anchor": "S", "chapter_hint": "Ch 4"}],
                "missing_books": [{"title_en": missing_en, "title_zh": "漂向失败", "author": "Sidney Dekker", "why": "Gap"}],
            }
            conn.execute(
                "INSERT INTO daily_briefings (run_id, brief_date, slot_index, slot_type, topic, payload_json, created_at) "
                "VALUES (?, ?, 0, 'public', 'Resilience', ?, '2026-12-16T00:01:00Z')",
                (run_id, brief_date, json.dumps(payload)),
            )
            return run_id


class BriefingApiTests(_BriefingApiCase):
    def test_01_today_hydrates_books_strips_js_url_and_projects_expired_lease(self) -> None:
        today = datetime.date.today().isoformat()
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        self._seed_issue(yesterday, status="ready", book_id=10)
        with write_tx(self.db_path) as conn:
            conn.execute(
                "INSERT INTO briefing_runs (brief_date, trigger_source, status, lease_expires_at, started_at) "
                "VALUES (?, 'manual', 'running', '2020-01-01T00:00:00Z', '2020-01-01T00:00:00Z')",
                (today,),
            )
        res = self._call("GET", "/api/briefing/today")
        self.assertEqual(res.status, 200)
        data = res.json_body()
        self.assertTrue(data["is_fallback"])
        self.assertEqual(data["fallback_from"], yesterday)
        self.assertEqual(data["latest_run"]["status"], "lease_expired")
        slot = data["slots"][0]
        self.assertEqual(slot["payload"]["sources"][0]["url"], "")
        self.assertEqual(slot["payload"]["books"][0]["title"], "Systems Book")

    def test_02_today_hydrates_live_running_retry_after_and_acquired_wishlist(self) -> None:
        today = datetime.date.today().isoformat()
        self._seed_issue(today, status="ready", book_id=10, missing_en="Drift into Failure")
        future_iso = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with write_tx(self.db_path) as conn:
            conn.execute(
                "INSERT INTO books (id, dedup_key, title, norm_title, author, norm_author, category, reading_status, is_deleted) "
                "VALUES (77, 'dk-77', '漂向失败 (Drift into Failure)', 'drift into failure', 'Sidney Dekker', 'sidney dekker', '其他', 'unread', 0)"
            )
            conn.execute(
                "INSERT INTO briefing_wishlist (title_en, title_zh, author, zlib_status, exported_to_md) "
                "VALUES ('Drift into Failure', '漂向失败', 'Sidney Dekker', 'verified', 1)"
            )
            conn.execute(
                "INSERT INTO briefing_runs (brief_date, trigger_source, status, lease_expires_at, started_at) "
                "VALUES (?, 'manual', 'running', ?, ?)",
                (today, future_iso, future_iso),
            )
        data = self._call("GET", "/api/briefing/today").json_body()
        self.assertEqual(data["latest_run"]["status"], "running")
        self.assertGreater(data["latest_run"]["retry_after_seconds"], 0)
        mb = data["slots"][0]["payload"]["missing_books"][0]
        self.assertEqual(mb["wishlist_status"], "acquired")
        self.assertEqual(mb["matched_book_id"], 77)

    def test_03_archive_lists_dates_validates_date_and_loads_day(self) -> None:
        self._seed_issue("2026-12-10", status="ready", book_id=10)
        bad = self._call("GET", "/api/briefing/archive", qs={"date": ["not-a-date"]})
        self.assertEqual(bad.status, 400)
        self.assertEqual(bad.headers.get("Content-Type"), "application/problem+json; charset=utf-8")
        self.assertEqual(bad.json_body()["code"], "briefing_invalid_date")

        ok = self._call("GET", "/api/briefing/archive", qs={"date": ["2026-12-10"]})
        self.assertEqual(ok.status, 200)
        self.assertIn("2026-12-10", ok.json_body()["available_dates"])
        self.assertEqual(len(ok.json_body()["slots"]), 1)

    def test_04_refresh_sync_preflights_429_409_200_and_202(self) -> None:
        with mock.patch("http_api.handlers.briefing.deepseek_client.api_key", return_value="k"), \
             mock.patch("http_api.handlers.briefing.deepseek_client.today_cost", return_value=6.0):
            r429 = self._call("POST", "/api/briefing/refresh", body={})
            self.assertEqual(r429.status, 429)
            self.assertEqual(r429.json_body()["code"], "briefing_cap_reached")

        today = datetime.date.today().isoformat()
        self._seed_issue(today, status="ready", book_id=10)
        with mock.patch("http_api.handlers.briefing.deepseek_client.api_key", return_value="k"), \
             mock.patch("http_api.handlers.briefing.deepseek_client.today_cost", return_value=0.0):
            r200 = self._call("POST", "/api/briefing/refresh", body={"force": False})
            self.assertEqual(r200.status, 200)
            self.assertTrue(r200.json_body()["already_ready"])

        future_iso = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with write_tx(self.db_path) as conn:
            conn.execute("INSERT INTO briefing_runs (brief_date, trigger_source, status, lease_expires_at, started_at) VALUES (?, 'cli', 'running', ?, ?)", (today, future_iso, future_iso))
        with mock.patch("http_api.handlers.briefing.deepseek_client.api_key", return_value="k"), \
             mock.patch("http_api.handlers.briefing.deepseek_client.today_cost", return_value=0.0), \
             mock.patch("http_api.handlers.briefing.threading.Thread") as th_409:
            r409 = self._call("POST", "/api/briefing/refresh", body={"force": True})
            self.assertEqual(r409.status, 409)
            self.assertEqual(r409.json_body()["code"], "briefing_lease_conflict")
            th_409.return_value.start.assert_not_called()

        with write_tx(self.db_path) as conn:
            conn.execute("UPDATE briefing_runs SET status = 'failed' WHERE status = 'running'")
        with mock.patch("http_api.handlers.briefing.deepseek_client.api_key", return_value="k"), \
             mock.patch("http_api.handlers.briefing.deepseek_client.today_cost", return_value=0.0), \
             mock.patch("http_api.handlers.briefing.threading.Thread") as th_cls:
            r202 = self._call("POST", "/api/briefing/refresh", body={"force": True})
            self.assertEqual(r202.status, 202)
            self.assertEqual(r202.json_body()["status"], "running")
            th_cls.return_value.start.assert_called_once()

    def test_05_feedback_validation_and_upsert_preserves_date_isolation(self) -> None:
        bad = self._call("POST", "/api/briefing/feedback", body={"brief_date": "2026-12-16", "slot_index": 0, "signal": "bad"})
        self.assertEqual(bad.status, 400)
        too_long = self._call("POST", "/api/briefing/feedback", body={"brief_date": "2026-12-16", "slot_index": 0, "signal": "shallow", "note": "x" * 501})
        self.assertEqual(too_long.status, 400)

        ok1 = self._call("POST", "/api/briefing/feedback", body={"brief_date": "2026-12-16", "slot_index": 0, "topic": "T", "signal": "useful", "note": ""})
        ok2 = self._call("POST", "/api/briefing/feedback", body={"brief_date": "2026-12-16", "slot_index": 0, "topic": "T", "signal": "shallow", "note": "too broad"})
        self.assertEqual(ok1.status, 200)
        self.assertEqual(ok2.json_body()["feedback"]["signal"], "shallow")

        with write_tx(self.db_path) as conn:
            conn.execute("INSERT INTO briefing_runs (brief_date, trigger_source, status, started_at, lease_expires_at) VALUES ('2026-12-16', 'manual', 'ready', '2026-12-16T01:00:00Z', '2026-12-16T01:05:00Z')")
            old_run_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO daily_briefings (run_id, brief_date, slot_index, slot_type, topic, payload_json, created_at) "
                "VALUES (?, '2026-12-16', 0, 'public', 'T', ?, '2026-12-16T01:00:00Z')",
                (old_run_id, json.dumps({"phenomenon": "old", "books": []})),
            )
            conn.execute("INSERT INTO briefing_runs (brief_date, trigger_source, status, started_at, lease_expires_at) VALUES ('2026-12-16', 'manual', 'ready', '2026-12-16T02:00:00Z', '2026-12-16T02:05:00Z')")
            new_run_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO daily_briefings (run_id, brief_date, slot_index, slot_type, topic, payload_json, created_at) "
                "VALUES (?, '2026-12-16', 0, 'public', 'Brand New Topic', ?, '2026-12-16T02:00:00Z')",
                (new_run_id, json.dumps({"phenomenon": "new", "books": []})),
            )
        arch_new = self._call("GET", "/api/briefing/archive", qs={"date": ["2026-12-16"]}).json_body()
        self.assertEqual(arch_new["feedback"], {})
        self.assertEqual(arch_new["run_id"], new_run_id)
        arch_old = self._call("GET", "/api/briefing/archive", qs={"date": ["2026-12-16"], "run_id": [str(old_run_id)]}).json_body()
        self.assertEqual(arch_old["run_id"], old_run_id)
        self.assertEqual(arch_old["feedback"]["0"]["signal"], "shallow")

        hist = self._call("GET", "/api/briefing/history").json_body()
        self.assertGreaterEqual(len(hist["items"]), 2)
        topics = [it["topic"] for it in hist["items"]]
        self.assertIn("Brand New Topic", topics)
        self.assertIn("T", topics)

        today_new = self._call("GET", "/api/briefing/today").json_body()
        self.assertEqual(today_new["feedback"], {})
        ok3 = self._call("POST", "/api/briefing/feedback", body={"brief_date": "2026-12-16", "slot_index": 0, "topic": "Brand New Topic", "signal": "useful", "note": ""})
        self.assertEqual(ok3.status, 200)
        with write_tx(self.db_path) as conn:
            rows = conn.execute("SELECT topic FROM briefing_feedback WHERE brief_date = '2026-12-16' AND slot_index = 0 ORDER BY id").fetchall()
        self.assertEqual([r["topic"] for r in rows], ["T", "Brand New Topic"])

    def test_06_feeds_redaction_proxy_flag_add_toggle_and_builtin_protection(self) -> None:
        with write_tx(self.db_path) as conn:
            conn.execute("UPDATE briefing_feeds SET last_error = 'err https://alice:pw@host.test/feed' WHERE id = 1")
        with mock.patch.dict("os.environ", {"LIBRARY_BRIEFING_PROXY": "http://user:pw@127.0.0.1:7890"}):
            res_get = self._call("GET", "/api/briefing/feeds").json_body()
        self.assertTrue(res_get["proxy_configured"])
        self.assertNotIn("alice:pw", res_get["feeds"][0]["last_error"])

        r_del_builtin = self._call("POST", "/api/briefing/feeds", body={"action": "delete", "id": 1})
        self.assertEqual(r_del_builtin.status, 400)
        self.assertEqual(r_del_builtin.json_body()["code"], "builtin_protected")

        with mock.patch("briefing.feeds.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]):
            r_add = self._call("POST", "/api/briefing/feeds", body={"action": "add", "name": "Custom", "url": "https://example.org/rss", "pool": "interest", "category": "哲学"})
        self.assertEqual(r_add.status, 200)
        new_id = r_add.json_body()["feed"]["id"]
        r_dup = self._call("POST", "/api/briefing/feeds", body={"action": "add", "name": "Dup", "url": "https://example.org/rss", "pool": "interest"})
        self.assertEqual(r_dup.status, 400)
        r_tog = self._call("POST", "/api/briefing/feeds", body={"action": "toggle", "id": new_id, "is_enabled": False})
        self.assertEqual(r_tog.json_body()["feed"]["is_enabled"], 0)
        r_del = self._call("POST", "/api/briefing/feeds", body={"action": "delete", "id": new_id})
        self.assertEqual(r_del.status, 200)

    def test_adding_a_feed_resolves_dns_before_taking_the_write_lock(self) -> None:
        def resolve_while_another_writer_works(*_args, **_kwargs):
            other = sqlite3.connect(str(self.db_path), timeout=0)
            try:
                other.execute("BEGIN IMMEDIATE")  # raises "database is locked" if the request already holds the lock
                other.rollback()
            finally:
                other.close()
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

        with mock.patch("briefing.feeds.socket.getaddrinfo", side_effect=resolve_while_another_writer_works) as resolve:
            added = self._call("POST", "/api/briefing/feeds", body={"action": "add", "name": "Slow DNS", "url": "https://example.net/rss"})
        resolve.assert_called_once()
        self.assertEqual(added.status, 200)

    def test_07_memory_save_and_reset_override_triggers_zero_llm_redistill(self) -> None:
        with write_tx(self.db_path) as conn:
            conn.execute("INSERT INTO briefing_feedback (brief_date, slot_index, topic, signal, note, updated_at) VALUES ('2026-12-16', 0, '复杂系统', 'useful', '', '2026-12-16T01:00:00Z')")
        r_save = self._call("POST", "/api/briefing/memory", body={"action": "save", "manual_override": "Focus AI"})
        self.assertEqual(r_save.json_body()["memory"]["active_source"], "manual")

        r_reset_ov = self._call("POST", "/api/briefing/memory", body={"action": "reset", "scope": "override"})
        mem = r_reset_ov.json_body()["memory"]
        self.assertEqual(mem["active_source"], "auto")
        self.assertIn("复杂系统", mem["summary_text"])
        self.assertTrue(mem["last_distilled_at"])

        r_reset_all = self._call("POST", "/api/briefing/memory", body={"action": "reset", "scope": "all"})
        self.assertEqual(r_reset_all.json_body()["memory"]["summary_text"], "")

    def test_08_wishlist_add_zero_retry_probe_escapes_markdown_and_deduplicates(self) -> None:
        seen_client_props = {}

        class _FakeClient:
            retry_waits_seconds = (20.0, 60.0)
            search_timeout_seconds = 90

            def search(self, req):
                seen_client_props["waits"] = self.retry_waits_seconds
                seen_client_props["timeout"] = self.search_timeout_seconds
                return [SimpleNamespace(zlib_id="1:a")]

        with mock.patch("briefing.wishlist.ZlibClient", return_value=_FakeClient()):
            res1 = self._call(
                "POST",
                "/api/briefing/wishlist",
                body={"title_en": "# Bad | Title\nLine", "title_zh": "坏标题", "author": "> Evil", "why": "Reason | here", "brief_date": "2026-12-16", "topic": "Systems"},
            )
            self.assertEqual(res1.status, 200)
            self.assertEqual(res1.json_body()["zlib_status"], "verified")
            self.assertTrue(res1.json_body()["exported_to_md"])
            self.assertEqual(seen_client_props, {"waits": (), "timeout": 15})
            md = self.wl_path.read_text(encoding="utf-8")
            self.assertIn("## 待确认", md)
            row_part = md.split("## 待确认", 1)[0]
            self.assertIn("Bad   Title Line", row_part)
            self.assertNotIn("\n| > Evil", row_part)

            res_dup = self._call("POST", "/api/briefing/wishlist", body={"title_en": "# Bad | Title\nLine"})
            self.assertTrue(res_dup.json_body()["already_exists"])

        res_zh = self._call("POST", "/api/briefing/wishlist", body={"title_en": "", "title_zh": "仅中文专著"})
        self.assertEqual(res_zh.json_body()["zlib_status"], "zh_local_only")
        self.assertFalse(res_zh.json_body()["exported_to_md"])

    def test_09_wishlist_sync_preflight_validation_and_409_conflict(self) -> None:
        r_no_dir = self._call("POST", "/api/briefing/wishlist", body={"action": "sync"})
        self.assertEqual(r_no_dir.status, 400)
        self.assertEqual(r_no_dir.json_body()["code"], "briefing_wishlist_not_configured")

        dl_dir = self.root / "inbox_dl"
        dl_dir.mkdir()
        self.cfg_path.write_text(json.dumps({"zlib_download_dir": str(dl_dir)}), encoding="utf-8")
        r_bad_md = self._call("POST", "/api/briefing/wishlist", body={"action": "sync"})
        self.assertEqual(r_bad_md.status, 400)
        self.assertEqual(r_bad_md.json_body()["code"], "briefing_wishlist_malformed")

        self.wl_path.write_text("| 英文名 | 中文名 | 作者 | 推荐理由 | 日期 | 专题 |\n| --- | --- | --- | --- | --- | --- |\n\n## 待确认\n", encoding="utf-8")
        with mock.patch("briefing.wishlist.threading.Thread") as th_cls:
            r202 = self._call("POST", "/api/briefing/wishlist", body={"action": "sync"})
            self.assertEqual(r202.status, 202)
            th_cls.return_value.start.assert_called_once()
            r409 = self._call("POST", "/api/briefing/wishlist", body={"action": "sync"})
            self.assertEqual(r409.status, 409)
        wishlist._sync_state["running"] = False

        r_rec = self._call("POST", "/api/briefing/wishlist", body={"action": "reconcile"})
        self.assertEqual(r_rec.status, 200)
        self.assertTrue(r_rec.json_body()["ok"])

    def test_10_isolated_zlib_settings_never_touches_primary_state(self) -> None:
        dl_dir = self.root / "dl"
        dl_dir.mkdir()
        self.cfg_path.write_text(json.dumps({"zlib_download_dir": str(dl_dir)}), encoding="utf-8")
        self.wl_path.write_text("## 待确认\n", encoding="utf-8")
        s = load_settings(str(self.wl_path), state_dir=self.data_dir / "briefing_zlib")
        self.assertEqual(s.state_path, (self.data_dir / "briefing_zlib" / "zlib_state.sqlite").resolve())
        self.assertNotEqual(s.state_path, (self.data_dir / "zlib_state.sqlite").resolve())

    def test_11_dynamic_runtime_config_hot_reload_and_worker_exception_fallback(self) -> None:
        self.cfg_path.write_text(json.dumps({"briefing_proxy": "http://127.0.0.1:7891", "ai_briefing_cap_cny": 2.5, "briefing_model": "deepseek-v4-pro"}), encoding="utf-8")
        self.assertEqual(config.get_briefing_proxy(), "http://127.0.0.1:7891")
        self.assertEqual(config.get_briefing_cap_cny(), 2.5)
        self.assertEqual(config.get_briefing_model(), "deepseek-v4-pro")

        with write_tx(self.db_path) as conn:
            conn.execute("INSERT INTO briefing_runs (brief_date, trigger_source, status, lease_expires_at, started_at) VALUES ('2026-12-17', 'manual', 'running', '2099-01-01T00:00:00Z', '2026-12-17T00:00:00Z')")
        opts = run_daily.DailyRunOptions(db_path=self.db_path)
        with mock.patch("briefing.run_daily._execute_stages", side_effect=RuntimeError("boom")):
            briefing_h._execute_refresh_worker(opts, 1, "2026-12-17", "deepseek-flash")
        conn = get_conn(self.db_path)
        try:
            row = conn.execute("SELECT status, degraded_reason FROM briefing_runs WHERE id = 1").fetchone()
            self.assertEqual((row["status"], row["degraded_reason"]), ("failed", "boom"))
        finally:
            conn.close()

    def test_12_sync_worker_runs_ingest_when_inbox_non_empty(self) -> None:
        dl_dir = self.root / "inbox_dl"
        dest_dir = self.root / "lib_dest"
        dl_dir.mkdir()
        dest_dir.mkdir()
        self.cfg_path.write_text(json.dumps({"zlib_download_dir": str(dl_dir), "zlib_ingest_dest_dir": str(dest_dir)}), encoding="utf-8")
        self.wl_path.write_text("| 英文名 | 中文名 | 作者 | 推荐理由 | 日期 | 专题 |\n| --- | --- | --- | --- | --- | --- |\n\n## 待确认\n", encoding="utf-8")
        with mock.patch("briefing.wishlist.Runner") as runner_cls, \
             mock.patch("briefing.wishlist.count_inbox_books", return_value=2), \
             mock.patch("briefing.wishlist.run_ingest", return_value=2) as ingest_fn:
            runner_cls.return_value.run.return_value = SimpleNamespace(records=[], stop_reason="")
            wishlist._run_sync_worker(self.db_path, self.wl_path)
        ingest_fn.assert_called_once()
        st = wishlist.get_sync_status()
        self.assertFalse(st["running"])
        self.assertEqual(st["last_result"]["ingested"], 2)


class BriefingSchedulerUnitTests(_BriefingApiCase):
    def test_13_scheduler_respects_time_window_and_single_daily_attempt(self) -> None:
        early = datetime.datetime(2026, 12, 17, 6, 15)
        due = datetime.datetime(2026, 12, 17, 6, 35)
        with mock.patch("http_api.background.deepseek_client.api_key", return_value="k"):
            self.assertFalse(background.briefing_scheduler_tick(early))
            with mock.patch("http_api.background.threading.Thread") as th_cls:
                self.assertTrue(background.briefing_scheduler_tick(due))
                th_cls.return_value.start.assert_called_once()
                # Second call same day (even if running/failed) must not auto-retry
                self.assertFalse(background.briefing_scheduler_tick(due))

    def test_14_scheduler_skips_when_disabled(self) -> None:
        self.cfg_path.write_text(json.dumps({"briefing_schedule_enabled": False}), encoding="utf-8")
        due = datetime.datetime(2026, 12, 17, 7, 0)
        self.assertFalse(background.briefing_scheduler_tick(due))


class BriefingSecurityRegressionTests(_BriefingApiCase):
    def test_15_feed_validation_redaction_and_scope_errors(self) -> None:
        with mock.patch("briefing.feeds.socket.getaddrinfo", side_effect=socket.gaierror("fail")):
            r_dns = self._call("POST", "/api/briefing/feeds", body={"action": "add", "name": "BadDNS", "url": "https://nope.invalid/rss", "pool": "public"})
        self.assertEqual(r_dns.status, 400)
        self.assertEqual(r_dns.json_body()["code"], "briefing_invalid_feed")

        with mock.patch("briefing.feeds.socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]):
            r_add = self._call("POST", "/api/briefing/feeds", body={"action": "add", "name": "CredFeed", "url": "https://user:secret@example.com/rss", "pool": "public"})
        self.assertEqual(r_add.status, 200)
        self.assertNotIn("secret", r_add.json_body()["feed"]["url"])
        fid = r_add.json_body()["feed"]["id"]
        with write_tx(self.db_path) as conn:
            conn.execute("UPDATE briefing_feeds SET last_error = 'fetch https://u:pw@example.com/rss failed' WHERE id = ?", (fid,))
        r_list = self._call("GET", "/api/briefing/feeds")
        created = [f for f in r_list.json_body()["feeds"] if f["id"] == fid][0]
        self.assertNotIn("secret", created["url"])
        self.assertNotIn("pw", created["last_error"])

        r_bad_act = self._call("POST", "/api/briefing/feeds", body={"action": "bogus", "id": True})
        self.assertEqual((r_bad_act.status, r_bad_act.json_body()["code"]), (400, "briefing_invalid_feed_action"))
        r_bool_id = self._call("POST", "/api/briefing/feeds", body={"action": "toggle", "id": True, "is_enabled": False})
        self.assertEqual((r_bool_id.status, r_bool_id.json_body()["code"]), (400, "briefing_invalid_feed"))
        r_float_id = self._call("POST", "/api/briefing/feeds", body={"action": "toggle", "id": 1.5, "is_enabled": False})
        self.assertEqual((r_float_id.status, r_float_id.json_body()["code"]), (400, "briefing_invalid_feed"))
        r_scope = self._call("POST", "/api/briefing/memory", body={"action": "reset", "scope": "bogus"})
        self.assertEqual((r_scope.status, r_scope.json_body()["code"]), (400, "briefing_invalid_memory_scope"))

    def test_16_cross_midnight_running_lease_and_invalid_cap_400(self) -> None:
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        with write_tx(self.db_path) as conn:
            conn.execute(
                "INSERT INTO briefing_runs (brief_date, trigger_source, status, lease_expires_at, started_at) "
                "VALUES (?, 'manual', 'running', '2099-01-01T00:00:00Z', '2026-12-16T23:59:50Z')",
                (yesterday,),
            )
        r_today = self._call("GET", "/api/briefing/today")
        self.assertEqual(r_today.status, 200)
        self.assertEqual(r_today.json_body()["latest_run"]["status"], "running")

        self.cfg_path.write_text(json.dumps({"ai_briefing_cap_cny": None}), encoding="utf-8")
        r_bad_cap = self._call("GET", "/api/briefing/today")
        self.assertEqual(r_bad_cap.status, 400)
        self.assertEqual(r_bad_cap.json_body()["code"], "briefing_invalid_config")

    def test_17_wishlist_unicode_sanitize_fts_punctuation_and_thread_start_failure(self) -> None:
        cleaned = wishlist.sanitize_md_cell("Title\u2028# evil\u2029|cell")
        self.assertNotIn("\u2028", cleaned)
        self.assertNotIn("\u2029", cleaned)
        self.assertNotIn("|", cleaned)

        with write_tx(self.db_path) as conn:
            conn.execute(
                "INSERT INTO books (id, dedup_key, title, norm_title, author, norm_author, category, reading_status, is_deleted) "
                "VALUES (77, 'dk-77', '金融周期 (Semi-Conductor)', '金融周期 semi conductor', 'Author X', 'author x', '财经', 'unread', 0)"
            )
        out = wishlist.hydrate_missing_books(
            self.db_path,
            [{"title_zh": "金融周期", "title_en": "Semi-Conductor", "author": "Author X"}],
        )
        self.assertEqual(out[0]["wishlist_status"], "acquired")
        self.assertEqual(out[0]["matched_book_id"], 77)

        dl_dir = self.root / "inbox"
        dl_dir.mkdir()
        self.cfg_path.write_text(json.dumps({"zlib_download_dir": str(dl_dir)}), encoding="utf-8")
        self.wl_path.write_text("| 英文名 | 中文名 | 作者 |\n| --- | --- | --- |\n\n## 待确认\n", encoding="utf-8")
        with mock.patch("briefing.wishlist.threading.Thread", side_effect=RuntimeError("no thread")):
            with self.assertRaises(RuntimeError):
                wishlist.start_wishlist_sync(self.db_path)
        self.assertFalse(wishlist.get_sync_status()["running"])

    @unittest.skipUnless(sys.platform == "darwin", "launchd plist validation requires macOS")
    def test_18_install_briefing_schedule_script_quotes_paths_and_uninstalls(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        script = repo_root / "scripts" / "install_briefing_schedule.sh"
        fake_home = self.root / "home with spaces"
        fake_bin = self.root / "bin"
        fake_home.mkdir()
        fake_bin.mkdir()
        stub = fake_bin / "launchctl"
        stub.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        stub.chmod(0o755)
        env = dict(os.environ, HOME=str(fake_home), PATH=f"{fake_bin}:{os.environ.get('PATH', '')}")
        r_inst = subprocess.run(["bash", str(script)], cwd=str(repo_root), env=env, capture_output=True, text=True, check=False)
        self.assertEqual(r_inst.returncode, 0, r_inst.stderr or r_inst.stdout)
        plist = fake_home / "Library" / "LaunchAgents" / "com.smartlibrary.dailybriefing.plist"
        self.assertTrue(plist.is_file())
        r_lint = subprocess.run(["plutil", "-lint", str(plist)], capture_output=True, text=True, check=False)
        self.assertEqual(r_lint.returncode, 0, r_lint.stderr or r_lint.stdout)
        r_un = subprocess.run(["bash", str(script), "--uninstall"], cwd=str(repo_root), env=env, capture_output=True, text=True, check=False)
        self.assertEqual(r_un.returncode, 0, r_un.stderr or r_un.stdout)
        self.assertFalse(plist.exists())

    def test_19_live_summary_hydration_and_single_slot_reground_in_place(self) -> None:
        today = datetime.date.today().isoformat()
        run_id = self._seed_issue(today, book_id=10)
        with write_tx(self.db_path) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO books (id, dedup_key, title, norm_title, author, norm_author, category, summary, reading_status, is_deleted, updated_at) "
                "VALUES (11, 'dk-11', 'New Updated Book', 'new updated book', 'Author Y', 'author y', '计算机与AI', 'Updated deep mechanism summary', 'unread', 0, '2026-06-01 00:00:00')"
            )
            conn.execute(
                "UPDATE books SET summary = 'Live updated summary on 10', updated_at = '2026-06-01 00:00:00' WHERE id = 10"
            )
            conn.execute(
                "UPDATE daily_briefings SET created_at = '2026-01-01T00:00:00Z' WHERE run_id = ? AND slot_index = 0",
                (run_id,),
            )

        r_today = self._call("GET", "/api/briefing/today")
        self.assertEqual(r_today.status, 200)
        b10 = r_today.json_body()["slots"][0]["payload"]["books"][0]
        self.assertTrue(b10["summary_updated"])
        self.assertEqual(b10["live_summary"], "Live updated summary on 10")

        r_bad = self._call("POST", "/api/briefing/reground", body={"slot_index": -1, "no_llm": True})
        self.assertEqual((r_bad.status, r_bad.json_body()["code"]), (400, "briefing_invalid_slot"))
        r_missing = self._call("POST", "/api/briefing/reground", body={"run_id": run_id, "slot_index": 9, "no_llm": True})
        self.assertEqual((r_missing.status, r_missing.json_body()["code"]), (404, "briefing_slot_not_found"))

        with mock.patch("briefing.ground._execute_unified_hybrid_retrieval", return_value={"items": [
            {"id": 11, "title": "New Updated Book", "reading_status": "unread", "summary": "Updated deep mechanism summary", "toc_text": "Ch 3 Mechanism", "core_points": [], "raw_rank_score": 2.0},
            {"id": 10, "title": "Systems Book", "reading_status": "unread", "summary": "Live updated summary on 10", "toc_text": "Ch 1", "core_points": [], "raw_rank_score": 1.0},
        ]}) as mocked_ret, mock.patch("briefing.ground.get_bge_engine", return_value=mock.MagicMock()):
            r_reg = self._call("POST", "/api/briefing/reground", body={"run_id": run_id, "slot_index": 0, "no_llm": True})
        self.assertEqual(r_reg.status, 200, r_reg.json_body())
        body = r_reg.json_body()
        self.assertTrue(body["ok"])
        used_filters = mocked_ret.call_args.kwargs.get("filters") or mocked_ret.call_args.args[1]
        self.assertNotIn(10, used_filters.exclude_book_ids)  # exempted from self-cooldown
        self.assertEqual([b["book_id"] for b in body["slot"]["payload"]["books"]], [11])
        self.assertEqual(body["slot"]["payload"]["books"][0]["summary_updated"], False)

    def test_update_feed_min_body_chars_validation_and_persistence(self) -> None:
        with write_tx(self.db_path) as conn:
            conn.execute(
                "UPDATE briefing_feeds SET last_error = 'err https://alice:pw@host.test/feed' WHERE id = 1"
            )
        for valid in (50, 125, 2000):
            res = self._call(
                "POST",
                "/api/briefing/feeds",
                body={"action": "update_min_chars", "id": 1, "min_body_chars": valid},
            )
            self.assertEqual(res.status, 200, res.json_body())
            self.assertTrue(res.json_body()["ok"])
            self.assertEqual(res.json_body()["feed"]["min_body_chars"], valid)
            self.assertNotIn("alice:pw", res.json_body()["feed"]["last_error"])

        listed = self._call("GET", "/api/briefing/feeds").json_body()["feeds"]
        feed_one = next(item for item in listed if item["id"] == 1)
        self.assertEqual(feed_one["min_body_chars"], 2000)

        for bad_val in (True, False, None, "150", 150.5, 49, 2001):
            r_bad = self._call(
                "POST",
                "/api/briefing/feeds",
                body={"action": "update_min_chars", "id": 1, "min_body_chars": bad_val},
            )
            self.assertEqual(r_bad.status, 400, f"Expected 400 for min_body_chars={bad_val!r}")
            self.assertEqual(r_bad.json_body()["code"], "briefing_invalid_feed")

        for bad_id in (None, 0, -5, True, False, "abc", 1.5):
            r_bad_id = self._call(
                "POST",
                "/api/briefing/feeds",
                body={"action": "update_min_chars", "id": bad_id, "min_body_chars": 150},
            )
            self.assertEqual(r_bad_id.status, 400, f"Expected 400 for id={bad_id!r}")
            self.assertEqual(r_bad_id.json_body()["code"], "briefing_invalid_feed")

        r_missing = self._call(
            "POST",
            "/api/briefing/feeds",
            body={"action": "update_min_chars", "id": 99999, "min_body_chars": 200},
        )
        self.assertEqual(r_missing.status, 404)
        self.assertEqual(r_missing.json_body()["code"], "briefing_feed_not_found")

        with write_tx(self.db_path) as conn:
            self.assertIsNone(feed_mod.update_feed_min_chars(conn, 99999, 180))
            updated = feed_mod.update_feed_min_chars(conn, 1, 250)
            self.assertIsNotNone(updated)
            self.assertEqual(updated["min_body_chars"], 250)
            self.assertIn("domain", updated)
            for bad_val in (True, False, None, "180", 180.5, 49, 2001):
                with self.assertRaises(ValueError):
                    feed_mod.update_feed_min_chars(conn, 1, bad_val)

    def test_opml_export_and_import_safety_and_dedup(self) -> None:
        with write_tx(self.db_path) as conn:
            conn.execute(
                "INSERT INTO briefing_feeds (name, url, pool, category, min_body_chars, is_builtin) "
                "VALUES ('Secret', 'https://u:pw@secret.example/rss', 'public', '时政宏观', 150, 0)"
            )
            conn.execute(
                "INSERT INTO briefing_feeds (name, url, pool, category, min_body_chars, is_builtin) "
                "VALUES ('Mail', 'gmail://label/Newsletter', 'interest', 'AI工程科技', 120, 0)"
            )
        exp = self._call("GET", "/api/briefing/feeds/opml")
        self.assertEqual(exp.status, 200)
        xml_text = exp.wfile.getvalue().decode("utf-8")
        self.assertIn("opml version=\"2.0\"", xml_text)
        self.assertNotIn("u:pw", xml_text)
        self.assertNotIn("gmail://", xml_text)

        bad_xxe = '<?xml version="1.0"?><!DOCTYPE opml [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><opml><body></body></opml>'
        r_xxe = self._call("POST", "/api/briefing/feeds", body={"action": "import_opml", "opml": bad_xxe})
        self.assertEqual((r_xxe.status, r_xxe.json_body()["code"]), (400, "briefing_invalid_opml"))

        opml_in = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<opml version="2.0"><body>'
            '<outline text="public">'
            '<outline type="rss" text="New Public" xmlUrl="https://pub.example.com/rss.xml" category="时政宏观"/>'
            '<outline type="rss" text="Dup Public" xmlUrl="https://pub.example.com/rss.xml" category="时政宏观"/>'
            '</outline>'
            '<outline text="interest">'
            '<outline type="rss" text="Bad Local" xmlUrl="http://127.0.0.1/private.xml"/>'
            '</outline>'
            '</body></opml>'
        )

        def resolve_without_write_lock(*_args, **_kwargs):
            other = sqlite3.connect(str(self.db_path), timeout=0)
            try:
                other.execute("BEGIN IMMEDIATE")
                other.rollback()
            finally:
                other.close()
            return [(2, 1, 6, "", ("93.184.216.34", 443))]

        with mock.patch("briefing.feeds.socket.getaddrinfo", side_effect=resolve_without_write_lock):
            r_imp = self._call("POST", "/api/briefing/feeds", body={"action": "import_opml", "opml": opml_in})
        self.assertEqual(r_imp.status, 200, r_imp.json_body())
        body = r_imp.json_body()
        self.assertEqual((body["total_parsed"], body["imported"], body["skipped"]), (2, 1, 0))
        self.assertEqual(len(body["failed"]), 1)

        with mock.patch("briefing.feeds.socket.getaddrinfo", side_effect=resolve_without_write_lock):
            r_dup = self._call("POST", "/api/briefing/feeds", body={"action": "import_opml", "opml": opml_in})
        self.assertEqual((r_dup.json_body()["imported"], r_dup.json_body()["skipped"]), (0, 1))

    def test_get_briefing_threads_groups_by_key_and_topic_and_validates_days(self) -> None:
        today = datetime.date.today()
        d1 = (today - datetime.timedelta(days=2)).isoformat()
        d2 = (today - datetime.timedelta(days=1)).isoformat()
        with write_tx(self.db_path) as conn:
            conn.execute(
                "INSERT INTO briefing_runs (brief_date, trigger_source, status, started_at, lease_expires_at) VALUES (?, 'manual', 'ready', ?, ?)",
                (d1, f"{d1}T01:00:00Z", f"{d1}T01:05:00Z"),
            )
            r1 = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO briefing_runs (brief_date, trigger_source, status, started_at, lease_expires_at) VALUES (?, 'manual', 'ready', ?, ?)",
                (d2, f"{d2}T01:00:00Z", f"{d2}T01:05:00Z"),
            )
            r2 = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO daily_briefings (run_id, brief_date, slot_index, slot_type, topic, thread_key, payload_json, created_at) "
                "VALUES (?, ?, 0, 'public', 'AI Regulation Wave 1', 'ai-reg', ?, ?)",
                (r1, d1, json.dumps({"domain": "时政宏观", "phenomenon": "EU draft", "sources": [{}], "books": [{"title": "Book A"}]}), f"{d1}T01:00:00Z"),
            )
            conn.execute(
                "INSERT INTO daily_briefings (run_id, brief_date, slot_index, slot_type, topic, thread_key, payload_json, created_at) "
                "VALUES (?, ?, 0, 'interest', 'AI Regulation Wave 2', 'ai-reg', ?, ?)",
                (r2, d2, json.dumps({"domain": "AI工程科技", "phenomenon": "US EO", "sources": [{}, {}], "books": [{"title": "Book B"}]}), f"{d2}T01:00:00Z"),
            )
            conn.execute(
                "INSERT INTO daily_briefings (run_id, brief_date, slot_index, slot_type, topic, thread_key, payload_json, created_at) "
                "VALUES (?, ?, 1, 'interest', 'Solo Topic', '', ?, ?)",
                (r2, d2, json.dumps({"domain": "科学心理", "phenomenon": "Single", "sources": [], "books": []}), f"{d2}T01:00:00Z"),
            )

        bad = self._call("GET", "/api/briefing/threads", qs={"days": ["0"]})
        self.assertEqual((bad.status, bad.json_body()["code"]), (400, "briefing_invalid_days"))

        ok = self._call("GET", "/api/briefing/threads", qs={"days": ["7"]})
        self.assertEqual(ok.status, 200)
        data = ok.json_body()
        self.assertEqual(data["thread_count"], 2)
        top = data["threads"][0]
        self.assertEqual((top["thread_key"], top["count"], top["book_count"]), ("ai-reg", 2, 2))
        self.assertEqual(top["domains"], ["AI工程科技", "时政宏观"])
        self.assertIn("跨越", top["diff_summary"])


if __name__ == "__main__":
    unittest.main()
