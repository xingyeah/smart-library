"""Local cross-encoder pass over shelf results, with the model mocked (no model files, library DB untouched)."""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from http_api.handlers import recommend  # noqa: E402
from search import local_rerank  # noqa: E402

LONG_QUERY = "带有哲学思考的科幻小说"


def _books(count):
    return [{"id": number, "title": f"book {number}", "_ai_meta": {}} for number in range(1, count + 1)]


class _Engine:
    def __init__(self, scores=None, is_ready=True):
        self.scores, self.is_ready, self.calls = scores or {}, is_ready, 0

    def is_reranker_ready(self):
        return self.is_ready

    def rerank_pairs(self, query, docs, **_options):
        self.calls += 1
        return {book_id: self.scores.get(book_id, 0.5) for book_id, _ in docs}


class LocalRerankTest(unittest.TestCase):
    def rerank(self, engine, query=LONG_QUERY, count=5):
        with mock.patch.object(local_rerank, "get_bge_engine", return_value=engine):
            items, reason = local_rerank.rerank_locally(query, _books(count))
        return [book["id"] for book in items], reason

    def test_a_clearly_better_book_moves_up_and_equal_scores_keep_shelf_order(self):
        self.assertEqual(self.rerank(_Engine({4: 0.99})), ([4, 1, 2, 3, 5], ""))

    def test_a_tiny_lead_does_not_overturn_the_shelf_order(self):
        self.assertEqual(self.rerank(_Engine({5: 0.52})), ([1, 2, 3, 4, 5], ""))

    def test_extreme_probabilities_are_ranked_without_an_error(self):
        self.assertEqual(self.rerank(_Engine({1: 0.0, 3: 1.0})), ([3, 2, 4, 5, 1], ""))

    def test_books_after_the_head_stay_in_place(self):
        ids, _ = self.rerank(_Engine({20: 0.99}), count=23)
        self.assertEqual((ids[0], ids[-3:], len(ids)), (20, [21, 22, 23], 23))

    def test_a_short_title_query_skips_the_model(self):
        engine = _Engine({3: 0.99})
        self.assertEqual(self.rerank(engine, query="三体"), ([1, 2, 3, 4, 5], "notneeded"))
        self.assertEqual(engine.calls, 0)

    def test_missing_model_or_busy_model_keeps_the_order(self):
        self.assertEqual(self.rerank(_Engine(is_ready=False)), ([1, 2, 3, 4, 5], "nomodel"))
        with mock.patch.object(local_rerank, "BUSY_WAIT_SEC", 0.01), local_rerank._model_lock:
            self.assertEqual(self.rerank(_Engine({4: 0.99})), ([1, 2, 3, 4, 5], "busy"))

    def test_a_model_error_releases_the_lock(self):
        engine = _Engine()
        engine.rerank_pairs = mock.Mock(side_effect=RuntimeError("onnx"))
        with self.assertRaises(RuntimeError):
            self.rerank(engine)
        self.assertFalse(local_rerank._model_lock.locked())


class RequestTest(unittest.TestCase):
    def test_bad_bodies_are_refused_before_the_database(self):
        for body in ({}, {"query": "q"}, {"query": " ", "ids": [1]}, {"query": "q", "ids": ["x"]}, {"query": "q", "ids": 5}):
            with mock.patch.object(recommend, "send_json") as send, mock.patch.object(recommend, "get_conn") as conn:
                recommend.handle_post_search_local_rerank(None, {}, body)
            self.assertEqual(send.call_args.args[1:], ({"ok": False, "reason": "empty"}, 400), body)
            conn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
