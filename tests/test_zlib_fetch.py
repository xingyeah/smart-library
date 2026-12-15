"""zlibfetch: wishlist parsing, library comparison, candidate grading, search rounds, downloads and run state."""

import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import List

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from zlibfetch.booklist import BookEntry, parse_book_list
from zlibfetch.candidates import Candidate, Grade, grade_candidate, parse_size, pick_best
from zlibfetch.files import InvalidDownloadError, book_file_stem, install_download, validate_ebook
from zlibfetch.library import LibraryBook, find_library_match
from zlibfetch.runner import RunOptions, Runner, RunnerDeps
from zlibfetch.state import (
    STATUS_DOWNLOADED, STATUS_FAILED, STATUS_IN_LIBRARY, STATUS_MAYBE_IN_LIBRARY, STATUS_NEEDS_REVIEW,
    STATUS_NOT_FOUND, STATUS_NOT_IN_LIBRARY, STATUS_PLANNED, StateRecord, StateStore,
)
from zlibfetch.strategy import SearchStrategy
from zlibfetch.textnorm import authors_overlap, norm_text
from zlibfetch.zlibcli import CommandResult, SearchRequest, Throttle, ZlibClient, ZlibCliError

LIST_TEXT = """# 待下载
## 2026.11.14新书推荐

| 英文名 | 中文名（参考） | 作者 | 来源文章 | 简介 | 备注 |
| --- | --- | --- | --- | --- | --- |
| Creative Money: New Rules | 创意金钱 | Ally Jane "AJ" Ayers | a.md | — | x |
| Possibility Sciences | 可能科学 | Terry Young、Ann Lee | a.md | — | |
| 成果思维 | 成果思维 | Someone | a.md | — | |
| AI 时代的护城河（AI-Proof Your Value） |  | Jim VandeHei | b.md | — | |
| Creative Money: New Rules | 创意金钱 | Ally Jane "AJ" Ayers | b.md | — | |
| No Author Book | 无作者 | — | b.md | — | |

## 待确认 / 未识别

| 候选书名 / 图片 | 类型 |
| --- | --- |
| IGNORED OCR TITLE | x |
"""


def make_candidate(zlib_id="1:a", name="Creative Money: New Rules", authors=("Ally Ayers",), extension="epub", size=2_000_000, language="English"):
    return Candidate(zlib_id, name, list(authors), "2026", extension, size, language)


def make_entry(title="Creative Money: New Rules", authors=("Ally Jane Ayers",), chinese="创意金钱") -> BookEntry:
    return BookEntry(title, chinese, list(authors), ["a.md"])


def write_epub(path: Path, with_mimetype: bool = True, padding: int = 20_000) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        if with_mimetype:
            archive.writestr("mimetype", "application/epub+zip")
        archive.writestr("book.xhtml", "x" * padding)
    return path


class FakeClient:
    """Stands in for ZlibClient: scripted search results by query, downloads that write a real epub."""

    def __init__(self, results=None, quota=500, download_error=None):
        self.results = results or {}
        self.queries: List[str] = []
        self.downloaded: List[str] = []
        self.quota = quota
        self.download_error = download_error

    def search(self, request: SearchRequest) -> List[Candidate]:
        self.queries.append(request.query)
        return self.results.get(request.query, [])

    def remaining_quota(self):
        return self.quota

    def download(self, zlib_id: str, target_dir: Path) -> Path:
        if self.download_error:
            raise self.download_error
        self.downloaded.append(zlib_id)
        partial = target_dir / f".partial-{zlib_id.replace(':', '_')}"
        partial.mkdir(parents=True, exist_ok=True)
        return write_epub(partial / "from zlib.epub")


