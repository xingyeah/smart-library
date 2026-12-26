"""The wishlist another computer publishes over HTTP, kept next to the local one so nothing written here is replaced."""

import base64
import http.client
import os
import urllib.request
from pathlib import Path
from typing import List

import config
from zlibfetch.booklist import BookEntry, ParsedBookList, merge_entries, parse_book_list
from zlibfetch.settings import SettingsError

BOOK_LIST_URL_KEY = "book_list_url"
PASSWORD_ENV = "BOOK_LIST_PASSWORD"
PULLED_LIST_FILE_NAME = "pulled_book_list.md"
PULL_TIMEOUT_SECONDS = 20


class PullError(RuntimeError):
    """The other computer's list could not be used; the last pulled one is still in place."""


def _pulled_list_path() -> Path:
    return config.DATA_DIR / PULLED_LIST_FILE_NAME


def book_list_url() -> str:
    """The configured address, or '' when this machine pulls no list."""
    return str(config.load_runtime_config(config.CONFIG_PATH).get(BOOK_LIST_URL_KEY) or "").strip()


def _download(url: str) -> bytes:
    request = urllib.request.Request(url)
    password = os.environ.get(PASSWORD_ENV)
    if password:
        credentials = base64.b64encode(f"library:{password}".encode("utf-8")).decode("ascii")
        request.add_header("Authorization", f"Basic {credentials}")
    # The list comes from the home network: a system proxy could not reach it and would see the password
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=PULL_TIMEOUT_SECONDS) as reply:
            return reply.read()
    except (OSError, http.client.HTTPException) as exc:
        raise PullError(f"could not fetch {url}: {exc}") from exc


def pull_book_list() -> ParsedBookList:
    """Replace the last pulled list with the current one.

    Raises SettingsError without a usable address, PullError when the list cannot be fetched or holds no books.
    """
    url = book_list_url()
    if not url.startswith(("http://", "https://")):
        raise SettingsError(f"set {BOOK_LIST_URL_KEY!r} to an http address in {config.CONFIG_PATH}")
    target = _pulled_list_path()
    fresh = target.with_suffix(".tmp")
    fresh.write_bytes(_download(url))
    try:
        parsed = parse_book_list(fresh)
        if not parsed.entries:
            raise PullError(f"no books in {url}")
        fresh.replace(target)
    except UnicodeDecodeError as exc:
        raise PullError(f"{url} is not a text file: {exc}") from exc
    finally:
        fresh.unlink(missing_ok=True)
    return parsed


def with_pulled_books(entries: List[BookEntry]) -> List[BookEntry]:
    """`entries` and the books of the last pulled list, each book once."""
    path = _pulled_list_path()
    return merge_entries([*entries, *parse_book_list(path).entries]) if path.is_file() else entries
