import csv
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import stage1_organize as s1  # noqa: E402


class Stage1OrganizeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_third_book_with_the_same_name_and_hash_prefix_never_overwrites_an_archived_one(self):
        meta = {"cat_code": "07", "category": "历史与地缘政治", "clean_name": "同名书"}
        archived = []
        for number in range(4):
            target = s1._build_target_path(self.root, meta, ".epub", "abcdef0123")
            self.assertNotIn(target, archived)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(f"copy {number}".encode())
            archived.append(target)
        self.assertEqual([p.read_bytes() for p in archived], [f"copy {n}".encode() for n in range(4)])

    def test_resolve_category_variants_and_fallback(self):
        self.assertEqual(s1.resolve_category("07", ""), ("07", "历史与地缘政治"))
        self.assertEqual(s1.resolve_category("", "07_历史与地缘政治"), ("07", "历史与地缘政治"))
        self.assertEqual(s1.resolve_category("", "历史与地缘政治"), ("07", "历史与地缘政治"))
        # Invalid LLM category falls back to rule-based classification, not blind '14'
        code, cat = s1.resolve_category(
            "99",
            "未知分类",
            {"title": "线性代数与矩阵论", "subtitle": "", "author": "", "tags": [], "raw_description": "", "toc": []},
        )
        self.assertEqual((code, cat), ("01", "数学与统计"))

    def test_classify_books_batches_concurrently_and_caches_by_hash(self):
        parsed = [
            {
                "idx": i,
                "path": self.root / f"book_{i}.epub",
                "parsed": {"file_hash": f"hash_{i:04d}", "title": f"Book {i}", "author": "Author"},
                "llm_item": {"id": i, "filename": f"book_{i}", "title": f"Book {i}", "author": "Author", "desc": "", "toc": []},
            }
            for i in range(30)
        ]
        cfg = s1.Stage1Config(inbox_dir=self.root, dest_dir=self.root, batch_size=10, workers=8)
        cache_path = self.root / "cache.json"

        calls = []

        def fake_chat_json(messages, **kwargs):
            calls.append(kwargs)
            import json

            user_books = json.loads(messages[1]["content"])["books"]
            return (
                {
                    "books": [
                        {
                            "id": b["id"],
                            "cat_code": "02",
                            "category": "人工智能与技术",
                            "clean_name": f"Book {b['id']} (Author)",
                            "summary": "客观精准的内容简介测试文本",
                            "pub_year": "2025",
                        }
                        for b in user_books
                    ]
                },
                {},
            )

        with mock.patch.object(s1.ds, "chat_json", side_effect=fake_chat_json):
            res1 = s1.classify_books(parsed, cfg, cache_path=cache_path)
            self.assertEqual(len(calls), 3)
            self.assertTrue(all(c.get("thinking") is False for c in calls))
            self.assertEqual(len(res1), 30)
            self.assertEqual(res1[0]["cat_code"], "02")

            # Second run hits cache for all 30 books -> 0 LLM calls
            calls.clear()
            res2 = s1.classify_books(parsed, cfg, cache_path=cache_path)
            self.assertEqual(len(calls), 0)
            self.assertEqual(res2[29]["clean_name"], "Book 29 (Author)")

    def test_run_stage1_moves_files_handles_collisions_and_updates_csv(self):
        inbox = self.root / "inbox"
        dest = self.root / "dest"
        inbox.mkdir()
        (inbox / "raw_a.epub").write_bytes(b"content-a")
        (inbox / "raw_b.epub").write_bytes(b"content-b")

        csv_path = self.root / "catalog.csv"
        xlsx_path = self.root / "catalog.xlsx"
        cache_path = self.root / "cache.json"

        def fake_parse(path_str, source_name=""):
            p = Path(path_str)
            return {
                "file_hash": "aaaaaa111111" if p.name == "raw_a.epub" else "bbbbbb222222",
                "title": "Same Name",
                "author": "Writer",
                "raw_description": "Test desc",
                "toc": [],
                "pub_year": "2024",
            }

        def fake_chat_json(messages, **kwargs):
            import json

            books = json.loads(messages[1]["content"])["books"]
            return (
                {
                    "books": [
                        {
                            "id": b["id"],
                            "cat_code": "07",
                            "category": "历史与地缘政治",
                            "clean_name": "Same Name (Writer)",
                            "summary": "历史学研究专著，梳理关键制度演进。",
                            "pub_year": "2024",
                        }
                        for b in books
                    ]
                },
                {},
            )

        cfg = s1.Stage1Config(inbox_dir=inbox, dest_dir=dest, source_name="微信读书", skip_xlsx=True)
        orig_update = s1._update_catalog_files
        with (
            mock.patch.object(s1, "parse_ebook", side_effect=fake_parse),
            mock.patch.object(s1.ds, "chat_json", side_effect=fake_chat_json),
            mock.patch.object(
                s1,
                "_update_catalog_files",
                lambda entries, skip_xlsx=False: orig_update(entries, skip_xlsx=skip_xlsx, csv_path=csv_path, xlsx_path=xlsx_path),
            ),
        ):
            res = s1.run_stage1(cfg, cache_path=cache_path)

        self.assertEqual(res["moved"], 2)
        cat_dir = dest / "07_历史与地缘政治"
        moved_files = sorted(p.name for p in cat_dir.iterdir())
        self.assertEqual(len(moved_files), 2)
        self.assertEqual(moved_files[0], "Same Name (Writer) [bbbbbb].epub")
        self.assertEqual(moved_files[1], "Same Name (Writer).epub")

        with open(csv_path, "r", encoding="utf-8-sig") as fp:
            rows = list(csv.DictReader(fp))
        self.assertEqual(len(rows), 2)
        self.assertEqual({r["分类编号"] for r in rows}, {"07"})


if __name__ == "__main__":
    unittest.main()