class TextAndListTests(unittest.TestCase):
    def test_norm_ignores_punctuation_case_and_accents(self):
        self.assertEqual(norm_text("Start, Grow, Sell!"), norm_text("start grow sell"))
        self.assertEqual(norm_text("Jürgen"), norm_text("Jurgen"))

    def test_authors_overlap_by_surname_in_either_order(self):
        self.assertTrue(authors_overlap(['Ally Jane "AJ" Ayers'], "Ayers, Ally"))
        self.assertFalse(authors_overlap(["John Smith"], "John Doe"))

    def test_parse_dedupes_skips_ocr_section_and_untitled_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "list.md"
            path.write_text(LIST_TEXT, encoding="utf-8")
            parsed = parse_book_list(path)
        titles = [entry.english_title for entry in parsed.entries]
        self.assertEqual(titles, ["Creative Money: New Rules", "Possibility Sciences", "AI-Proof Your Value", "No Author Book"])
        self.assertEqual(parsed.skipped_without_english_title, 1)
        self.assertEqual(parsed.entries[0].sources, ["a.md", "b.md"])
        self.assertEqual(parsed.entries[1].authors, ["Terry Young", "Ann Lee"])
        self.assertEqual(parsed.entries[3].authors, [])


class LibraryMatchTests(unittest.TestCase):
    @staticmethod
    def book(book_id, title, author, subtitle="") -> LibraryBook:
        from zlibfetch.library import _library_book
        return _library_book(book_id, title, subtitle, author)

    def test_title_and_author_agree_is_confirmed(self):
        books = [self.book(1, "创意金钱 (Creative Money New Rules)", "Ally Ayers")]
        match = find_library_match(make_entry(), books)
        self.assertTrue(match.is_confirmed)

    def test_title_only_is_unconfirmed(self):
        books = [self.book(1, "创意金钱 (Creative Money)", "别人")]
        self.assertFalse(find_library_match(make_entry(), books).is_confirmed)

    def test_long_exact_title_is_confirmed_even_when_wishlist_author_is_wrong(self):
        books = [self.book(1, "集体自信 (Collective Confidence The Winning Formula)", "Andre Martin")]
        entry = make_entry("Collective Confidence: The Winning Formula", ["Arvind KC"], "")
        self.assertTrue(find_library_match(entry, books).is_confirmed)

    def test_short_exact_title_still_needs_the_author(self):
        books = [self.book(1, "思维训练 (Range)", "David Epstein")]
        self.assertFalse(find_library_match(make_entry("Range", ["Dorthe Nors"], ""), books).is_confirmed)

    def test_short_prefix_does_not_hit(self):
        books = [self.book(1, "AI原生软件交付 (AI-Native Software Delivery)", "Kai-Fu Lee")]
        self.assertIsNone(find_library_match(make_entry("AI Native: The Mandate", ["Kai-Fu Lee"], ""), books))

    def test_unrelated_book_does_not_hit(self):
        self.assertIsNone(find_library_match(make_entry(), [self.book(1, "三体", "刘慈欣")]))


