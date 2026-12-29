"""Unit and integration tests for Daily Briefing C1 pipeline."""

import argparse
import datetime
import io
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import config  # noqa: E402
from database import get_conn, init_db, write_tx  # noqa: E402
import deepseek_client as ds  # noqa: E402
from search.filters import build_book_facet_where  # noqa: E402
from search.types import ShelfFilters  # noqa: E402
from briefing import BriefingEmptyPoolError, BriefingLeaseConflict  # noqa: E402
from briefing import feeds, fetch, ground, run_daily, select, store  # noqa: E402


class _BriefingDBCase(unittest.TestCase):
    """Isolated temporary SQLite DB initialized to v14 for briefing tests."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp_root = Path(tmp.name)
        self.db_path = self.tmp_root / "library.db"
        init_db(self.db_path)

    def _insert_book(self, book_id: int, title: str, author: str = "Author A", **extra) -> None:
        defaults = {
            "category": "计算机与AI",
            "reading_status": "unread",
            "is_anthology": 0,
            "is_deleted": 0,
            "summary": "Systems hold slack buffers to survive unforeseen shocks and maintain equilibrium.",
            "toc_text": "封面\n版权\nChapter 4 Resilience vs Efficiency\nChapter 9 Leverage Points",
            "core_points": '["Buffer capacity protects stability."]',
            "norm_author": author.lower(),
            "is_favorite": 0,
            "user_rating": 0,
        }
        defaults.update(extra)
        with write_tx(self.db_path) as conn:
            conn.execute(
                "INSERT INTO books (id, dedup_key, title, norm_title, author, norm_author, category, "
                "reading_status, is_anthology, is_deleted, summary, toc_text, core_points, is_favorite, user_rating) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    book_id,
                    f"dk-{book_id}",
                    title,
                    title.lower(),
                    author,
                    defaults["norm_author"],
                    defaults["category"],
                    defaults["reading_status"],
                    defaults["is_anthology"],
                    defaults["is_deleted"],
                    defaults["summary"],
                    defaults["toc_text"],
                    defaults["core_points"],
                    defaults["is_favorite"],
                    defaults["user_rating"],
                ),
            )

    def _insert_feed_item(self, feed_id: int, guid: str, title: str, hours_ago: int = 2, body_len: int = 260) -> int:
        pub_dt = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours_ago)
        pub_iso = fetch._utc_iso(pub_dt)
        body = ("Resilience requires intentional buffer slack across complex institutions. " * 10)[:body_len]
        with write_tx(self.db_path) as conn:
            cur = conn.execute(
                "INSERT INTO feed_items (feed_id, guid, title, link, published_at, body_text, content_hash, fetched_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (feed_id, guid, title, f"https://example.com/{guid}", pub_iso, body, f"hash-{guid}", pub_iso),
            )
            return int(cur.lastrowid)


class BriefingUnitTests(_BriefingDBCase):
    def test_01_ssrf_blocks_loopback_private_and_local_hosts(self) -> None:
        for bad in ("http://localhost/feed.xml", "http://127.0.0.1:8000/rss", "http://169.254.169.254/latest", "http://nas.local/rss", "ftp://example.com/a", "http://198.18.0.130/feed.xml"):
            with self.assertRaises(ValueError):
                feeds.validate_public_http_url(bad)
        with mock.patch("briefing.feeds.socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]):
            self.assertEqual(feeds.validate_public_http_url("https://example.com/rss.xml"), "https://example.com/rss.xml")
        with mock.patch("briefing.feeds.socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.18.0.130", 443))]):
            self.assertEqual(feeds.validate_public_http_url("https://example.com/fakeip.xml"), "https://example.com/fakeip.xml")
        with mock.patch("briefing.feeds.socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.5", 443))]):
            with self.assertRaises(ValueError):
                feeds.validate_public_http_url("https://rebind.example/rss.xml")
        self.assertEqual(feeds.validate_public_http_url("https://proxy-target.example/rss", skip_dns=True), "https://proxy-target.example/rss")
        with self.assertRaises(ValueError):
            feeds.validate_public_http_url("http://127.0.0.1/rss", skip_dns=True)

    def test_02_redirect_to_loopback_is_blocked_by_fetch(self) -> None:
        responses = [
            httpx.Response(302, headers={"location": "http://127.0.0.1/internal"}),
        ]
        with mock.patch("briefing.feeds.socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]), \
             mock.patch("httpx.Client.stream", side_effect=lambda *_a, **_kw: mock.MagicMock(__enter__=lambda s: responses[0], __exit__=lambda *e: False)):
            res = fetch._fetch_one_feed({"id": 1, "name": "Pub", "url": "https://example.com/feed"}, "")
        self.assertFalse(res["ok"])
        self.assertIn("SSRF blocked", res["error"])

    def test_03_userinfo_redaction_and_lazy_proxy_validation(self) -> None:
        self.assertEqual(feeds.redact_url_userinfo("failed https://alice:secret@proxy.example/a"), "failed https://***@proxy.example/a")
        self.assertEqual(feeds.sanitize_http_url_display("javascript:alert(1)"), "")
        self.assertEqual(feeds.sanitize_http_url_display("https://user:pw@example.com/p?a=1"), "https://example.com/p?a=1")
        self.assertEqual(fetch.validate_proxy_url("http://127.0.0.1:7890"), "http://127.0.0.1:7890")
        with self.assertRaises(ValueError):
            fetch.validate_proxy_url("http://127.0.0.1:7890\r\nX-Inject: 1")
        with self.assertRaises(ValueError):
            fetch.validate_proxy_url("socks5://127.0.0.1:1080")

    def test_04_parse_atom_and_rss_handles_href_missing_dates_and_js_links(self) -> None:
        atom_xml = b"""<?xml version="1.0" encoding="utf-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <title><b>Atom Entry</b></title>
            <link rel="alternate" href="javascript:evil()" />
            <content type="html"><p>Long enough atom article body for parsing verification across multi sentences here.</p></content>
          </entry>
          <entry>
            <id>short-id</id><title>Tiny</title><content>Too short</content>
          </entry>
        </feed>"""
        fetched_iso = "2026-12-16T10:00:00Z"
        items = fetch.parse_feed_xml(atom_xml, fetched_iso)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "Atom Entry")
        self.assertEqual(items[0]["link"], "")
        self.assertEqual(items[0]["published_at"], fetched_iso)
        self.assertEqual(items[0]["guid"], items[0]["content_hash"])

    def test_05_fetch_persists_empty_200_reset_and_failure_redaction(self) -> None:
        with write_tx(self.db_path) as conn:
            conn.execute("UPDATE briefing_feeds SET is_enabled = CASE WHEN id <= 2 THEN 1 ELSE 0 END")
            conn.execute("UPDATE briefing_feeds SET consecutive_failures = 4, last_error = 'old' WHERE id = 1")
        fake_results = [
            {"feed_id": 1, "ok": True, "items": [], "error": "", "fetched_iso": "2026-12-16T10:00:00Z"},
            {"feed_id": 2, "ok": False, "items": [], "error": feeds.redact_url_userinfo("https://u:p@bad.test/x"), "fetched_iso": "2026-12-16T10:00:00Z"},
        ]
        with mock.patch("briefing.fetch._fetch_one_feed", side_effect=lambda f, p: next(r for r in fake_results if r["feed_id"] == f["id"])):
            stats = fetch.fetch_all_enabled_feeds(self.db_path)
        self.assertEqual((stats["feeds_ok"], stats["feeds_failed"]), (1, 1))
        conn = get_conn(self.db_path)
        try:
            r1 = conn.execute("SELECT consecutive_failures, last_error FROM briefing_feeds WHERE id = 1").fetchone()
            r2 = conn.execute("SELECT consecutive_failures, last_error FROM briefing_feeds WHERE id = 2").fetchone()
            self.assertEqual((r1["consecutive_failures"], r1["last_error"]), (0, ""))
            self.assertEqual(r2["consecutive_failures"], 1)
            self.assertNotIn("u:p@", r2["last_error"])
        finally:
            conn.close()

    def test_06_utc_iso_20c_and_lease_expiry_with_tz_offset(self) -> None:
        tz_plus8 = datetime.timezone(datetime.timedelta(hours=8))
        dt_local = datetime.datetime(2026, 12, 16, 18, 30, 5, tzinfo=tz_plus8)
        iso = fetch._utc_iso(dt_local)
        self.assertEqual(iso, "2026-12-16T10:30:05Z")
        self.assertEqual(len(iso), 20)
        now_utc = datetime.datetime(2026, 12, 16, 10, 40, 0, tzinfo=datetime.timezone.utc)
        self.assertTrue(store.is_lease_expired("2026-12-16T10:30:05Z", now_utc))
        self.assertFalse(store.is_lease_expired("2026-12-16T10:45:00Z", now_utc))

    def test_07_lease_expiry_reclaim_conflict_and_force_behavior(self) -> None:
        req = store.LeaseRequest(db_path=self.db_path, trigger_source="cli", force=False)
        with write_tx(self.db_path) as conn:
            conn.execute(
                "INSERT INTO briefing_runs (brief_date, trigger_source, status, lease_expires_at, started_at) "
                "VALUES ('2026-12-16', 'cli', 'running', '2020-01-01T00:00:00Z', '2020-01-01T00:00:00Z')"
            )
        run1, _, ready1 = store.acquire_briefing_lease(req)
        self.assertFalse(ready1)
        with self.assertRaises(BriefingLeaseConflict):
            store.acquire_briefing_lease(req)
        store.mark_run_failed(self.db_path, run1, "test_done")
        with write_tx(self.db_path) as conn:
            conn.execute("UPDATE briefing_runs SET status = 'ready' WHERE id = ?", (run1,))
        _, _, ready2 = store.acquire_briefing_lease(req)
        self.assertTrue(ready2)

    def test_08_assign_slot_indices_rejects_duplicate_source_feed(self) -> None:
        slots = [
            {"slot_type": "interest", "topic": "I1", "payload": {"sources": [{"feed_id": 7}]}},
            {"slot_type": "public", "topic": "P1", "payload": {"sources": [{"feed_id": 7}]}},
        ]
        with self.assertRaises(ValueError):
            store.assign_slot_indices(slots)

    def test_09_config_wishlist_path_and_model_validation(self) -> None:
        with mock.patch.dict("os.environ", {"LIBRARY_BRIEFING_WISHLIST_PATH": "/etc/passwd"}):
            with self.assertRaises(ValueError):
                config.get_briefing_wishlist_path()
        with mock.patch.dict("os.environ", {"LIBRARY_BRIEFING_WISHLIST_PATH": str(config.BASE_DIR / ".git" / "x.md")}):
            with self.assertRaises(ValueError):
                config.get_briefing_wishlist_path()
        with mock.patch.dict("os.environ", {"LIBRARY_BRIEFING_MODEL": "unknown-model"}):
            with self.assertRaises(ValueError):
                config.get_briefing_model()
        with mock.patch.dict("os.environ", {"LIBRARY_BRIEFING_SCHEDULE_TIME": "25:99"}):
            with self.assertRaises(ValueError):
                config.get_briefing_schedule_config()

    def test_10_deepseek_briefing_spend_cap_isolated_from_search_cap(self) -> None:
        reply = {"choices": [{"message": {"content": "ok"}}], "usage": {}}
        with mock.patch.object(ds, "DAILY_CAP_CNY", 0.0), \
             mock.patch.object(ds.config, "get_briefing_cap_cny", return_value=1.0), \
             mock.patch.object(ds, "api_key", return_value="k"), \
             mock.patch.object(ds, "today_cost", return_value=0.05), \
             mock.patch.object(ds, "record_usage"), \
             mock.patch.object(ds, "_send_deepseek_request", return_value=reply):
            self.assertEqual(ds.chat([{"role": "user", "content": "hi"}], feature="briefing")[0], "ok")
        with mock.patch.object(ds.config, "get_briefing_cap_cny", return_value=0.01), \
             mock.patch.object(ds, "api_key", return_value="k"), \
             mock.patch.object(ds, "today_cost", return_value=0.02):
            with self.assertRaises(ds.DailyCapReached):
                ds.chat([{"role": "user", "content": "hi"}], feature="briefing")

    def test_11_memory_distillation_zero_llm_and_override_precedence(self) -> None:
        self._insert_book(101, "Thinking in Systems", is_favorite=1, category="计算机与AI")
        with write_tx(self.db_path) as conn:
            conn.execute(
                "INSERT INTO briefing_feedback (brief_date, slot_index, topic, signal, note, updated_at) "
                "VALUES ('2026-12-15', 1, '系统缓冲', 'useful', '深刻', '2026-12-16T01:00:00Z')"
            )
        ctx1 = select.build_user_profile_context(self.db_path, persist_memory=True)
        self.assertIn("系统缓冲", ctx1["memory_overlay"])
        self.assertIn("Thinking in Systems", ctx1["memory_overlay"])
        with write_tx(self.db_path) as conn:
            conn.execute("UPDATE briefing_memory SET manual_override = '仅关注宏观与历史' WHERE id = 1")
        ctx2 = select.build_user_profile_context(self.db_path, persist_memory=True)
        self.assertIn("仅关注宏观与历史", ctx2["memory_overlay"])
        self.assertIn("系统缓冲", ctx2["memory_overlay"])

        import datetime as _dt
        today_str = _dt.date.today().isoformat()
        with write_tx(self.db_path) as conn:
            conn.execute(
                "INSERT INTO briefing_runs (brief_date, trigger_source, status, lease_expires_at, started_at) VALUES (?, 'cli', 'ready', '2026-12-17T01:00:00Z', '2026-12-17T00:00:00Z')",
                (today_str,),
            )
            rid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO daily_briefings (run_id, brief_date, slot_index, slot_type, topic, payload_json, created_at) VALUES (?, ?, 0, 'public', '旧版重复议题', ?, '2026-12-17T00:01:00Z')",
                (rid, today_str, json.dumps({"sources": [{"feed_item_id": 10}]}),),
            )
            used_ids, prior_topics = select._collect_today_prior_context(conn, today_str)
        self.assertIn(10, used_ids)
        self.assertIn("旧版重复议题", prior_topics)
        ordered = select._prefer_fresh_items([{"feed_item_id": 10, "feed_id": 1}, {"feed_item_id": 20, "feed_id": 2}], used_ids)
        self.assertEqual([x["feed_item_id"] for x in ordered], [20, 10])
        flood = [{"feed_item_id": i, "feed_id": 1} for i in range(1, 7)] + [{"feed_item_id": 99, "feed_id": 2}]
        rr = select._prefer_fresh_items(flood, set(), max_per_feed=3)
        self.assertEqual([x["feed_item_id"] for x in rr], [1, 99, 2, 3])

    def test_12_pool_degradation_and_all_empty_failure(self) -> None:
        conn = get_conn(self.db_path)
        try:
            with self.assertRaises(BriefingEmptyPoolError):
                select.load_pool_candidates(conn, window_hours=36)
        finally:
            conn.close()
        self._insert_feed_item(1, "pub-old", "Public Essay Older", hours_ago=50, body_len=240)
        self._insert_feed_item(7, "int-1", "Interest Essay Fresh", hours_ago=3, body_len=240)
        conn = get_conn(self.db_path)
        try:
            pub, intr, degraded = select.load_pool_candidates(conn, window_hours=36)
            self.assertEqual(len(pub), 1)
            self.assertEqual(len(intr), 1)
            self.assertIn("public_window_72h", degraded)
        finally:
            conn.close()

    def test_13_shelf_filters_and_fault_tolerant_edition_cooldown(self) -> None:
        self._insert_book(1, "Thinking in Systems", author="Donella Meadows")
        self._insert_book(2, "系统之美 (Thinking in Systems)", author="Donella Meadows")
        clauses, params = build_book_facet_where(
            ShelfFilters(reading_status="unread,want", exclude_anthology=True, excluded_categories=("言情",), exclude_book_ids=(99,))
        )
        sql_where = " AND ".join(clauses)
        self.assertIn("is_anthology = 0", sql_where)
        self.assertIn("NOT IN", sql_where)
        self.assertIn("99", str(params))
        issue_date = (datetime.date.today() - datetime.timedelta(days=7)).isoformat()  # inside the 14-day cooldown
        with write_tx(self.db_path) as conn:
            conn.execute("INSERT INTO briefing_runs (brief_date, trigger_source, status, lease_expires_at, started_at) VALUES (?, 'cli', 'ready', '2026-12-15T01:00:00Z', '2026-12-15T00:00:00Z')", (issue_date,))
            conn.execute("INSERT INTO daily_briefings (run_id, brief_date, slot_index, slot_type, topic, payload_json, created_at) VALUES (1, ?, 0, 'public', 'bad', '{corrupt', '2026-12-15T00:00:00Z')", (issue_date,))
            conn.execute("INSERT INTO daily_briefings (run_id, brief_date, slot_index, slot_type, topic, payload_json, created_at) VALUES (1, ?, 1, 'interest', 'ok', '{\"books\":[{\"book_id\":1}]}', '2026-12-15T00:00:00Z')", (issue_date,))
        conn = get_conn(self.db_path)
        try:
            excluded = ground.collect_cooldown_book_ids(conn, cooldown_days=14)
        finally:
            conn.close()
        self.assertTrue({1, 2}.issubset(excluded))

    def test_14_extract_toc_excerpts_skips_noise_and_caps_matches(self) -> None:
        toc = "封面\n版权信息\n目录\nChapter 1 Basics\nChapter 4 Buffer Slack\nChapter 5 Feedback Delays\nChapter 6 System Slack\nChapter 7 Limits"
        matched = ground.extract_toc_excerpts(toc, ["system slack buffer"])
        self.assertEqual(matched, ["Chapter 4 Buffer Slack", "Chapter 6 System Slack"])
        fallback = ground.extract_toc_excerpts(toc, ["unrelated topic"])
        self.assertEqual(len(fallback), 5)
        self.assertNotIn("封面", fallback)

    def test_15_ground_slot_validates_id_anchors_want_and_missing_vectors(self) -> None:
        fid = self._insert_feed_item(1, "pub-1", "Systems Break at Margin", hours_ago=2)
        self._insert_book(55, "Thinking in Systems", reading_status="want")
        slot = {
            "slot_type": "public",
            "topic": "系统弹性边界",
            "search_lines": ["Resilience buffer"],
            "payload": {"slot_status": "ready", "phenomenon": "Buffers vanish.", "mechanism": "Over-optimization.", "perspectives": [], "open_question": "Why?", "sources": [{"feed_id": 1, "feed_item_id": fid, "title": "Systems Break at Margin", "url": "https://example.com/1", "feed_name": "Pub"}], "books": [], "missing_books": []},
        }
        cand = {
            "id": 55,
            "title": "Thinking in Systems",
            "reading_status": "want",
            "summary": "Feedback loops preserve resilience.",
            "toc_text": "Chapter 4 Resilience Buffer",
            "core_points": ["Slack absorbs shocks."],
            "raw_rank_score": 0.9,
        }
        llm_reply = {
            "books": [
                {"book_id": 55, "role": "核心理论", "why": "直接论证缓冲恢复力", "book_anchor_id": "B1.1", "source_anchor_id": "S1"},
                {"book_id": 99999, "role": "幻觉书", "why": "not in top15", "book_anchor_id": "B9.1", "source_anchor_id": "S1"},
            ],
            "missing_books": [{"title_en": "Drift into Failure", "title_zh": "漂向失败", "author": "Sidney Dekker", "why": "补充安全工程视角"}],
        }
        with mock.patch("briefing.ground.get_bge_engine", side_effect=OSError("missing vectors")), \
             mock.patch("briefing.ground._execute_unified_hybrid_retrieval", return_value={"items": [cand]}), \
             mock.patch("briefing.ground.deepseek_client.chat_json", return_value=(llm_reply, {"prompt_tokens": 100, "completion_tokens": 50})):
            grounded, _ = ground.ground_slot(slot, ground.GroundContext(db_path=self.db_path, model="deepseek-flash"), [])
        books = grounded["payload"]["books"]
        self.assertEqual(len(books), 1)
        self.assertEqual(books[0]["book_id"], 55)
        self.assertTrue(books[0]["is_want"])
        self.assertEqual(books[0]["book_anchor"], "Feedback loops preserve resilience.")
        self.assertEqual(books[0]["chapter_hint"], "Chapter 4 Resilience Buffer")
        self.assertEqual(len(grounded["payload"]["missing_books"]), 1)

    def test_16_finalize_prunes_old_feed_items_and_failure_keeps_prior_ready(self) -> None:
        old_iso = "2020-01-01T00:00:00Z"
        with write_tx(self.db_path) as conn:
            conn.execute(
                "INSERT INTO feed_items (feed_id, guid, title, link, published_at, body_text, content_hash, fetched_at) "
                "VALUES (1, 'old-g', 'Old', '', ?, ?, 'h1', ?)",
                (old_iso, "x" * 100, old_iso),
            )
            conn.execute("INSERT INTO briefing_runs (brief_date, trigger_source, status, lease_expires_at, started_at) VALUES ('2026-12-16', 'cli', 'ready', '2026-12-16T01:00:00Z', '2026-12-16T00:00:00Z')")
            conn.execute("INSERT INTO briefing_runs (brief_date, trigger_source, status, lease_expires_at, started_at) VALUES ('2026-12-16', 'cli', 'running', '2026-12-16T02:00:00Z', '2026-12-16T01:30:00Z')")
        store.mark_run_cap_reached(self.db_path, 2, "cap hit")
        conn = get_conn(self.db_path)
        try:
            self.assertEqual(conn.execute("SELECT status FROM briefing_runs WHERE id = 1").fetchone()[0], "ready")
            self.assertEqual(conn.execute("SELECT status FROM briefing_runs WHERE id = 2").fetchone()[0], "cap_reached")
        finally:
            conn.close()
        slots = [
            {"slot_type": "public", "topic": "P", "payload": {"sources": [{"feed_id": 1}], "books": []}},
            {"slot_type": "interest", "topic": "I", "payload": {"sources": [{"feed_id": 7}], "books": []}},
        ]
        with write_tx(self.db_path) as conn:
            conn.execute("INSERT INTO briefing_runs (brief_date, trigger_source, status, lease_expires_at, started_at) VALUES ('2026-12-17', 'cli', 'running', '2026-12-17T01:00:00Z', '2026-12-17T00:00:00Z')")
        store.finalize_briefing_run(self.db_path, store.BriefingOutcome(run_id=3, brief_date="2026-12-17", slots=slots))
        conn = get_conn(self.db_path)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM feed_items WHERE guid = 'old-g'").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM daily_briefings WHERE run_id = 3").fetchone()[0], 2)
        finally:
            conn.close()


class BriefingIntegrationTests(_BriefingDBCase):
    def test_17_integration_dry_run_no_llm_skips_db_writes(self) -> None:
        self._insert_feed_item(1, "pub-dry", "Global Macro Shift", hours_ago=1)
        self._insert_feed_item(7, "int-dry", "AI System Slack", hours_ago=1)
        self._insert_book(88, "Systems Thinking", summary="System slack balances efficiency.")
        with mock.patch("briefing.ground._execute_unified_hybrid_retrieval", return_value={"items": [{"id": 88, "title": "Systems Thinking", "reading_status": "unread", "summary": "System slack balances efficiency.", "toc_text": "Chapter 2 Slack", "core_points": [], "raw_rank_score": 1.0}]}), \
             mock.patch("briefing.ground.get_bge_engine", return_value=mock.MagicMock()):
            res = run_daily.run_daily_pipeline(run_daily.DailyRunOptions(dry_run=True, no_llm=True, skip_fetch=True, db_path=self.db_path))
        self.assertTrue(res["dry_run"])
        self.assertEqual(len(res["slots"]), 2)
        self.assertEqual(res["slots"][0]["payload"]["books"][0]["book_id"], 88)
        conn = get_conn(self.db_path)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM briefing_runs").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM daily_briefings").fetchone()[0], 0)
        finally:
            conn.close()

    def test_18_integration_full_run_persists_and_cli_exit_codes(self) -> None:
        self._insert_feed_item(1, "pub-int", "Public Institutions", hours_ago=2)
        self._insert_feed_item(8, "int-int", "Deep Work Flow", hours_ago=2)
        self._insert_book(12, "Seeing Like a State", summary="State legibility simplifies complexity.")
        with mock.patch("briefing.ground._execute_unified_hybrid_retrieval", return_value={"items": [{"id": 12, "title": "Seeing Like a State", "reading_status": "unread", "summary": "State legibility simplifies complexity.", "toc_text": "Chapter 9 Metis", "core_points": [], "raw_rank_score": 1.0}]}), \
             mock.patch("briefing.ground.get_bge_engine", return_value=mock.MagicMock()):
            res = run_daily.run_daily_pipeline(run_daily.DailyRunOptions(no_llm=True, skip_fetch=True, db_path=self.db_path))
        self.assertFalse(res["already_ready"])
        conn = get_conn(self.db_path)
        try:
            self.assertEqual(conn.execute("SELECT status FROM briefing_runs WHERE id = ?", (res["run_id"],)).fetchone()[0], "ready")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM daily_briefings WHERE run_id = ?", (res["run_id"],)).fetchone()[0], 2)
        finally:
            conn.close()

        # Verify Agent-Ready CLI exit codes (2=bad config, 4=missing API key without --no-llm, 5=empty pool)
        bad_args = argparse.Namespace(force=False, dry_run=True, no_llm=True, skip_fetch=True, window_hours=0, cooldown_days=14, json_output=True)
        stderr_buf = io.StringIO()
        with mock.patch("sys.stderr", stderr_buf):
            code2 = run_daily.run_cli_args(bad_args)
        self.assertEqual(code2, run_daily.EXIT_CONFIG)
        err_json = json.loads(stderr_buf.getvalue().strip())
        self.assertEqual(err_json["code"], "briefing_invalid_window")

        no_key_args = argparse.Namespace(force=False, dry_run=True, no_llm=False, skip_fetch=True, window_hours=36, cooldown_days=14, json_output=False)
        with mock.patch("briefing.run_daily.deepseek_client.api_key", return_value=None), mock.patch("sys.stderr", io.StringIO()):
            code4 = run_daily.run_cli_args(no_key_args)
        self.assertEqual(code4, run_daily.EXIT_BUDGET_OR_KEY)


class BriefingRegressionTests(_BriefingDBCase):
    def test_19_ssrf_blocks_cgnat_mapped_ipv6_and_uppercase_userinfo(self) -> None:
        with mock.patch("briefing.feeds.socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("100.64.0.1", 0))]):
            with self.assertRaises(ValueError):
                feeds.validate_public_http_url("https://cgnat.example/rss")
        with mock.patch("briefing.feeds.socket.getaddrinfo", return_value=[(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::ffff:127.0.0.1", 0, 0, 0))]):
            with self.assertRaises(ValueError):
                feeds.validate_public_http_url("https://mapped.example/rss")
        self.assertEqual(feeds.redact_url_userinfo("HTTPS://alice:secret@example.com/feed"), "HTTPS://***@example.com/feed")

    def test_20_fetch_rejects_xml_dtd_clamps_future_dates_and_stream_deadline(self) -> None:
        xxe_xml = b'<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY xxe "boom">]><rss version="2.0"><channel><item><title>&xxe;</title></item></channel></rss>'
        with self.assertRaises(ValueError):
            fetch.parse_feed_xml(xxe_xml, "2026-12-17T00:00:00Z")

        body_long = " ".join(["mechanism"] * 40)
        rss_future = (
            b'<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
            b'<channel><item><title>Future Item</title><link>https://example.com/1</link>'
            b'<dc:date>2099-05-01T00:00:00Z</dc:date>'
            b'<content:encoded><p>Rich mechanism body ' + body_long.encode("ascii") + b'</p></content:encoded></item></channel></rss>'
        )
        entries = fetch.parse_feed_xml(rss_future, "2026-12-17T02:00:00Z")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["published_at"], "2026-12-17T02:00:00Z")
        self.assertIn("Rich mechanism body", entries[0]["body_text"])

        self.assertEqual(fetch.parse_published_at("Fri, 31 Dec 9999 23:59:59 GMT", "2026-12-17T02:00:00Z"), "2026-12-17T02:00:00Z")

        fake_resp = mock.MagicMock()
        fake_resp.status_code = 200
        fake_resp.headers = {}
        fake_resp.iter_bytes.return_value = [b"<rss>", b"<item/>"]
        with mock.patch("briefing.fetch.time.monotonic", side_effect=[0.0, 1.0]):
            with self.assertRaises(TimeoutError):
                fetch._read_stream_bytes(fake_resp, deadline=0.5)

    def test_21_finalize_briefing_run_fences_expired_lease(self) -> None:
        run_id, brief_date, _ = store.acquire_briefing_lease(store.LeaseRequest(db_path=self.db_path, trigger_source="manual"))
        with write_tx(self.db_path) as conn:
            conn.execute("UPDATE briefing_runs SET status = 'failed', degraded_reason = 'lease_expired' WHERE id = ?", (run_id,))
        slots = [
            {"slot_index": 0, "slot_type": "public", "topic": "P", "payload": {"sources": [{"feed_id": 1}]}},
            {"slot_index": 1, "slot_type": "interest", "topic": "I", "payload": {"sources": [{"feed_id": 7}]}},
        ]
        with self.assertRaises(BriefingLeaseConflict):
            store.finalize_briefing_run(self.db_path, store.BriefingOutcome(run_id=run_id, brief_date=brief_date, slots=slots))
        conn = get_conn(self.db_path)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM daily_briefings WHERE run_id = ?", (run_id,)).fetchone()[0], 0)
        finally:
            conn.close()

    def test_22_pool_isolation_and_graceful_empty_interest_pool(self) -> None:
        pub_by_id = {11: {"feed_item_id": 11, "feed_id": 1, "feed_name": "Pub", "title": "Pub T", "link": "https://a.com", "body_text": "x" * 200}}
        intr_by_id = {22: {"feed_item_id": 22, "feed_id": 7, "feed_name": "Int", "title": "Int T", "link": "https://b.com", "body_text": "y" * 200}}
        raw_slots = [{"slot_type": "public", "topic": "Hijacked", "phenomenon": "p", "mechanism": "m", "source_ids": [22]}]
        hydrated, _ = select._hydrate_llm_slots(raw_slots, pub_by_id, intr_by_id)
        self.assertEqual(hydrated[0]["payload"]["slot_status"], "empty_pool")

        self._insert_feed_item(1, "pub-only", "Public Only Topic", hours_ago=1, body_len=240)
        out = select.select_daily_topics(select.SelectRequest(db_path=self.db_path, no_llm=True))
        self.assertEqual(out["degraded_reason"], "interest_empty_pool")
        self.assertEqual(out["slots"][1]["payload"]["slot_status"], "empty_pool")

    def test_23_config_cap_rejects_null_bool_and_nan(self) -> None:
        for bad in (None, True, float("nan")):
            with mock.patch("config.load_runtime_config", return_value={"ai_briefing_cap_cny": bad}):
                with self.assertRaises(ValueError):
                    config.get_briefing_cap_cny()

    def test_24_candidate_limit_30_and_max_5_recommended_books(self) -> None:
        self.assertEqual(ground.MAX_CANDIDATE_BOOKS, 30)
        self.assertEqual(ground.MAX_RECOMMENDED_BOOKS, 5)
        cand_map = {
            i: {"book": {"id": i, "reading_status": "unread"}, "anchors": {f"B{i}.1": "anchor"}, "chapter_hint": ""}
            for i in range(1, 7)
        }
        parsed = {
            "books": [{"book_id": i, "role": "对照", "why": "w", "book_anchor_id": f"B{i}.1", "source_anchor_id": "S1"} for i in range(1, 7)],
            "missing_books": [],
        }
        books, _ = ground._verify_llm_grounding(parsed, cand_map, {"S1": "src"})
        self.assertEqual(len(books), 5)

    def test_25_auto_export_missing_books_to_book_list_format_and_dedupe(self) -> None:
        import os
        from briefing import wishlist as wl_mod
        from zlibfetch.booklist import parse_book_list

        self._insert_book(10, "Existing Owned Book", author="Alice Smith")
        target = self.tmp_root / "待下载书籍书名汇总_英文名版.md"
        cfg_file = self.tmp_root / "config.json"
        target.write_text(
            "# 待下载书籍书名汇总（英文名版）\n\n"
            "## 2026.11.14新书推荐\n\n"
            "| 英文名 | 中文名（参考） | 作者 | 来源文章 | 简介 | 备注 |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
            "| Already Listed Book | 已在列表书 | Bob | old.md | — | 备注 |\n\n"
            "## 待确认 / 未识别\n\n",
            encoding="utf-8",
        )
        cfg_file.write_text(json.dumps({"book_list_path": str(target)}), encoding="utf-8")
        slots = [
            {
                "topic": "组织韧性与AI风险",
                "payload": {
                    "sources": [{"feed_name": "Guardian"}],
                    "missing_books": [
                        {"title_en": "Existing Owned Book", "title_zh": "已入库书", "author": "Alice Smith", "why": "skip owned"},
                        {"title_en": "Already Listed Book", "title_zh": "已在列表", "author": "Bob", "why": "skip dup"},
                        {"title_en": "", "title_zh": "纯中文跳过", "author": "X", "why": "skip zh"},
                        {"title_en": "The Resilience Imperative", "title_zh": "韧性律令", "author": "Jane Doe", "why": "解释系统恢复边界"},
                    ],
                },
            },
            {
                "topic": "第二议题",
                "payload": {
                    "sources": [{"feed_name": "MIT"}],
                    "missing_books": [
                        {"title_en": "Design for Failure", "title_zh": "容错设计", "author": "John Roe", "why": "组织容错框架"},
                    ],
                },
            },
        ]
        with mock.patch.object(config, "CONFIG_PATH", cfg_file), \
             mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LIBRARY_BRIEFING_WISHLIST_PATH", None)
            count = wl_mod.auto_export_missing_books(self.db_path, "2026-12-17", slots)
            self.assertEqual(count, 2)
            self.assertEqual(wl_mod.auto_export_missing_books(self.db_path, "2026-12-17", slots), 0)
        text = target.read_text(encoding="utf-8")
        self.assertIn("## 2026.12.17每日早报推荐", text)
        self.assertLess(text.index("## 2026.12.17每日早报推荐"), text.index("## 待确认 / 未识别"))
        self.assertIn("每日思想早报/组织韧性与AI风险", text)
        self.assertEqual(text.count("## 2026.12.17每日早报推荐"), 1)
        parsed = parse_book_list(target)
        titles = {e.english_title for e in parsed.entries}
        self.assertEqual(titles, {"Already Listed Book", "The Resilience Imperative", "Design for Failure"})

    def test_26_reconcile_ignores_stopwords_matches_ingested_book_and_marks_md(self) -> None:
        import os
        from briefing import wishlist as wl_mod

        target = self.tmp_root / "待下载书籍书名汇总_英文名版.md"
        cfg_file = self.tmp_root / "config.json"
        target.write_text(
            "# 待下载书籍书名汇总（英文名版）\n\n"
            "## 2026.11.14新书推荐\n\n"
            "| 英文名 | 中文名（参考） | 作者 | 来源文章 | 简介 | 备注 |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
            "| White Bears and Other Unwanted Thoughts | 白熊旧条目 | Daniel Wegner | 2026.11.14.md | — | 手工备注 |\n\n"
            "## 待确认 / 未识别\n\n",
            encoding="utf-8",
        )
        cfg_file.write_text(json.dumps({"book_list_path": str(target)}), encoding="utf-8")
        with mock.patch.object(config, "CONFIG_PATH", cfg_file), \
             mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LIBRARY_BRIEFING_WISHLIST_PATH", None)
            exported = wl_mod.auto_export_missing_books(
                self.db_path,
                "2026-12-17",
                [{"topic": "自我控制悖论", "payload": {"sources": [], "missing_books": [
                    {"title_en": "White Bears and Other Unwanted Thoughts: Suppression, Obsession, and the Psychology of Mental Control", "title_zh": "白熊与其他不受欢迎的念头", "author": "Daniel M. Wegner", "why": "w"}
                ]}}],
            )
            self.assertEqual(exported, 1)
            for i in range(1, 270):
                self._insert_book(1000 + i, f"Cats and Dogs Vol {i}", author="Anon")
            self._insert_book(
                2000,
                "白熊与不想要的念头 (White bears and other unwanted thoughts : suppression, obsession, and the psychology of mental control)",
                author="Wegner, Daniel M., 1948",
            )
            res = wl_mod.reconcile_all_wishlist(self.db_path)
            self.assertEqual(res["acquired"], 1)
            self.assertEqual(res["md_updated"], 1)
            self.assertEqual(wl_mod.reconcile_all_wishlist(self.db_path)["md_updated"], 0)
        text = target.read_text(encoding="utf-8")
        self.assertIn("来源：每日早报自动推荐；日期：2026-12-17；已入库", text)
        self.assertIn("| 手工备注 |", text)  # non-briefing row untouched

    def test_27_ground_slot_cooldown_exemption_and_persisted_search_lines(self) -> None:
        self._insert_feed_item(1, "pub-reground", "Public Governance", hours_ago=1)
        self._insert_book(10, "Book A", summary="Initial summary.")
        self._insert_book(11, "Book B", summary="Other summary.")
        with write_tx(self.db_path) as conn:
            conn.execute(
                "INSERT INTO briefing_runs (id, brief_date, trigger_source, status, lease_expires_at, started_at) VALUES (50, ?, 'manual', 'ready', '2099-01-01T00:00:00Z', '2026-12-17T00:00:00Z')",
                (datetime.date.today().isoformat(),),
            )
            conn.execute(
                "INSERT INTO daily_briefings (run_id, brief_date, slot_index, slot_type, topic, thread_key, payload_json, created_at) "
                "VALUES (50, ?, 0, 'public', 'Governance', 'governance', ?, '2026-12-17T01:00:00Z')",
                (datetime.date.today().isoformat(), json.dumps({"books": [{"book_id": 10}, {"book_id": 11}]})),
            )
            self.assertEqual(ground.collect_cooldown_book_ids(conn, 14), {10, 11})
            self.assertEqual(ground.collect_cooldown_book_ids(conn, 14, exempt_book_ids=(10,)), {11})

        slot = {
            "slot_type": "public",
            "topic": "Governance",
            "search_lines": ["governance feedback systems"],
            "payload": {"mechanism": "feedback", "sources": [], "books": [{"book_id": 10}]},
        }
        gctx = ground.GroundContext(db_path=self.db_path, no_llm=True, exempt_book_ids=(10,))
        with mock.patch("briefing.ground._execute_unified_hybrid_retrieval", return_value={"items": [{"id": 10, "title": "Book A", "reading_status": "unread", "summary": "Initial summary.", "toc_text": "Ch1", "core_points": [], "raw_rank_score": 1.0}]}), \
             mock.patch("briefing.ground.get_bge_engine", return_value=mock.MagicMock()):
            grounded, _ = ground.ground_slot(slot, gctx, [])
        self.assertEqual(grounded["payload"]["search_lines"], ["governance feedback systems"])
        self.assertEqual(grounded["payload"]["books"][0]["book_id"], 10)

        # Verify Chinese anchor/chapter fields override raw English sentences when LLM supplies them
        verified_b, _ = ground._verify_llm_grounding(
            {
                "books": [
                    {
                        "book_id": 10,
                        "role": "机制对照",
                        "why": "直接解释机制",
                        "book_anchor_id": "B1.1",
                        "book_anchor_zh": "翻译后的中文书内证据",
                        "source_anchor_id": "S1",
                        "source_anchor_zh": "翻译后的中文来源证据",
                        "chapter_hint_zh": "第一章 核物理基础",
                    }
                ]
            },
            {10: {"book": {"reading_status": "unread"}, "anchors": {"B1.1": "Raw English sentence"}, "chapter_hint": "Chapter 1 English"}},
            {"S1": "Raw English source sentence"},
        )
        self.assertEqual(verified_b[0]["book_anchor"], "翻译后的中文书内证据")
        self.assertEqual(verified_b[0]["source_anchor"], "翻译后的中文来源证据")
        self.assertEqual(verified_b[0]["chapter_hint"], "第一章 核物理基础")

    def test_28_five_domain_buckets_deep_15d_window_and_5_slots(self) -> None:
        from briefing import domains as domain_mod

        self.assertEqual(domain_mod.resolve_feed_domain("心理学与脑科学", "interest"), "科学心理")
        self.assertEqual(domain_mod.resolve_feed_domain("商业战略", "interest"), "商业战略")
        self.assertEqual(domain_mod.resolve_feed_domain("人文历史艺术", "interest"), "人文历史艺术")

        # Insert fresh item in AI工程科技 (feed 7), plus 10-day-old deep items in 商业战略/科学心理/人文历史艺术,
        # and a 10-day-old item in 时政宏观 (feed 4, must NOT leak into short 36h window; feed 1 has fresh item)
        self._insert_feed_item(1, "p-fresh", "Public Macro Fresh", hours_ago=2, body_len=240)
        self._insert_feed_item(4, "p-stale-10d", "Old Breaking News", hours_ago=240, body_len=240)
        self._insert_feed_item(7, "ai-fresh", "AI Engineering Fresh", hours_ago=2, body_len=240)
        with write_tx(self.db_path) as conn:
            f_biz = conn.execute("SELECT id FROM briefing_feeds WHERE name = 'Works in Progress'").fetchone()[0]
            f_sci = conn.execute("SELECT id FROM briefing_feeds WHERE name = 'PsyPost'").fetchone()[0]
            f_hum = conn.execute("SELECT id FROM briefing_feeds WHERE name = 'Literary Hub'").fetchone()[0]
        self._insert_feed_item(f_biz, "biz-10d", "Industrial History Essay", hours_ago=240, body_len=240)
        self._insert_feed_item(f_sci, "sci-10d", "Cognitive Psychology Study", hours_ago=240, body_len=240)
        self._insert_feed_item(f_hum, "hum-10d", "Architectural History Essay", hours_ago=240, body_len=240)

        conn = get_conn(self.db_path)
        try:
            pub, intr, _ = select.load_pool_candidates(conn, window_hours=36)
        finally:
            conn.close()
        self.assertEqual([x["title"] for x in pub], ["Public Macro Fresh"])
        self.assertEqual({x["domain"] for x in intr}, {"AI工程科技", "商业战略", "科学心理", "人文历史艺术"})

        with mock.patch("briefing.ground._execute_unified_hybrid_retrieval", return_value={"items": []}), \
             mock.patch("briefing.ground.get_bge_engine", return_value=mock.MagicMock()):
            res = run_daily.run_daily_pipeline(run_daily.DailyRunOptions(dry_run=True, no_llm=True, skip_fetch=True, db_path=self.db_path))
        self.assertEqual(len(res["slots"]), 5)
        domains = [s["payload"]["domain"] for s in res["slots"]]
        self.assertEqual(domains, ["时政宏观", "AI工程科技", "商业战略", "科学心理", "人文历史艺术"])
        assigned = store.assign_slot_indices(res["slots"])
        self.assertEqual([s["slot_index"] for s in assigned], [0, 1, 2, 3, 4])

    def test_29_verify_llm_grounding_caps_and_dedups_up_to_3_missing_books(self) -> None:
        _, missing = ground._verify_llm_grounding(
            {
                "books": [],
                "missing_books": [
                    {"title_en": "Book One", "title_zh": "缺书一", "author": "A1", "why": "维度一"},
                    {"title_en": "Powers of Ten", "title_zh": "十的次方", "author": "Morrison", "why": "[注：此条为示例占位，不宜采用；建议改补《想象的共同体》]"},
                    {"title_en": "Book One", "title_zh": "缺书一", "author": "A1", "why": "重复忽略"},
                    {"title_en": "Book Two", "title_zh": "缺书二", "author": "A2", "why": "维度二"},
                    {"title_en": "Book Three", "title_zh": "缺书三", "author": "A3", "why": "维度三"},
                    {"title_en": "Book Four", "title_zh": "缺书四", "author": "A4", "why": "超出上限"},
                ],
            },
            {},
            {},
        )
        self.assertEqual([m["title_zh"] for m in missing], ["缺书一", "缺书二", "缺书三"])

    def test_30_cross_day_dedup_excludes_used_items_and_prevents_stale_interleave(self) -> None:
        # Simulate single stale OpenAI item vs multiple fresh Simon Willison items
        items = [
            {"feed_item_id": 29224, "feed_id": 20, "feed_name": "OpenAI News"},
            {"feed_item_id": 101, "feed_id": 19, "feed_name": "Simon Willison Weblog"},
            {"feed_item_id": 102, "feed_id": 19, "feed_name": "Simon Willison Weblog"},
        ]
        ordered = select._prefer_fresh_items(items, {29224})
        self.assertEqual([x["feed_item_id"] for x in ordered], [101, 102, 29224])
        bucket = select._pick_domain_bucket(items, {29224}, quota=8)
        self.assertEqual([x["feed_item_id"] for x in bucket], [101, 102])
        # If every item in the domain is already used, fallback keeps them rather than emptying the slot
        fallback_bucket = select._pick_domain_bucket([items[0]], {29224}, quota=8)
        self.assertEqual([x["feed_item_id"] for x in fallback_bucket], [29224])

        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        with write_tx(self.db_path) as conn:
            conn.execute(
                "INSERT INTO briefing_runs (id, brief_date, trigger_source, status, lease_expires_at, started_at) "
                "VALUES (90, ?, 'schedule', 'ready', '2099-01-01T00:00:00Z', '2026-12-19T00:00:00Z')",
                (yesterday,),
            )
            conn.execute(
                "INSERT INTO daily_briefings (run_id, brief_date, slot_index, slot_type, topic, payload_json, created_at) "
                "VALUES (90, ?, 1, 'interest', '昨日已出AI议题', '{}', '2026-12-19T00:01:00Z')",
                (yesterday,),
            )
            recent = select._collect_recent_prior_topics(conn, days=7)
        self.assertIn("昨日已出AI议题", recent)
        prompt = select._build_select_prompt(
            {"interest_prompt": "ai", "preferred_categories": [], "excluded_categories": [], "memory_overlay": ""},
            [], [], prior_topics=recent,
        )
        self.assertIn("昨日已出AI议题", prompt)

    def test_31_llm_mode_retries_missing_domain_and_never_emits_offline_fallback(self) -> None:
        fid_pub = self._insert_feed_item(1, "p-llm-31", "Global Trade Shift", hours_ago=2, body_len=240)
        fid_ai = self._insert_feed_item(7, "ai-llm-31", "Agent Eval Harness", hours_ago=2, body_len=240)
        with write_tx(self.db_path) as conn:
            f_biz = conn.execute("SELECT id FROM briefing_feeds WHERE name = 'Works in Progress'").fetchone()[0]
        fid_biz = self._insert_feed_item(f_biz, "biz-llm-31", "Factory Learning Curve", hours_ago=2, body_len=240)

        def _make_slot(stype: str, dom: str, topic: str, sid: int) -> dict:
            return {
                "slot_type": stype,
                "domain": dom,
                "topic": topic,
                "phenomenon": "现象说明",
                "mechanism": "机制说明",
                "perspectives": ["视角一"],
                "open_question": "开放问题？",
                "search_lines": ["systems mechanism", "resilience"],
                "source_ids": [sid],
            }

        first_reply = {
            "slots": [
                _make_slot("public", "时政宏观", "全球贸易格局重构", fid_pub),
                _make_slot("interest", "商业战略", "工厂学习曲线与壁垒", fid_biz),
            ]
        }
        retry_ok = {"slots": [_make_slot("interest", "AI工程科技", "智能体评估框架的工程边界", fid_ai)]}
        usage = {"prompt_tokens": 100, "completion_tokens": 80}

        with mock.patch("briefing.select.deepseek_client.chat_json", side_effect=[(first_reply, usage), (retry_ok, usage)]) as mocked:
            res_ok = select.select_daily_topics(select.SelectRequest(db_path=self.db_path, no_llm=False, dry_run=True, model="deepseek-flash"))
        self.assertEqual(mocked.call_count, 2)
        self.assertEqual([s["payload"]["domain"] for s in res_ok["slots"]], ["时政宏观", "AI工程科技", "商业战略"])
        for slot in res_ok["slots"]:
            blob = json.dumps(slot, ensure_ascii=False)
            self.assertNotIn("外文专题待译", blob)
            self.assertNotIn("离线兜底模式", blob)

        with mock.patch("briefing.select.deepseek_client.chat_json", side_effect=[(first_reply, usage), ({"slots": []}, usage)]) as mocked_empty:
            res_skip = select.select_daily_topics(select.SelectRequest(db_path=self.db_path, no_llm=False, dry_run=True, model="deepseek-flash"))
        self.assertEqual(mocked_empty.call_count, 2)
        self.assertEqual([s["payload"]["domain"] for s in res_skip["slots"]], ["时政宏观", "商业战略"])
        for slot in res_skip["slots"]:
            blob = json.dumps(slot, ensure_ascii=False)
            self.assertNotIn("外文专题待译", blob)
            self.assertNotIn("离线兜底模式", blob)


if __name__ == "__main__":
    unittest.main()
