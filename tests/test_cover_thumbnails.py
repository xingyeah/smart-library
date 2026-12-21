"""Cover thumbnails: large covers shrink and are cached, small ones are served as they are."""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from http_api.handlers import reading  # noqa: E402

LARGE_COVER = next((p for p in sorted(reading.COVERS_DIR.glob("*.jpg")) if p.stat().st_size > 200 * 1024), None)


@unittest.skipUnless(shutil.which("sips") and LARGE_COVER, "needs macOS sips and a large cover in data/covers")
class CoverThumbnailTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        patch = mock.patch.object(reading, "COVER_THUMB_DIR", self.root / "thumbs")
        patch.start()
        self.addCleanup(patch.stop)

    def test_large_cover_becomes_a_cached_thumbnail(self):
        cover = self.root / "big.jpg"
        shutil.copy(LARGE_COVER, cover)
        thumb = reading._cover_thumbnail(cover, 360)
        self.assertEqual(thumb, self.root / "thumbs" / "360" / "big.jpg")
        self.assertLess(thumb.stat().st_size, cover.stat().st_size / 2)
        with mock.patch.object(reading.subprocess, "run") as run:
            self.assertEqual(reading._cover_thumbnail(cover, 360), thumb)
        run.assert_not_called()

    def test_small_cover_is_served_as_is(self):
        cover = self.root / "small.jpg"
        cover.write_bytes(LARGE_COVER.read_bytes()[:1000])
        self.assertEqual(reading._cover_thumbnail(cover, 360), cover)


class CoverThumbnailFailureTest(unittest.TestCase):
    def test_sips_timeout_serves_the_original(self):
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(reading, "COVER_THUMB_DIR", Path(tmp) / "thumbs"):
            cover = Path(tmp) / "big.jpg"
            cover.write_bytes(b"\xff\xd8\xff" + b"0" * reading.COVER_THUMB_MIN_BYTES)
            timeout = reading.subprocess.TimeoutExpired("sips", reading.SIPS_TIMEOUT_SEC)
            with mock.patch.object(reading.subprocess, "run", side_effect=timeout):
                self.assertEqual(reading._cover_thumbnail(cover, 360), cover)
            # the slot is released: a hung sips must not shrink the pool for later requests
            for _ in range(reading.MAX_CONCURRENT_SIPS):
                self.assertTrue(reading._SIPS_SLOTS.acquire(blocking=False))
            for _ in range(reading.MAX_CONCURRENT_SIPS):
                reading._SIPS_SLOTS.release()


class CoverThumbnailConcurrencyTest(unittest.TestCase):
    def test_requests_that_waited_for_a_slot_find_the_thumbnail_instead_of_making_it_again(self):
        import threading

        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(reading, "COVER_THUMB_DIR", Path(tmp) / "thumbs"):
            cover = Path(tmp) / "big.jpg"
            cover.write_bytes(b"\xff\xd8\xff" + b"0" * reading.COVER_THUMB_MIN_BYTES)
            runs = []

            def fake_sips(cmd, **_):
                runs.append(cmd)
                Path(cmd[cmd.index("--out") + 1]).write_bytes(b"thumb")
                return mock.Mock(returncode=0, stderr=b"")

            results = []
            with mock.patch.object(reading.subprocess, "run", fake_sips), \
                 mock.patch.object(reading, "_SIPS_SLOTS", threading.BoundedSemaphore(1)):
                workers = [threading.Thread(target=lambda: results.append(reading._cover_thumbnail(cover, 360))) for _ in range(8)]
                for worker in workers:
                    worker.start()
                for worker in workers:
                    worker.join()
            self.assertEqual(len(runs), 1)
            self.assertEqual(len({str(r) for r in results}), 1)
            self.assertEqual([p.name for p in (Path(tmp) / "thumbs" / "360").iterdir()], ["big.jpg"])  # no stray temp file

    def test_a_failed_sips_leaves_no_temp_file(self):
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(reading, "COVER_THUMB_DIR", Path(tmp) / "thumbs"):
            cover = Path(tmp) / "big.jpg"
            cover.write_bytes(b"\xff\xd8\xff" + b"0" * reading.COVER_THUMB_MIN_BYTES)

            def half_written_then_error(cmd, **_):
                Path(cmd[cmd.index("--out") + 1]).write_bytes(b"half")
                return mock.Mock(returncode=1, stderr=b"bad image")

            with mock.patch.object(reading.subprocess, "run", half_written_then_error):
                self.assertEqual(reading._cover_thumbnail(cover, 360), cover)
            self.assertEqual(list((Path(tmp) / "thumbs" / "360").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