class CandidateTests(unittest.TestCase):
    def test_same_title_and_author_is_high(self):
        self.assertEqual(grade_candidate(make_entry(), make_candidate()), Grade.HIGH)

    def test_candidate_without_subtitle_is_still_same_book(self):
        self.assertEqual(grade_candidate(make_entry(), make_candidate(name="Creative Money")), Grade.HIGH)

    def test_spelled_out_volume_number_matches_digit(self):
        entry = make_entry("Just One Thing, Volume Two: 40 Daily Habits for Better Health", ["Michael Mosley"], "")
        candidate = make_candidate(name="Just One Thing Volume 2: 40 Daily Habits for Better Health", authors=("Dr Michael Mosley",))
        self.assertEqual(grade_candidate(entry, candidate), Grade.HIGH)
        other_volume = make_candidate(name="Just One Thing Volume 3: 40 Daily Habits for Better Health", authors=("Dr Michael Mosley",))
        self.assertNotEqual(grade_candidate(entry, other_volume), Grade.HIGH)

    def test_reworded_main_title_with_the_same_long_subtitle_is_the_same_book(self):
        entry = make_entry("Steve Jobs: The Exile - The Untold Story of NeXT and the Remaking of an American Visionary", ["Geoffrey Cain"], "")
        exile = make_candidate(name="Steve Jobs in Exile: The Untold Story of NeXT and the Remaking of an American Visionary", authors=("Geoffrey Cain",))
        biography = make_candidate(name="Steve Jobs", authors=("Walter Isaacson",))
        self.assertEqual(grade_candidate(entry, exile), Grade.HIGH)
        self.assertNotEqual(grade_candidate(entry, biography), Grade.HIGH)

    def test_same_title_by_another_author_is_not_high(self):
        entry = make_entry("Just One Thing", ["Michael Mosley"], "")
        self.assertEqual(grade_candidate(entry, make_candidate(name="Just One Thing", authors=("Rick Hanson",))), Grade.TITLE_ONLY)

    def test_different_subtitle_is_not_same_book(self):
        self.assertNotEqual(grade_candidate(make_entry(), make_candidate(name="Creative Money: Other Thing")), Grade.HIGH)

    def test_other_author_is_title_only(self):
        self.assertEqual(grade_candidate(make_entry(), make_candidate(authors=("Zed Quux",))), Grade.TITLE_ONLY)

    def test_no_wishlist_author_never_high(self):
        self.assertEqual(grade_candidate(make_entry(authors=()), make_candidate()), Grade.TITLE_ONLY)

    def test_non_english_or_unwanted_format_is_none(self):
        self.assertEqual(grade_candidate(make_entry(), make_candidate(language="German")), Grade.NONE)
        self.assertEqual(grade_candidate(make_entry(), make_candidate(extension="djvu")), Grade.NONE)

    def test_best_format_then_largest(self):
        pdf = make_candidate("p", extension="pdf", size=9_000_000)
        small_epub = make_candidate("e1", extension="epub", size=1_000)
        big_epub = make_candidate("e2", extension="epub", size=5_000)
        self.assertEqual(pick_best([pdf, small_epub, big_epub]).zlib_id, "e2")

    def test_size_text_parses(self):
        self.assertEqual(parse_size("1.5 MB"), int(1.5 * 1024 * 1024))
        self.assertEqual(parse_size("n/a"), 0)


class StrategyTests(unittest.TestCase):
    def test_stops_at_first_round_with_confident_candidate(self):
        client = FakeClient({"Creative Money: New Rules": [make_candidate()]})
        outcome = SearchStrategy(client).find(make_entry())
        self.assertEqual(outcome.chosen.zlib_id, "1:a")
        self.assertEqual(client.queries, ["Creative Money: New Rules"])

    def test_later_round_with_author_finds_it(self):
        client = FakeClient({"Creative Money Ally Jane Ayers": [make_candidate()]})
        outcome = SearchStrategy(client).find(make_entry())
        self.assertIsNotNone(outcome.chosen)
        self.assertEqual(len(client.queries), 2)

    def test_author_only_round_filters_titles(self):
        client = FakeClient({"Ally Jane Ayers": [make_candidate("x", name="Other Book"), make_candidate("y")]})
        self.assertEqual(SearchStrategy(client).find(make_entry()).chosen.zlib_id, "y")

    def test_near_misses_go_to_review(self):
        client = FakeClient({"Creative Money: New Rules": [make_candidate(authors=("Zed Quux",))]})
        outcome = SearchStrategy(client).find(make_entry())
        self.assertIsNone(outcome.chosen)
        self.assertEqual([c.zlib_id for c in outcome.review], ["1:a"])


