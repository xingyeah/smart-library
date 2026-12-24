"""
Replace bad imported synopses with ones written from the book's own text.

Thousands of imported synopses are stock phrases with the title dropped in ("紧扣日常生活与心智成长实践，…分享关于X的
心得感悟"), others are raw text such as a copyright page. Search reads the synopsis, so such a book is hard to find by
what it is about.

Bad means: empty, raw or foreign-language text instead of a Chinese synopsis, or built from wording that many
different books share. Hand-written synopses and titles are never changed. Books without readable text (scans, DjVu)
and books DeepSeek's content filter refuses are left as they are.

Usage:
  .venv/bin/python backend/rewrite_template_summaries.py                    # count the books, change nothing
  .venv/bin/python backend/rewrite_template_summaries.py --run --max-cny 40

Stop it with Ctrl-C and run the same command again to go on: finished books are skipped, and --max-cny counts what
earlier runs spent too. The database is backed up before the first run.
"""

import argparse
import json
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Set

sys.path.insert(0, str(Path(__file__).resolve().parent))

import book_enrichment_service as bes  # noqa: E402
import deepseek_client as ds  # noqa: E402
from auto_summary_refresher import MIN_VALID_SUMMARY_CHARS, is_summary_valid_chinese  # noqa: E402
from build_bge_index import sync_bge_m3_index  # noqa: E402
from catalog_sync import sync_accurate_summaries_to_catalog  # noqa: E402
from config import DATA_DIR  # noqa: E402
from database import backup_database, get_conn  # noqa: E402

FEATURE = "bulk_refresh"
# Fixed at the first run: as filler disappears its phrases stop looking common, and a later count would miss books
CANDIDATES_PATH = DATA_DIR / "bad_summary_books.json"
# The list of an earlier, finished round: what it left behind can't be read or was refused, so it is not tried again
FINISHED_ROUND_PATH = DATA_DIR / "template_summary_books.json"
IMPORTED_SOURCES = ("xlsx_curated", "l2_cleaned")
STOCK_RUN_CHARS = 8  # shorter runs ("价值投资") are shared by honest synopses too
MIN_BOOKS_SHARING = 15
MIN_STOCK_SHARE = 0.2  # below this, honest synopses of one book series start to appear
ESTIMATED_CNY_PER_BOOK = 0.007
CHUNK_SIZE = 200  # vectors are saved after every chunk, so a stop loses at most one chunk of them
WORKERS = 8
ATTEMPTS = 3
MAX_FAILED_SHARE = 0.5


def _is_raw_text(summary: str) -> bool:
    """Empty, or not a Chinese synopsis. A short Chinese one is fine: the shared check calls it invalid for its length."""
    return not summary.strip() or (len(summary) >= MIN_VALID_SUMMARY_CHARS and not is_summary_valid_chinese(summary))


def _runs(summary: str) -> List[str]:
    return [summary[start:start + STOCK_RUN_CHARS] for start in range(len(summary) - STOCK_RUN_CHARS + 1)]


def _stock_share(summary: str, books_using: Counter) -> float:
    """How much of the synopsis is wording that many other books use too, from 0 to 1."""
    stock_positions: Set[int] = set()
    for start, run in enumerate(_runs(summary)):
        if books_using[run] >= MIN_BOOKS_SHARING:
            stock_positions.update(range(start, start + STOCK_RUN_CHARS))
    return len(stock_positions) / len(summary)


def find_bad_summaries(summaries: Dict[int, str]) -> List[int]:
    """Ids of the books whose synopsis is raw text or built from wording that many other books share."""
    synopses = {book_id: summary for book_id, summary in summaries.items() if not _is_raw_text(summary)}
    books_using = Counter(run for summary in synopses.values() for run in set(_runs(summary)))
    return [
        book_id for book_id in summaries
        if book_id not in synopses or _stock_share(synopses[book_id], books_using) >= MIN_STOCK_SHARE
    ]


def _imported_summaries() -> Dict[int, str]:
    conn = get_conn()
    try:
        marks = ",".join("?" for _ in IMPORTED_SOURCES)
        rows = conn.execute(
            f"SELECT id, summary FROM books WHERE is_deleted = 0 AND summary_source IN ({marks}) ORDER BY id",
            IMPORTED_SOURCES,
        ).fetchall()
        return {int(row["id"]): row["summary"] or "" for row in rows}
    finally:
        conn.close()


def _spent_cny() -> float:
    conn = get_conn()
    try:
        return float(conn.execute("SELECT SUM(cost) FROM ai_usage WHERE feature = ?", (FEATURE,)).fetchone()[0] or 0.0)
    finally:
        conn.close()


