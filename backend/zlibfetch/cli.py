"""Command line: `run` processes the wishlist, `accept` downloads a candidate picked from the review report."""

import argparse
import sys
from typing import List, Optional

import config
from zlibfetch.booklist import BookEntry, parse_book_list
from zlibfetch.ingest import IngestError, count_inbox_books, load_ingest_plan, run_ingest
from zlibfetch.library import find_library_match, load_library_books
from zlibfetch.pull import PullError, pull_book_list, with_pulled_books
from zlibfetch.report import write_report
from zlibfetch.runner import DEFAULT_MAX_DOWNLOADS, RunOptions, Runner, RunnerDeps, StopRunError
from zlibfetch.settings import STATE_FILE_NAME, Settings, SettingsError, load_settings
from zlibfetch.state import StateStore
from zlibfetch.strategy import SearchStrategy
from zlibfetch.textnorm import norm_text
from zlibfetch.zlibcli import ZlibClient

DEFAULT_LIMIT = 100000
REPORT_HEADING = "zlib 下载报告"
DRY_RUN_HEADING = "zlib 下载报告（试运行，未下载、未写状态）"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Fetch wishlist books from Z-Library with the zlib CLI")
    parser.add_argument("--list", dest="book_list", help="wishlist markdown (default: book_list_path in local/config.json)")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="check the library, search zlib and download")
    run.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="most books to process in this run")
    run.add_argument("--max-downloads", type=int, default=DEFAULT_MAX_DOWNLOADS)
    run.add_argument("--dry-run", action="store_true", help="search and grade only: no download, nothing saved but the report")
    run.add_argument("--retry-not-found", action="store_true", help="search again the books zlib did not have before")
    run.add_argument("--retry-review", action="store_true", help="search again the books left in 待确认 (after a matching rule changed)")
    commands.add_parser("pull", help="fetch the wishlist from book_list_url and name the books that are new, no zlib calls")
    commands.add_parser("refresh", help="update stored records from the current wishlist and library, no zlib calls")
    commands.add_parser("ingest", help="take the inbox through stage 1, stage 2 and title translation")
    accept = commands.add_parser("accept", help="download one zlib id for one wishlist book")
    accept.add_argument("title", help="the book's English title as in the wishlist")
    accept.add_argument("zlib_id", help="id:hash from the review report")
    return parser


def _make_runner(settings: Settings, store: StateStore, options: RunOptions) -> Runner:
    client = ZlibClient()
    settings.download_dir.mkdir(parents=True, exist_ok=True)
    deps = RunnerDeps(client, SearchStrategy(client), store, load_library_books(settings.library_db_path), settings.download_dir)
    return Runner(deps, options)


def _run_command(args: argparse.Namespace, settings: Settings, entries: List[BookEntry]) -> int:
    options = RunOptions(args.limit, args.max_downloads, args.dry_run, args.retry_not_found, args.retry_review)
    store = StateStore(settings.state_path)
    try:
        result = _make_runner(settings, store, options).run(entries)
        if args.dry_run:
            write_report(result.records, settings.dry_run_report_path, DRY_RUN_HEADING)
            print(f"report: {settings.dry_run_report_path}")
        else:
            write_report(store.all_records(), settings.report_path, REPORT_HEADING)
            print(f"report: {settings.report_path}")
    finally:
        store.close()
    waiting = count_inbox_books(settings.download_dir)
    if waiting:
        print(f"{waiting} books wait in the inbox: run `zlib_fetch.py ingest` (through `zsh -ic`) to take them through stage 1, stage 2 and title translation")
    return 1 if result.stop_reason else 0


def _refresh_command(args: argparse.Namespace, settings: Settings, entries: List[BookEntry]) -> int:
    store = StateStore(settings.state_path)
    try:
        changed = _make_runner(settings, store, RunOptions(limit=0)).refresh_existing(entries)
        write_report(store.all_records(), settings.report_path, REPORT_HEADING)
    finally:
        store.close()
    print(f"{changed} records updated; report: {settings.report_path}")
    return 0


def _accept_command(args: argparse.Namespace, settings: Settings, entries: List[BookEntry]) -> int:
    matches = [entry for entry in entries if entry.key == norm_text(args.title)]
    if not matches:
        print(f"no wishlist book titled {args.title!r}", file=sys.stderr)
        return 2
    store = StateStore(settings.state_path)
    try:
        record = _make_runner(settings, store, RunOptions(limit=1)).accept(matches[0], args.zlib_id)
        write_report(store.all_records(), settings.report_path, REPORT_HEADING)
    finally:
        store.close()
    print(f"{record.status}: {record.file_path or record.note}")
    return 0 if record.file_path else 1


def _pull_command() -> int:
    parsed = pull_book_list()
    store = StateStore(config.DATA_DIR / STATE_FILE_NAME)
    try:
        unseen = [entry for entry in parsed.entries if store.get(entry.key) is None]
    finally:
        store.close()
    library_books = load_library_books(config.DB_PATH)
    new_books = [entry for entry in unseen if find_library_match(entry, library_books) is None]
    print(f"{len(parsed.entries)} books pulled, {len(new_books)} new")
    for entry in new_books:
        print(f"  {entry.english_title} / {entry.chinese_title}")
    return 0


def _ingest_command() -> int:
    waiting = run_ingest(load_ingest_plan())
    print(f"ingest finished ({waiting} books were in the inbox)")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "ingest":
            return _ingest_command()
        if args.command == "pull":
            return _pull_command()
        settings = load_settings(args.book_list)
        parsed = parse_book_list(settings.book_list_path)
        entries = parsed.entries if args.book_list else with_pulled_books(parsed.entries)
        print(f"{len(entries)} books in the wishlist ({parsed.skipped_without_english_title} rows without an English title skipped)")
        handler = {"run": _run_command, "refresh": _refresh_command, "accept": _accept_command}[args.command]
        return handler(args, settings, entries)
    except (SettingsError, PullError, StopRunError, IngestError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
