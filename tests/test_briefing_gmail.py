"""Unit tests for read-only Gmail IMAP briefing source integration."""

import email.message
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from briefing import feeds as feed_mod, fetch as fetch_mod, gmail_imap  # noqa: E402
from database import get_conn, init_db, write_tx  # noqa: E402


class GmailImapTests(unittest.TestCase):
    def test_uri_validation_and_mask_email(self) -> None:
        self.assertEqual(gmail_imap.validate_gmail_uri("gmail://label/Newsletter"), "gmail://label/Newsletter")
        self.assertEqual(gmail_imap.validate_gmail_uri("gmail://sender/News@Substack.com"), "gmail://sender/news@substack.com")
        self.assertEqual(gmail_imap.validate_gmail_uri("gmail://sender/substack.com"), "gmail://sender/substack.com")
        for bad in ("gmail://", "gmail://label/", "gmail://label/bad\nname", "gmail://sender/invalid", "gmail://other/foo"):
            with self.assertRaises(ValueError):
                gmail_imap.validate_gmail_uri(bad)
        self.assertEqual(gmail_imap.mask_email("alice@gmail.com"), "a***@gmail.com")

    def test_parse_email_bytes_strips_html_and_unsubscribe_tail(self) -> None:
        msg = email.message.EmailMessage()
        msg["Subject"] = "Deep Systems Thinking Weekly"
        msg["From"] = "Editor <editor@example-news.com>"
        msg["Date"] = "Mon, 21 Dec 2026 08:00:00 +0000"
        msg["Message-ID"] = "<msg-001@example-news.com>"
        body = (
            "<html><head><style>body{color:red}</style></head><body>"
            "<p>" + ("Systems feedback loops determine resilience across organizations. " * 6) + "</p>"
            "<p>To unsubscribe from this email, click here.</p>"
            "</body></html>"
        )
        msg.set_content(body, subtype="html")
        parsed = gmail_imap.parse_email_bytes(msg.as_bytes(), "2026-12-22T00:00:00Z")
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["guid"], "gmail:msg-001@example-news.com")
        self.assertEqual(parsed["link"], "")
        self.assertEqual(parsed["sender_email"], "editor@example-news.com")
        self.assertNotIn("color:red", parsed["body_text"])
        self.assertNotIn("To unsubscribe", parsed["body_text"])

    def test_fetch_gmail_feeds_routes_sender_rules_and_persists_into_feed_items(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "lib.db"
            init_db(db_path)
            with write_tx(db_path) as conn:
                lbl = feed_mod.add_feed(conn, feed_mod.FeedSpec(name="Gmail Newsletter", url="gmail://label/Newsletter", pool="interest", category="人文历史艺术", min_body_chars=80))
                snd = feed_mod.add_feed(conn, feed_mod.FeedSpec(name="Stratechery Mail", url="gmail://sender/stratechery.com", pool="interest", category="商业战略", min_body_chars=80))
            sample_items = [
                {"guid": "gmail:a", "title": "Strategy Essay", "link": "", "published_at": "2026-12-21T08:00:00Z", "body_text": "B" * 120, "content_hash": "ha", "fetched_at": "2026-12-22T00:00:00Z", "sender_email": "ben@stratechery.com"},
                {"guid": "gmail:b", "title": "History Note", "link": "", "published_at": "2026-12-21T09:00:00Z", "body_text": "C" * 120, "content_hash": "hb", "fetched_at": "2026-12-22T00:00:00Z", "sender_email": "other@culture.org"},
            ]
            fake_imap = mock.MagicMock()
            with mock.patch("briefing.gmail_imap.load_gmail_credentials", return_value=("u@gmail.com", "abcd1234efgh5678")), \
                 mock.patch("briefing.gmail_imap._open_imap_client", return_value=fake_imap), \
                 mock.patch("briefing.gmail_imap._select_and_fetch_label", return_value=(True, [dict(x) for x in sample_items], "")):
                res = gmail_imap.fetch_gmail_feeds([lbl, snd], "")
            stats = fetch_mod._persist_fetch_results(db_path, res)
            self.assertEqual(stats["feeds_ok"], 2)
            self.assertEqual(stats["items_inserted"], 2)
            conn = get_conn(db_path)
            try:
                rows = {r["title"]: r["feed_id"] for r in conn.execute("SELECT feed_id, title FROM feed_items").fetchall()}
            finally:
                conn.close()
            self.assertEqual(rows["Strategy Essay"], snd["id"])
            self.assertEqual(rows["History Note"], lbl["id"])

    def test_safe_error_redacts_password(self) -> None:
        redacted = gmail_imap._safe_error(RuntimeError("login failed secretpass123456"), "secretpass123456")
        self.assertNotIn("secretpass123456", redacted)
        self.assertIn("***", redacted)

    def test_pick_newest_msg_ids_handles_both_orders(self) -> None:
        ids = [b"1", b"2", b"3", b"4", b"5"]
        with mock.patch("briefing.gmail_imap._fetch_msg_date_ts", side_effect=[200.0, 100.0]):
            self.assertEqual(gmail_imap._pick_newest_msg_ids(mock.MagicMock(), ids, 2), [b"1", b"2"])
        with mock.patch("briefing.gmail_imap._fetch_msg_date_ts", side_effect=[100.0, 200.0]):
            self.assertEqual(gmail_imap._pick_newest_msg_ids(mock.MagicMock(), ids, 2), [b"5", b"4"])

    def test_parse_email_bytes_filters_noise_subjects(self) -> None:
        noise_titles = [
            "Jianmei Huang 给你发了消息，还有另外 75 条动态更新",
            "您与“Antigravity for Gmail”共享了一些 Google 账号数据",
            "Use year-end budget to stay ahead in 2027 - with 25% off The Information",
            "Claim your $70 in Cloud credits. Build in AI Studio.",
        ]
        for subj in noise_titles:
            msg = email.message.EmailMessage()
            msg["Subject"] = subj
            msg["From"] = "noreply@example.com"
            msg.set_content("Substantive body placeholder text. " * 6)
            self.assertIsNone(gmail_imap.parse_email_bytes(msg.as_bytes(), "2026-12-22T00:00:00Z"), subj)


if __name__ == "__main__":
    unittest.main()