class FilesTests(unittest.TestCase):
    def test_validate_rejects_tiny_and_bad_files(self):
        with tempfile.TemporaryDirectory() as folder:
            tiny = Path(folder) / "a.epub"
            tiny.write_bytes(b"x")
            with self.assertRaises(InvalidDownloadError):
                validate_ebook(tiny)
            no_mimetype = write_epub(Path(folder) / "b.epub", with_mimetype=False)
            with self.assertRaises(InvalidDownloadError):
                validate_ebook(no_mimetype)
            fake_pdf = Path(folder) / "c.pdf"
            fake_pdf.write_bytes(b"x" * 20_000)
            with self.assertRaises(InvalidDownloadError):
                validate_ebook(fake_pdf)
            self.assertEqual(validate_ebook(write_epub(Path(folder) / "d.epub")), "epub")

    def test_stem_is_clean_and_capped(self):
        stem = book_file_stem(make_entry('Why: "Bad" / Name?', ["A B"]))
        self.assertNotRegex(stem, r'[:"/?]')
        long_stem = book_file_stem(make_entry("x" * 300, ["Anthony B. Bradley"]))
        self.assertLessEqual(len(long_stem), 120)
        self.assertTrue(long_stem.endswith(" - Anthony B. Bradley"))

    def test_install_moves_file_and_removes_partial_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder)
            partial = target / ".partial-1"
            partial.mkdir()
            saved = write_epub(partial / "zlib name.epub")
            final = install_download(saved, make_entry(), target)
            self.assertEqual(final.name, "Creative Money: New Rules - Ally Jane Ayers.epub".replace(":", ""))
            self.assertTrue(final.exists())
            self.assertFalse(partial.exists())


