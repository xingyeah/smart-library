"""One run over the wishlist: library check, search, download, with rate limits, a circuit breaker and saved state."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional

from zlibfetch.booklist import BookEntry
from zlibfetch.candidates import Candidate, Grade, grade_candidate, pick_best
from zlibfetch.files import InvalidDownloadError, install_download
from zlibfetch.library import LibraryBook, find_library_match
from zlibfetch.state import (
    STATUS_DOWNLOADED, STATUS_FAILED, STATUS_IN_LIBRARY, STATUS_MAYBE_IN_LIBRARY, STATUS_NEEDS_REVIEW,
    STATUS_NOT_FOUND, STATUS_NOT_IN_LIBRARY, STATUS_PLANNED, StateRecord, StateStore,
)
from zlibfetch.strategy import SearchOutcome, SearchStrategy
from zlibfetch.zlibcli import ZlibCliError, ZlibClient

MAX_CONSECUTIVE_ERRORS = 3
MAX_DOWNLOAD_ATTEMPTS = 3
MIN_QUOTA_RESERVE = 20
QUOTA_RECHECK_EVERY = 20
DEFAULT_MAX_DOWNLOADS = 100
# Records whose library answer can change when the wishlist gains an author or the library gains a book
LIBRARY_RECHECK_STATUSES = (STATUS_MAYBE_IN_LIBRARY, STATUS_NEEDS_REVIEW, STATUS_NOT_FOUND)


class StopRunError(RuntimeError):
    """The run must end now (quota, download cap, repeated errors); the message says why."""


@dataclass
class RunOptions:
    limit: int
    max_downloads: int = DEFAULT_MAX_DOWNLOADS
    is_dry_run: bool = False
    should_retry_not_found: bool = False
    should_retry_review: bool = False


@dataclass
class RunnerDeps:
    client: ZlibClient
    strategy: SearchStrategy
    store: StateStore
    library_books: List[LibraryBook]
    download_dir: Path
    log: Callable[[str], None] = print


@dataclass
class RunResult:
    """Records produced by this run (a dry run stores none, so the report is built from these) and why it ended."""

    records: List[StateRecord] = field(default_factory=list)
    stop_reason: str = ""


def _new_record(entry: BookEntry, status: str) -> StateRecord:
    return StateRecord(entry.key, entry.english_title, status, entry.chinese_title, list(entry.authors), list(entry.sources))


class ErrorBreaker:
    """Counts failures of one kind in a row; a success of that kind starts the count over."""

    def __init__(self, log: Callable[[str], None]):
        self._log = log
        self._in_a_row = 0

    def succeeded(self) -> None:
        self._in_a_row = 0

    def failed(self, message: str) -> None:
        self._in_a_row += 1
        self._log(f"error ({self._in_a_row}/{MAX_CONSECUTIVE_ERRORS}): {message}")
        if self._in_a_row >= MAX_CONSECUTIVE_ERRORS:
            raise StopRunError(f"{MAX_CONSECUTIVE_ERRORS} errors in a row, last: {message}")


class Runner:
    def __init__(self, deps: RunnerDeps, options: RunOptions):
        self._deps = deps
        self._options = options
        self._downloads_done = 0
        # Searches and downloads are counted apart: a good search between two failed downloads must not hide a blocked account
        self._search_breaker = ErrorBreaker(deps.log)
        self._download_breaker = ErrorBreaker(deps.log)

    def run(self, entries: List[BookEntry]) -> RunResult:
        result = RunResult()
        if not self._options.is_dry_run:
            self._deps.log(f"{self.refresh_existing(entries)} stored records updated from the current wishlist and library")
        due = [entry for entry in entries if self._is_due(entry)][: self._options.limit]
        self._deps.log(f"{len(due)} books to process (dry run: {self._options.is_dry_run})")
        try:
            if not self._options.is_dry_run:
                self._check_quota()
            for index, entry in enumerate(due, start=1):
                record = self._process(entry)
                if record is not None:
                    result.records.append(record)
                    self._deps.log(f"[{index}/{len(due)}] {record.status}: {entry.english_title}")
        except StopRunError as stop:
            result.stop_reason = str(stop)
            self._deps.log(f"stopped: {stop}")
        return result

    def refresh_existing(self, entries: List[BookEntry]) -> int:
        """Brings stored records in line with the current wishlist and library, without touching zlib. Returns how many changed."""
        changed = 0
        for entry in entries:
            record = self._deps.store.get(entry.key)
            if record is not None and self._refresh_record(record, entry):
                self._deps.store.save(record)
                changed += 1
        return changed

    def _refresh_record(self, record: StateRecord, entry: BookEntry) -> bool:
        is_changed = self._sync_entry_fields(record, entry)
        if record.status in LIBRARY_RECHECK_STATUSES:
            is_changed = self._recheck_library(record, entry) or is_changed
        return is_changed

    @staticmethod
    def _sync_entry_fields(record: StateRecord, entry: BookEntry) -> bool:
        current = (entry.chinese_title, entry.authors, entry.sources)
        if (record.chinese_title, record.authors, record.sources) == current:
            return False
        record.chinese_title, record.authors, record.sources = entry.chinese_title, list(entry.authors), list(entry.sources)
        return True

    def _recheck_library(self, record: StateRecord, entry: BookEntry) -> bool:
        match = find_library_match(entry, self._deps.library_books)
        # A title-only hit must not pull a searched book back from zlib: a person may have ruled that library book out
        if match is None or (not match.is_confirmed and record.status != STATUS_MAYBE_IN_LIBRARY):
            return False
        status = STATUS_IN_LIBRARY if match.is_confirmed else STATUS_MAYBE_IN_LIBRARY
        library_book = f"#{match.book_id} {match.title}"
        if (record.status, record.library_book) == (status, library_book):
            return False
        record.status, record.library_book, record.review = status, library_book, []
        return True

    def accept(self, entry: BookEntry, zlib_id: str) -> StateRecord:
        """Downloads a candidate a person picked from the review report. Raises StopRunError on a failed quota check."""
        self._check_quota()
        base = self._deps.store.get(entry.key) or _new_record(entry, STATUS_FAILED)
        return self._download(base, Candidate(zlib_id, "", [], "", "", 0))

    def _is_due(self, entry: BookEntry) -> bool:
        existing = self._deps.store.get(entry.key)
        if existing is None:
            return True
        if existing.status == STATUS_NOT_IN_LIBRARY:
            return True
        if existing.status == STATUS_FAILED:
            return existing.attempts < MAX_DOWNLOAD_ATTEMPTS
        if existing.status == STATUS_NEEDS_REVIEW:
            return self._options.should_retry_review or self._confident_stored_candidate(entry, existing) is not None
        return existing.status == STATUS_NOT_FOUND and self._options.should_retry_not_found

    def _process(self, entry: BookEntry) -> Optional[StateRecord]:
        existing = self._deps.store.get(entry.key)
        is_ruled_out = existing is not None and existing.status == STATUS_NOT_IN_LIBRARY
        match = None if is_ruled_out else find_library_match(entry, self._deps.library_books)
        if match is not None:
            status = STATUS_IN_LIBRARY if match.is_confirmed else STATUS_MAYBE_IN_LIBRARY
            record = _new_record(entry, status)
            record.library_book = f"#{match.book_id} {match.title}"
            return self._keep(record)
        if existing and existing.status == STATUS_FAILED and existing.chosen:
            return self._download(existing, Candidate.from_dict(existing.chosen))
        if existing and existing.status == STATUS_NEEDS_REVIEW:
            stored = self._confident_stored_candidate(entry, existing)
            if stored is not None:
                return self._download_or_plan(existing, stored)
        outcome = self._search(entry)
        if outcome is None:
            return None
        return self._record_for_outcome(entry, outcome)

    def _search(self, entry: BookEntry) -> Optional[SearchOutcome]:
        """None when the search failed: the book stays unprocessed and is tried again next run."""
        try:
            outcome = self._deps.strategy.find(entry)
        except ZlibCliError as exc:
            self._search_breaker.failed(f"search for {entry.english_title!r}: {exc}")
            return None
        self._search_breaker.succeeded()
        return outcome

    def _record_for_outcome(self, entry: BookEntry, outcome: SearchOutcome) -> StateRecord:
        if outcome.chosen is None:
            status = STATUS_NEEDS_REVIEW if outcome.review else STATUS_NOT_FOUND
            record = _new_record(entry, status)
            record.review = [candidate.to_dict() for candidate in outcome.review]
            return self._keep(record)
        return self._download_or_plan(_new_record(entry, STATUS_PLANNED), outcome.chosen)

    def _download_or_plan(self, record: StateRecord, candidate: Candidate) -> StateRecord:
        record.chosen = candidate.to_dict()
        if self._options.is_dry_run:
            record.status = STATUS_PLANNED
            return record
        return self._download(record, candidate)

    @staticmethod
    def _confident_stored_candidate(entry: BookEntry, record: StateRecord) -> Optional[Candidate]:
        """A review candidate that the current wishlist row and grading rules now accept (the row gained an author, say)."""
        candidates = [Candidate.from_dict(raw) for raw in record.review]
        return pick_best([candidate for candidate in candidates if grade_candidate(entry, candidate) == Grade.HIGH])

    def _download(self, record: StateRecord, candidate: Candidate) -> StateRecord:
        self._guard_download_budget()
        self._downloads_done += 1
        record.chosen = record.chosen or candidate.to_dict()
        try:
            saved = self._deps.client.download(candidate.zlib_id, self._deps.download_dir)
            entry = BookEntry(record.english_title, record.chinese_title, record.authors, record.sources)
            record.file_path = str(install_download(saved, entry, self._deps.download_dir))
            record.status = STATUS_DOWNLOADED
            self._download_breaker.succeeded()
        except (ZlibCliError, InvalidDownloadError) as exc:
            record.status = STATUS_FAILED
            record.attempts += 1
            record.note = str(exc)[:300]
            self._keep(record)
            if isinstance(exc, ZlibCliError):
                self._download_breaker.failed(f"download {candidate.zlib_id}: {exc}")
        return self._keep(record)

    def _keep(self, record: StateRecord) -> StateRecord:
        if not self._options.is_dry_run:
            self._deps.store.save(record)
        return record

    def _guard_download_budget(self) -> None:
        if self._downloads_done >= self._options.max_downloads:
            raise StopRunError(f"download cap of {self._options.max_downloads} reached")
        if self._downloads_done and self._downloads_done % QUOTA_RECHECK_EVERY == 0:
            self._check_quota()

    def _check_quota(self) -> None:
        try:
            remaining = self._deps.client.remaining_quota()
        except ZlibCliError as exc:
            raise StopRunError(f"cannot read the download quota: {exc}") from exc
        if remaining is not None and remaining < MIN_QUOTA_RESERVE:
            raise StopRunError(f"only {remaining} downloads left today (reserve {MIN_QUOTA_RESERVE})")
