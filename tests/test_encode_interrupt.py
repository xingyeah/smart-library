"""Stopping a long vector encode must not wait for the queued batches."""

import sys
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import build_bge_index  # noqa: E402

PASSAGES = [(row, f"passage {row}") for row in range(4000)]


class EncodeInterruptTest(unittest.TestCase):
    def encode(self, run_batch):
        with mock.patch.object(build_bge_index, "_create_worker_session"), \
             mock.patch.object(build_bge_index, "_run_session_batch", side_effect=run_batch) as batches, \
             mock.patch.object(build_bge_index, "print", create=True):
            try:
                return build_bge_index._encode_parallel_sessions(PASSAGES, 0.0), batches.call_count
            except KeyboardInterrupt:
                return None, batches.call_count

    def test_every_passage_is_encoded_once(self):
        results, _ = self.encode(lambda _bundle, batch: ([row for row, _ in batch], np.zeros((len(batch), 1))))
        self.assertEqual(sorted(row for rows, _ in results for row in rows), [row for row, _ in PASSAGES])

    def test_an_interrupt_drops_the_queued_batches(self):
        def slow_batch(_bundle, batch):
            build_bge_index.time.sleep(0.005)
            return [row for row, _ in batch], np.zeros((len(batch), 1))

        with mock.patch.object(build_bge_index, "_collect_encoded", side_effect=KeyboardInterrupt):
            results, started = self.encode(slow_batch)
        self.assertIsNone(results)
        self.assertLess(started, 100)  # of 1000 batches


if __name__ == "__main__":
    unittest.main()
