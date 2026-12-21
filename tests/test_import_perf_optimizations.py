import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import archiver  # noqa: E402
import build_bge_index  # noqa: E402
import database  # noqa: E402
import optimize_summaries  # noqa: E402


class ImportPerfOptimizationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "test.db"
        database.init_db(self.db_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_optimize_summaries_empty_only_ids_returns_immediately(self):
        with mock.patch.object(optimize_summaries, "load_xlsx_records") as m_load:
            res = optimize_summaries.run_summary_optimization(only_ids=[], rebuild_vectors=False)
        m_load.assert_not_called()
        self.assertEqual(res["total_books"], 0)
        self.assertEqual(res["updated_books"], 0)

    def test_optimize_summaries_dirty_check_skips_unchanged_rows(self):
        conn = database.get_conn(self.db_path)
        try:
            cur = conn.execute(
                "INSERT INTO books (dedup_key, title, norm_title, author, norm_author, category, summary, summary_source) "
                "VALUES ('k1', '测试书', '测试书', '张三', '张三', '人工智能与技术', '这是一本测试简介', 'l2_cleaned')"
            )
            bid = int(cur.lastrowid)
            conn.execute("UPDATE books SET updated_at = '2020-01-01 00:00:00' WHERE id = ?", (bid,))
            conn.commit()
        finally:
            conn.close()

        with (
            mock.patch.object(optimize_summaries, "get_conn", lambda: database.get_conn(self.db_path)),
            mock.patch.object(optimize_summaries, "load_xlsx_records", return_value={}),
            mock.patch.object(optimize_summaries, "rebuild_vector_cache") as m_vec,
        ):
            res1 = optimize_summaries.run_summary_optimization(only_ids=[bid], rebuild_vectors=False)
            self.assertEqual(res1["updated_books"], 1)

            conn = database.get_conn(self.db_path)
            try:
                conn.execute("UPDATE books SET updated_at = '2020-01-01 00:00:00' WHERE id = ?", (bid,))
                conn.commit()
            finally:
                conn.close()

            with mock.patch.object(optimize_summaries, "build_cjk_search_tokens") as m_tok:
                res2 = optimize_summaries.run_summary_optimization(only_ids=[bid], rebuild_vectors=False)
            m_tok.assert_not_called()
            m_vec.assert_not_called()
            self.assertEqual(res2["updated_books"], 0)

        conn = database.get_conn(self.db_path)
        try:
            row = conn.execute("SELECT updated_at FROM books WHERE id = ?", (bid,)).fetchone()
            self.assertEqual(row["updated_at"], "2020-01-01 00:00:00")
        finally:
            conn.close()

    def test_archiver_enrich_new_books_disables_inner_reindex(self):
        with (
            mock.patch("deepseek_client.api_key", return_value="sk-test"),
            mock.patch("enrich_ai.cmd_run") as m_run,
        ):
            archiver._enrich_new_books([1, 2, 3])
        m_run.assert_called_once()
        self.assertIs(m_run.call_args.kwargs.get("reindex"), False)

    def test_run_organize_pipeline_can_skip_vector_rebuild(self):
        with (
            mock.patch.object(archiver, "get_conn", lambda: database.get_conn(self.db_path)),
            mock.patch.object(archiver, "discover_source_files", return_value=[]),
            mock.patch.object(archiver, "rebuild_vector_cache") as m_vec,
        ):
            res = archiver.run_organize_pipeline(rebuild_vectors=False)
        m_vec.assert_not_called()
        self.assertEqual(res["new_ids"], [])

    def test_sync_bge_m3_index_skips_rewrite_when_unchanged(self):
        npy_path = self.root / "bge_m3_vectors.npy"
        meta_path = self.root / "bge_m3_meta.json"
        conn = database.get_conn(self.db_path)
        try:
            cur = conn.execute(
                "INSERT INTO books (dedup_key, title, norm_title, author, category, summary) "
                "VALUES ('k1', 'Alpha', 'alpha', 'A', '文学', '简介')"
            )
            bid = int(cur.lastrowid)
            conn.commit()
            row = conn.execute(f"{build_bge_index._BOOK_PASSAGE_SELECT} WHERE b.id = ?", (bid,)).fetchone()
        finally:
            conn.close()

        passage = build_bge_index.build_book_passage(row)
        p_hash = build_bge_index.compute_passage_hash(passage)
        vec = np.zeros((1, build_bge_index.EMBED_DIM), dtype=np.float32)
        vec[0, 0] = 1.0
        np.save(str(npy_path), vec)
        stamp = build_bge_index.vector_file_stamp(npy_path.stat())
        meta_path.write_text(
            json.dumps({
                "count": 1,
                "dim": build_bge_index.EMBED_DIM,
                "max_length": build_bge_index.EMBED_MAX_LENGTH,
                "passage_version": build_bge_index.PASSAGE_SCHEMA_VERSION,
                "book_ids": [bid],
                "passage_hashes": [p_hash],
                "vectors_stamp": stamp,
            }),
            encoding="utf-8",
        )

        class FakeEngine:
            def is_embedder_ready(self) -> bool:
                return True

            def load_vector_index(self) -> bool:
                return True

        with (
            mock.patch.object(build_bge_index, "get_conn", lambda: database.get_conn(self.db_path)),
            mock.patch.object(build_bge_index, "BGE_VEC_NPY_PATH", npy_path),
            mock.patch.object(build_bge_index, "BGE_VEC_META_PATH", meta_path),
            mock.patch.object(build_bge_index, "get_bge_engine", lambda: FakeEngine()),
            mock.patch.object(build_bge_index, "_write_bge_outputs") as m_write,
        ):
            res = build_bge_index.sync_bge_m3_index()
        m_write.assert_not_called()
        self.assertTrue(res["ok"])
        self.assertEqual(res["newly_encoded"], 0)


class CrossProcessSyncLockTest(unittest.TestCase):
    def test_a_sync_waits_while_another_process_holds_the_index_lock(self):
        import fcntl
        import tempfile
        import threading

        with tempfile.TemporaryDirectory() as folder:
            meta_path = Path(folder) / "bge_m3_meta.json"
            finished = threading.Event()
            with mock.patch.object(build_bge_index, "BGE_VEC_META_PATH", meta_path), \
                    mock.patch.object(build_bge_index, "_sync_bge_m3_index", return_value={"ok": True}):
                with open(meta_path.with_suffix(".lock"), "w") as other_process:
                    fcntl.flock(other_process.fileno(), fcntl.LOCK_EX)
                    worker = threading.Thread(target=lambda: (build_bge_index.sync_bge_m3_index(), finished.set()))
                    worker.start()
                    self.assertFalse(finished.wait(0.4), "the sync must wait for the lock holder")
                    fcntl.flock(other_process.fileno(), fcntl.LOCK_UN)
                worker.join(timeout=5)
            self.assertTrue(finished.is_set())


if __name__ == "__main__":
    unittest.main()