class ThrottleAndClientTests(unittest.TestCase):
    def test_throttle_sleeps_only_the_missing_gap(self):
        slept = []
        now = [100.0]
        throttle = Throttle((5.0, 5.0), sleep=slept.append, clock=lambda: now[0], pick=lambda low, high: low)
        throttle.wait()
        now[0] += 2.0
        throttle.wait()
        self.assertEqual(slept, [3.0])

    def test_failed_command_raises_with_context(self):
        client = ZlibClient(runner=lambda args, timeout: CommandResult(1, "", "boom"), search_gap=(0, 0), download_gap=(0, 0))
        client.sleep = lambda seconds: None
        with self.assertRaises(ZlibCliError) as raised:
            client.search(SearchRequest("x"))
        self.assertIn("exited 1", str(raised.exception))

    def test_transient_error_is_retried_then_succeeds(self):
        replies = [CommandResult(1, "", "EAPI search failed: Search service temporary unavailable!")] * 2 + [CommandResult(0, '{"books":[]}', "")]
        waits = []
        client = ZlibClient(runner=lambda args, timeout: replies.pop(0), search_gap=(0, 0), download_gap=(0, 0))
        client.sleep = waits.append
        self.assertEqual(client.search(SearchRequest("x")), [])
        self.assertEqual(waits, [20.0, 60.0])

    def test_permanent_error_is_not_retried(self):
        calls = []
        client = ZlibClient(runner=lambda args, timeout: calls.append(1) or CommandResult(1, "", "unknown flag"), search_gap=(0, 0), download_gap=(0, 0))
        client.sleep = lambda seconds: self.fail("must not wait")
        with self.assertRaises(ZlibCliError):
            client.search(SearchRequest("x"))
        self.assertEqual(len(calls), 1)

    def test_failed_download_leaves_no_partial_folder(self):
        client = ZlibClient(runner=lambda args, timeout: CommandResult(1, "", "HTTP 404"), search_gap=(0, 0), download_gap=(0, 0))
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ZlibCliError):
                client.download("1:a", Path(folder))
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_search_json_is_parsed(self):
        row = '{"books":[{"id":"1:a","name":"T","authors":["A B"],"year":"2026","language":"English","extension":"epub","size":"2 MB"}]}'
        client = ZlibClient(runner=lambda args, timeout: CommandResult(0, row, ""), search_gap=(0, 0), download_gap=(0, 0))
        self.assertEqual(client.search(SearchRequest("x"))[0].size_bytes, 2 * 1024 * 1024)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = StateStore(Path(self.folder.name) / "state.sqlite")
        self.addCleanup(self.store.close)
        self.download_dir = Path(self.folder.name) / "dl"
        self.download_dir.mkdir()

    def runner(self, client, options=None, library=None) -> Runner:
        deps = RunnerDeps(client, SearchStrategy(client), self.store, library or [], self.download_dir, log=lambda message: None)
        return Runner(deps, options or RunOptions(limit=100))

    def test_downloads_once_and_never_again(self):
        client = FakeClient({"Creative Money: New Rules": [make_candidate()]})
        entry = make_entry()
        self.runner(client).run([entry])
        self.assertEqual(self.store.get(entry.key).status, STATUS_DOWNLOADED)
        self.runner(client).run([entry])
        self.assertEqual(client.downloaded, ["1:a"])

    def test_dry_run_saves_nothing_and_downloads_nothing(self):
        client = FakeClient({"Creative Money: New Rules": [make_candidate()]})
        result = self.runner(client, RunOptions(limit=5, is_dry_run=True)).run([make_entry()])
        self.assertEqual(result.records[0].status, STATUS_PLANNED)
        self.assertEqual(self.store.all_records(), [])
        self.assertEqual(client.downloaded, [])

    def test_library_hit_skips_search_and_download(self):
        from zlibfetch.library import _library_book
        library = [_library_book(7, "创意金钱 (Creative Money New Rules)", "", "Ally Ayers")]
        client = FakeClient()
        entry = make_entry()
        self.runner(client, library=library).run([entry])
        self.assertEqual(self.store.get(entry.key).status, STATUS_IN_LIBRARY)
        self.assertEqual(client.queries, [])

    def test_unsure_and_missing_books_are_marked_not_downloaded(self):
        client = FakeClient({"Creative Money: New Rules": [make_candidate(authors=("Zed Quux",))]})
        review, missing = make_entry(), make_entry("Nothing Here: At All", ["Q Q"], "")
        self.runner(client).run([review, missing])
        self.assertEqual(self.store.get(review.key).status, STATUS_NEEDS_REVIEW)
        self.assertEqual(self.store.get(missing.key).status, STATUS_NOT_FOUND)
        self.assertEqual(client.downloaded, [])

    def test_not_found_is_skipped_until_asked(self):
        client = FakeClient()
        entry = make_entry()
        self.runner(client).run([entry])
        searches = len(client.queries)
        self.runner(client).run([entry])
        self.assertEqual(len(client.queries), searches)
        self.runner(client, RunOptions(limit=5, should_retry_not_found=True)).run([entry])
        self.assertGreater(len(client.queries), searches)

    def test_review_books_are_searched_again_only_when_asked(self):
        entry = make_entry()
        client = FakeClient({"Creative Money: New Rules": [make_candidate(authors=("Zed Quux",))]})
        self.runner(client).run([entry])
        self.assertEqual(self.store.get(entry.key).status, STATUS_NEEDS_REVIEW)
        client.results = {"Creative Money: New Rules": [make_candidate()]}
        self.runner(client).run([entry])
        self.assertEqual(client.downloaded, [])
        self.runner(client, RunOptions(limit=5, should_retry_review=True)).run([entry])
        self.assertEqual(self.store.get(entry.key).status, STATUS_DOWNLOADED)

    def test_refresh_upgrades_maybe_to_confirmed_when_wishlist_gains_author(self):
        from zlibfetch.library import _library_book
        library = [_library_book(9, "创意金钱 (Creative Money)", "", "Ally Ayers")]
        entry = make_entry(authors=())
        self.runner(FakeClient(), library=library).run([entry])
        self.assertEqual(self.store.get(entry.key).status, STATUS_MAYBE_IN_LIBRARY)
        entry.authors = ["Ally Jane Ayers"]
        client = FakeClient()
        self.assertEqual(self.runner(client, library=library).refresh_existing([entry]), 1)
        record = self.store.get(entry.key)
        self.assertEqual((record.status, record.authors), (STATUS_IN_LIBRARY, ["Ally Jane Ayers"]))
        self.assertEqual(client.queries, [])

    def test_review_candidate_that_becomes_confident_is_downloaded_without_searching(self):
        entry = make_entry(authors=())
        client = FakeClient({"Creative Money: New Rules": [make_candidate()]})
        self.runner(client).run([entry])
        self.assertEqual(self.store.get(entry.key).status, STATUS_NEEDS_REVIEW)
        entry.authors = ["Ally Jane Ayers"]
        searches = len(client.queries)
        self.runner(client).run([entry])
        self.assertEqual(self.store.get(entry.key).status, STATUS_DOWNLOADED)
        self.assertEqual(len(client.queries), searches)

    def test_book_ruled_out_of_library_is_searched_instead_of_matched(self):
        from zlibfetch.library import _library_book
        library = [_library_book(3, "思维训练 (Range)", "", "David Epstein")]
        entry = make_entry("Range", ["Dorthe Nors"], "")
        self.store.save(StateRecord(entry.key, entry.english_title, STATUS_NOT_IN_LIBRARY))
        client = FakeClient({"Range": [make_candidate(name="Range", authors=("Dorthe Nors",))]})
        self.runner(client, library=library).run([entry])
        self.assertEqual(self.store.get(entry.key).status, STATUS_DOWNLOADED)

    def test_refresh_does_not_turn_a_searched_book_into_maybe_on_a_title_only_hit(self):
        from zlibfetch.library import _library_book
        library = [_library_book(3, "思维训练 (Range)", "", "David Epstein")]
        entry = make_entry("Range", ["Dorthe Nors"], "")
        self.store.save(StateRecord(
            entry.key, entry.english_title, STATUS_NEEDS_REVIEW, entry.chinese_title, list(entry.authors), list(entry.sources),
            review=[make_candidate().to_dict()],
        ))
        self.assertEqual(self.runner(FakeClient(), library=library).refresh_existing([entry]), 0)
        record = self.store.get(entry.key)
        self.assertEqual((record.status, len(record.review)), (STATUS_NEEDS_REVIEW, 1))

    def test_refresh_leaves_downloaded_books_alone_but_syncs_authors(self):
        entry = make_entry()
        self.runner(FakeClient({"Creative Money: New Rules": [make_candidate()]})).run([entry])
        entry.authors = ["Ally Jane Ayers", "Co Author"]
        self.runner(FakeClient()).refresh_existing([entry])
        record = self.store.get(entry.key)
        self.assertEqual((record.status, record.authors), (STATUS_DOWNLOADED, ["Ally Jane Ayers", "Co Author"]))

    def test_failed_download_is_retried_up_to_three_times(self):
        entry = make_entry()
        client = FakeClient({"Creative Money: New Rules": [make_candidate()]}, download_error=ZlibCliError("boom"))
        for _ in range(5):
            self.runner(client, RunOptions(limit=5)).run([entry])
        record = self.store.get(entry.key)
        self.assertEqual((record.status, record.attempts), (STATUS_FAILED, 3))

    def test_three_errors_in_a_row_stop_the_run(self):
        client = FakeClient({"Creative Money: New Rules": [make_candidate()]}, download_error=ZlibCliError("boom"))
        entries = [make_entry(f"Book {n}: X", [f"Au{n}"], "") for n in range(6)]
        client.results = {e.english_title: [make_candidate(f"{n}:z", name=e.english_title, authors=(f"Au{n}",))] for n, e in enumerate(entries)}
        result = self.runner(client).run(entries)
        self.assertIn("errors in a row", result.stop_reason)

    def test_low_quota_stops_before_any_search(self):
        client = FakeClient(quota=5)
        result = self.runner(client).run([make_entry()])
        self.assertIn("downloads left", result.stop_reason)
        self.assertEqual(client.queries, [])

    def test_download_cap_ends_the_run(self):
        entries = [make_entry(f"Book {n}: X", [f"Au{n}"], "") for n in range(3)]
        client = FakeClient({e.english_title: [make_candidate(f"{n}:z", name=e.english_title, authors=(f"Au{n}",))] for n, e in enumerate(entries)})
        result = self.runner(client, RunOptions(limit=10, max_downloads=2)).run(entries)
        self.assertEqual(len(client.downloaded), 2)
        self.assertIn("cap", result.stop_reason)


if __name__ == "__main__":
    unittest.main()
