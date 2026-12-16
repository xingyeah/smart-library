"""The `zlib` command line tool as a throttled Python object: search, download, quota."""

import json
import random
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional

from zlibfetch.candidates import ENGLISH, FORMAT_PRIORITY, Candidate, candidate_from_search_row

ZLIB_EXECUTABLE = "zlib"
SEARCH_TIMEOUT_SECONDS = 90
DOWNLOAD_TIMEOUT_SECONDS = 900
PROFILE_TIMEOUT_SECONDS = 30
SEARCH_PAGE_SIZE = 50
SEARCH_GAP_SECONDS = (3.0, 6.0)
DOWNLOAD_GAP_SECONDS = (15.0, 30.0)
PARTIAL_DIR_PREFIX = ".partial-"
MAX_ERROR_CHARS = 300
# zlib answers "temporarily unavailable" or 5xx in bursts; waiting a little usually clears it
RETRY_WAITS_SECONDS = (20.0, 60.0)
TRANSIENT_ERROR_MARKERS = ("temporary unavailable", "HTTP status 5", "timed out")


class ZlibCliError(RuntimeError):
    """The zlib command failed or printed something unreadable; the message names the command and its exit code."""


@dataclass
class CommandResult:
    exit_code: int
    stdout: str
    stderr: str


CommandRunner = Callable[[List[str], int], CommandResult]


def run_command(arguments: List[str], timeout_seconds: int) -> CommandResult:
    try:
        completed = subprocess.run(arguments, capture_output=True, text=True, timeout=timeout_seconds, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ZlibCliError(f"{' '.join(arguments[:3])} could not run: {exc}") from exc
    return CommandResult(completed.returncode, completed.stdout, completed.stderr)


@dataclass
class Throttle:
    """Keeps a random gap between two calls; the clock, sleep and random source are injectable for tests."""

    gap_seconds: tuple
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    pick: Callable[[float, float], float] = random.uniform
    _last_call: Optional[float] = field(default=None, init=False)

    def wait(self) -> None:
        if self._last_call is not None:
            remaining = self.pick(*self.gap_seconds) - (self.clock() - self._last_call)
            if remaining > 0:
                self.sleep(remaining)
        self._last_call = self.clock()


@dataclass
class SearchRequest:
    query: str
    page: int = 1


class ZlibClient:
    retry_waits_seconds = RETRY_WAITS_SECONDS
    search_timeout_seconds = SEARCH_TIMEOUT_SECONDS
    sleep = staticmethod(time.sleep)

    def __init__(self, runner: CommandRunner = run_command, search_gap=SEARCH_GAP_SECONDS, download_gap=DOWNLOAD_GAP_SECONDS):
        self._run = runner
        self._search_throttle = Throttle(search_gap)
        self._download_throttle = Throttle(download_gap)

    def _checked(self, arguments: List[str], timeout_seconds: int) -> CommandResult:
        """Runs one zlib command, retrying transient server errors after the waits in `retry_waits_seconds`."""
        for wait in (*self.retry_waits_seconds, None):
            result = self._run([ZLIB_EXECUTABLE, *arguments], timeout_seconds)
            if result.exit_code == 0:
                return result
            detail = (result.stderr or result.stdout).strip()
            if wait is None or not any(marker in detail for marker in TRANSIENT_ERROR_MARKERS):
                raise ZlibCliError(f"zlib {arguments[0]} exited {result.exit_code}: {detail[:MAX_ERROR_CHARS]}")
            self.sleep(wait)
        raise AssertionError("unreachable: the last wait is None")

    def search(self, request: SearchRequest) -> List[Candidate]:
        """English books in a format we accept. Raises ZlibCliError on a failed or unreadable search."""
        arguments = ["search", request.query.lstrip("-"), "--json", "-n", str(SEARCH_PAGE_SIZE), "-p", str(request.page)]
        arguments += ["--language", ENGLISH]
        for extension in FORMAT_PRIORITY:
            arguments += ["--ext", extension]
        self._search_throttle.wait()
        payload = self._parse_json(self._checked(arguments, int(self.search_timeout_seconds)).stdout, "search")
        return [candidate_from_search_row(row) for row in payload.get("books") or []]

    def remaining_quota(self) -> Optional[int]:
        """Downloads left today, or None when zlib does not report it."""
        payload = self._parse_json(self._checked(["profile", "--json"], PROFILE_TIMEOUT_SECONDS).stdout, "profile")
        if not payload.get("quota_known"):
            return None
        return int(payload.get("daily_remaining", 0))

    def download(self, zlib_id: str, target_dir: Path) -> Path:
        """Downloads into a private partial folder inside `target_dir` and returns the file inside it."""
        partial_dir = target_dir / f"{PARTIAL_DIR_PREFIX}{zlib_id.replace(':', '_')}"
        shutil.rmtree(partial_dir, ignore_errors=True)
        partial_dir.mkdir(parents=True, exist_ok=True)
        self._download_throttle.wait()
        try:
            self._checked(["download", zlib_id, "-d", str(partial_dir)], DOWNLOAD_TIMEOUT_SECONDS)
            saved = sorted(partial_dir.iterdir(), key=lambda path: path.stat().st_size, reverse=True)
            if not saved:
                raise ZlibCliError(f"zlib download {zlib_id} saved no file")
        except ZlibCliError:
            shutil.rmtree(partial_dir, ignore_errors=True)
            raise
        return saved[0]

    @staticmethod
    def _parse_json(text: str, command: str) -> dict:
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ZlibCliError(f"zlib {command} printed invalid JSON: {text[:MAX_ERROR_CHARS]!r}") from exc
        if not isinstance(payload, dict):
            raise ZlibCliError(f"zlib {command} printed unexpected JSON: {text[:MAX_ERROR_CHARS]!r}")
        return payload