def _load_ids(path: Path) -> Set[int]:
    return set(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else set()


def pending_books() -> List[int]:
    """The candidates of the first run (or of a fresh count) that still have their imported synopsis."""
    imported = _imported_summaries()
    if CANDIDATES_PATH.exists():
        candidates = _load_ids(CANDIDATES_PATH)
        return [book_id for book_id in imported if book_id in candidates]
    finished = _load_ids(FINISHED_ROUND_PATH)
    return [book_id for book_id in find_bad_summaries(imported) if book_id not in finished]


def rewrite_one(book_id: int) -> str:
    """'done', 'unreadable', 'unopenable', 'refused', 'skipped' or 'failed: …' for one book."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            bes.rewrite_book_metadata(book_id, FEATURE)
            return "done"
        except bes.NoReadableTextError:
            return "unreadable"
        except bes.BookFileUnavailableError:
            return "unopenable"
        except bes.ModelRefusedError:
            return "refused"
        except (bes.SummaryProtectedError, bes.BookNotFoundError):
            return "skipped"
        except Exception as error:  # a bad model reply or a network drop: worth another try
            if attempt == ATTEMPTS:
                return f"failed: {type(error).__name__}: {str(error)[:120]}"
            time.sleep(attempt)
    raise AssertionError("unreachable")


def _run_chunk(chunk: List[int]) -> Counter:
    executor = ThreadPoolExecutor(max_workers=WORKERS)
    try:
        outcomes = list(zip(chunk, executor.map(rewrite_one, chunk)))
    finally:
        executor.shutdown(wait=True, cancel_futures=True)
    for book_id, outcome in outcomes:
        if outcome.startswith("failed"):
            print(f"  book {book_id} {outcome}", flush=True)
    return Counter(outcome.split(":")[0] for _, outcome in outcomes)


def run(book_ids: List[int], max_cny: float) -> Counter:
    """Rewrite `book_ids` chunk by chunk until they are done, the money is spent, or most calls fail."""
    totals: Counter = Counter()
    for start in range(0, len(book_ids), CHUNK_SIZE):
        if _spent_cny() >= max_cny:
            print(f"已花 ¥{_spent_cny():.2f}，到达上限 ¥{max_cny:.0f}，停止", flush=True)
            break
        chunk = book_ids[start:start + CHUNK_SIZE]
        outcome = _run_chunk(chunk)
        totals += outcome
        if outcome["done"]:
            sync_bge_m3_index()
        print(f"[{start + len(chunk)}/{len(book_ids)}] {dict(totals)}，累计 ¥{_spent_cny():.2f}", flush=True)
        if outcome["unopenable"] > MAX_FAILED_SHARE * len(chunk):
            print("大多数书的文件打不开，停止。检查书盘有没有接上、终端有没有访问外置硬盘的权限（完全磁盘访问权限）", flush=True)
            break
        if outcome["failed"] > MAX_FAILED_SHARE * len(chunk):
            print("失败太多，停止。检查网络和 DeepSeek 密钥后再运行同一条命令", flush=True)
            break
    return totals


def _parse_args() -> Any:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run", action="store_true", help="rewrite the synopses (costs money); default: only count")
    parser.add_argument("--max-cny", type=float, default=40.0, help="stop once all runs together have spent this much")
    parser.add_argument("--limit", type=int, default=0, help="rewrite at most this many books in this run")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    book_ids = pending_books()
    print(f"有问题的简介还有 {len(book_ids)} 本，最多约 ¥{len(book_ids) * ESTIMATED_CNY_PER_BOOK:.0f}（读不到正文的不花钱），已花 ¥{_spent_cny():.2f}")
    if not args.run or not book_ids:
        return
    if not ds.api_key():
        sys.exit("ERROR: 没有 DEEPSEEK_API_KEY，什么都没改")
    if not CANDIDATES_PATH.exists():  # first run only: backing up on every restart would push out the older backups
        print(f"备份：{backup_database()}", flush=True)
        CANDIDATES_PATH.write_text(json.dumps(book_ids), encoding="utf-8")
    try:
        totals = run(book_ids[:args.limit] if args.limit else book_ids, args.max_cny)
    except KeyboardInterrupt:
        sys.exit("\n已中断。再运行同一条命令会接着做，没写进搜索的几本到时会补上")
    sync_accurate_summaries_to_catalog()
    print(f"完成：{dict(totals)}，累计 ¥{_spent_cny():.2f}")


if __name__ == "__main__":
    main()
