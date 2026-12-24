"""Bulk rewrite of bad synopses, with DeepSeek mocked and a temporary database (library DB untouched)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import book_enrichment_service as bes  # noqa: E402
import database  # noqa: E402
import rewrite_template_summaries as bulk  # noqa: E402

FILLER = "紧扣日常生活与心智成长实践，以生动贴切的语言分享关于{}的心得感悟、认知跃迁路径与践行建议"
HONEST = "价值投资，记录爱因斯坦在伯尔尼专利局的奇迹年突破，以及晚年投身反战与统一场论的探索"


class FindBadSummariesTest(unittest.TestCase):
    def test_stock_phrases_are_found_and_an_honest_synopsis_is_not(self):
        summaries = {number: FILLER.format(f"第{number}本书") for number in range(1, 21)}
        summaries.update({100: HONEST, 101: ""})
        self.assertEqual(bulk.find_bad_summaries(summaries), [*range(1, 21), 101])

    def test_stock_wording_between_different_phrases_is_found(self):
        summaries = {number: f"Author{number}代表性学术著作，深入讲授{chr(0x4E00 + number) * 12}" for number in range(1, 21)}
        self.assertEqual(bulk.find_bad_summaries(summaries), list(range(1, 21)))

    def test_a_series_name_many_books_share_is_not_stock(self):
        summaries = {number: f"讲谈社兴亡的世界史，{chr(0x4E00 + number) * 60}" for number in range(1, 31)}
        self.assertEqual(bulk.find_bad_summaries(summaries), [])

    def test_wording_only_a_few_books_share_is_not_stock(self):
        summaries = {number: FILLER.format(number) for number in range(1, bulk.MIN_BOOKS_SHARING)}
        self.assertEqual(bulk.find_bad_summaries(summaries), [])

    def test_a_copyright_page_is_bad_and_a_short_chinese_synopsis_is_not(self):
        summaries = {
            1: "Graduate Texts in Mathematics 171 San Francisco State University, San Francisco, CA, USA",
            2: "从投资视角分析人工智能对金融市场的影响",
        }
        self.assertEqual(bulk.find_bad_summaries(summaries), [1])


class BulkRunTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db_path = Path(folder.name) / "library.db"
        database.init_db(self.db_path)
        connect = lambda: database.get_conn(self.db_path)  # noqa: E731
        for patch in (
            mock.patch.object(bulk, "get_conn", connect),
            mock.patch.object(bes, "get_conn", connect),
            mock.patch.object(bulk, "CANDIDATES_PATH", Path(folder.name) / "candidates.json"),
            mock.patch.object(bulk, "FINISHED_ROUND_PATH", Path(folder.name) / "finished.json"),
            mock.patch.object(bulk, "sync_bge_m3_index"),
            mock.patch.object(bulk, "print", create=True),
            mock.patch.object(bulk.time, "sleep"),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def add_books(self, count, source="xlsx_curated"):
        conn = database.get_conn(self.db_path)
        try:
            ids = [conn.execute(
                "INSERT INTO books (dedup_key, title, norm_title, author, category, summary, summary_source) "
                "VALUES (?, 't', 't', 'a', '历史', ?, ?)", (f"{source}{number}", FILLER.format(number), source),
            ).lastrowid for number in range(count)]
            conn.commit()
            return ids
        finally:
            conn.close()

    def spend(self, cny):
        conn = database.get_conn(self.db_path)
        try:
            conn.execute("INSERT INTO ai_usage (day, feature, calls, tokens_in, tokens_out, cost) VALUES ('d', ?, 1, 0, 0, ?)",
                         (bulk.FEATURE, cny))
            conn.commit()
        finally:
            conn.close()

    def test_hand_written_and_already_refreshed_books_are_not_candidates(self):
        imported = self.add_books(20)
        self.add_books(20, "manual")
        self.add_books(20, "ai_refreshed")
        self.assertEqual(bulk.pending_books(), imported)

    def test_a_second_run_keeps_the_first_list_when_the_filler_is_no_longer_common(self):
        ids = self.add_books(20)
        bulk.CANDIDATES_PATH.write_text(json.dumps(ids), encoding="utf-8")
        conn = database.get_conn(self.db_path)
        try:
            conn.execute("UPDATE books SET summary_source = 'ai_refreshed', summary = 'x' WHERE id > ?", (ids[2],))
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(bulk.pending_books(), ids[:3])

    def test_books_an_earlier_round_left_behind_are_not_tried_again(self):
        ids = self.add_books(20)
        bulk.FINISHED_ROUND_PATH.write_text(json.dumps(ids[:5]), encoding="utf-8")
        self.assertEqual(bulk.pending_books(), ids[5:])

    def test_the_run_stops_at_the_total_budget(self):
        self.spend(40.0)
        with mock.patch.object(bulk, "rewrite_one") as rewrite:
            bulk.run([1, 2, 3], max_cny=40.0)
        rewrite.assert_not_called()

    def test_the_run_stops_when_most_calls_fail(self):
        with mock.patch.object(bulk, "CHUNK_SIZE", 2), \
             mock.patch.object(bulk, "rewrite_one", return_value="failed: x") as rewrite:
            totals = bulk.run([1, 2, 3, 4], max_cny=40.0)
        self.assertEqual((rewrite.call_count, totals["failed"]), (2, 2))
        bulk.sync_bge_m3_index.assert_not_called()

    def test_the_run_stops_when_the_book_disk_cannot_be_opened(self):
        ids = self.add_books(4)  # these books have no file path at all
        with mock.patch.object(bulk, "CHUNK_SIZE", 2):
            totals = bulk.run(ids, max_cny=40.0)
        self.assertEqual(dict(totals), {"unopenable": 2})

    def test_only_a_book_whose_file_opens_counts_as_unreadable(self):
        book_id = self.add_books(1)[0]
        book_file = self.db_path.with_name("scan.pdf")
        book_file.write_bytes(b"%PDF-")
        conn = database.get_conn(self.db_path)
        try:
            conn.execute("UPDATE books SET primary_format = 'pdf', primary_path = ? WHERE id = ?", (str(book_file), book_id))
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(bulk.rewrite_one(book_id), "unreadable")
        book_file.chmod(0)
        self.assertEqual(bulk.rewrite_one(book_id), "unopenable")

    def test_a_bad_reply_is_retried_and_an_unreadable_book_is_not(self):
        with mock.patch.object(bes, "rewrite_book_metadata", side_effect=[ValueError("bad json"), None]) as rewrite:
            self.assertEqual(bulk.rewrite_one(1), "done")
        self.assertEqual(rewrite.call_count, 2)
        with mock.patch.object(bes, "rewrite_book_metadata", side_effect=bes.NoReadableTextError("scan")) as rewrite:
            self.assertEqual(bulk.rewrite_one(1), "unreadable")
        self.assertEqual(rewrite.call_count, 1)

    def test_a_book_the_content_filter_blocks_is_asked_once_and_kept(self):
        book_id = self.add_books(1)[0]
        with mock.patch.object(bes, "_extract_sample_content", return_value="正文"), \
             mock.patch.object(bes.ds, "chat", return_value=("", {})) as chat:
            self.assertEqual(bulk.rewrite_one(book_id), "refused")
        self.assertEqual(chat.call_count, 1)

    def test_a_synopsis_written_by_hand_meanwhile_is_kept(self):
        book_id = self.add_books(1, "manual")[0]
        with mock.patch.object(bes, "_extract_sample_content", return_value="正文"), \
             mock.patch.object(bes, "_call_llm_enrichment", return_value={"clean_title": "t"}):
            self.assertEqual(bulk.rewrite_one(book_id), "skipped")


class PdfSampleTest(unittest.TestCase):
    def sample(self, pages):
        bridge = mock.Mock()
        bridge.pdf_page_sizes.return_value = [[1, 1]] * len(pages)
        bridge.pdf_page_text.side_effect = lambda _path, index: pages[index]
        with mock.patch.object(bes, "get_native_bridge", return_value=bridge):
            return bes._extract_sample_content({"primary_format": "PDF", "primary_path": "x.pdf", "id": 1})

    def test_body_pages_are_read_and_the_copyright_page_is_not(self):
        text = self.sample(["Cover", "Copyright 2001 " + "c" * 300, "正文" * 200])
        self.assertEqual(text, "正文" * 200)

    def test_a_scan_or_an_unopenable_pdf_gives_no_text(self):
        self.assertEqual(self.sample(["", "", ""]), "")
        self.assertEqual(self.sample([]), "")

    def test_the_sample_stays_short(self):
        self.assertLessEqual(len(self.sample(["长" * 5000] * 20)), 4000)


if __name__ == "__main__":
    unittest.main()
