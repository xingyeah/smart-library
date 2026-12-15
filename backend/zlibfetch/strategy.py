"""The search rounds for one wishlist book, stopping at the first confident candidate."""

from dataclasses import dataclass, field
from typing import List, Optional

from zlibfetch.booklist import BookEntry
from zlibfetch.candidates import Candidate, Grade, grade_candidate, pick_best, rank_for_review
from zlibfetch.zlibcli import SEARCH_PAGE_SIZE, SearchRequest, ZlibClient

MAX_REVIEW_CANDIDATES = 3
MAX_AUTHORS_SEARCHED = 2
MAX_AUTHOR_PAGES = 2


@dataclass
class SearchOutcome:
    """`chosen` is set only for a confident match; `review` holds near-misses for a person to judge."""

    chosen: Optional[Candidate] = None
    review: List[Candidate] = field(default_factory=list)


class SearchStrategy:
    def __init__(self, client: ZlibClient):
        self._client = client

    def find(self, entry: BookEntry) -> SearchOutcome:
        """Rounds: full title; main title plus author; the author alone with the titles filtered afterwards."""
        pool: List[Candidate] = []
        for request in self._title_requests(entry):
            results = self._client.search(request)
            pool.extend(results)
            chosen = self._confident_pick(entry, results)
            if chosen:
                return SearchOutcome(chosen=chosen)
        for author in entry.authors[:MAX_AUTHORS_SEARCHED]:
            results = self._search_author_pages(author)
            pool.extend(results)
            chosen = self._confident_pick(entry, results)
            if chosen:
                return SearchOutcome(chosen=chosen)
        return SearchOutcome(review=rank_for_review(entry, pool, MAX_REVIEW_CANDIDATES))

    @staticmethod
    def _title_requests(entry: BookEntry) -> List[SearchRequest]:
        requests = [SearchRequest(entry.english_title)]
        if entry.authors:
            main_title = entry.english_title.split(":", maxsplit=1)[0].strip()
            requests.append(SearchRequest(f"{main_title} {entry.authors[0]}"))
        return requests

    def _search_author_pages(self, author: str) -> List[Candidate]:
        collected: List[Candidate] = []
        for page in range(1, MAX_AUTHOR_PAGES + 1):
            results = self._client.search(SearchRequest(author, page))
            collected.extend(results)
            if len(results) < SEARCH_PAGE_SIZE:
                break
        return collected

    @staticmethod
    def _confident_pick(entry: BookEntry, results: List[Candidate]) -> Optional[Candidate]:
        return pick_best([candidate for candidate in results if grade_candidate(entry, candidate) == Grade.HIGH])
