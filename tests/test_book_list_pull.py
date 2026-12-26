"""zlibfetch.pull: the wishlist of another computer is fetched over HTTP and searched together with the local one."""

import base64
import io
import os
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import config  # noqa: E402
from http_api import background  # noqa: E402
from zlibfetch import cli, pull  # noqa: E402
from zlibfetch.booklist import BookEntry  # noqa: E402
from zlibfetch.library import _library_book  # noqa: E402

HEADER = "| 英文名 | 中文名（参考） | 作者 | 来源文章 | 简介 | 备注 |\n| --- | --- | --- | --- | --- | --- |\n"
LIST_TEXT = HEADER + "| Alive in the Age of AI | 生而为人 | Mo Gawdat | a.md | — | |\n| Known Already Book | 已有 | Ann Lee | a.md | — | |\n"
PASSWORD = "secret"


class _ListServer(BaseHTTPRequestHandler):
    body = LIST_TEXT.encode("utf-8")

    def do_GET(self):
        wanted = "Basic " + base64.b64encode(f"library:{PASSWORD}".encode()).decode()
        self.send_response(200 if self.headers.get("Authorization") == wanted else 401)
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args):
        pass


class BookListPullTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data_dir = Path(folder.name)
        self.pulled = self.data_dir / pull.PULLED_LIST_FILE_NAME
        server = HTTPServer(("127.0.0.1", 0), _ListServer)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.settings = {pull.BOOK_LIST_URL_KEY: f"http://127.0.0.1:{server.server_port}/book-list.md"}
        for patch in (
            mock.patch.object(config, "DATA_DIR", self.data_dir),
            mock.patch.object(config, "load_runtime_config", side_effect=lambda _path: self.settings),
            mock.patch.dict(os.environ, {pull.PASSWORD_ENV: PASSWORD}),
            mock.patch.object(_ListServer, "body", _ListServer.body),
            mock.patch.object(background, "_next_book_list_pull", 0.0),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_list_is_stored_and_its_books_join_the_local_ones(self):
        self.assertEqual(len(pull.pull_book_list().entries), 2)
        local = [BookEntry("Alive in the Age of AI", "", [], ["local.md"]), BookEntry("Only Here", "", [])]
        merged = {entry.english_title: entry for entry in pull.with_pulled_books(local)}
        self.assertEqual(set(merged), {"Alive in the Age of AI", "Only Here", "Known Already Book"})
        self.assertEqual(merged["Alive in the Age of AI"].authors, ["Mo Gawdat"])

    def test_a_failed_pull_keeps_the_last_list(self):
        pull.pull_book_list()
        with mock.patch.dict(os.environ, {pull.PASSWORD_ENV: "wrong"}), self.assertRaisesRegex(pull.PullError, "401"):
            pull.pull_book_list()
        for useless in (b"<html>maintenance</html>", b"\xff\xfe"):
            _ListServer.body = useless
            with self.assertRaises(pull.PullError):
                pull.pull_book_list()
        self.assertEqual(self.pulled.read_text(encoding="utf-8"), LIST_TEXT)
        self.assertEqual([path.name for path in self.data_dir.iterdir()], [self.pulled.name])

    def test_only_http_addresses_are_read(self):
        self.settings = {pull.BOOK_LIST_URL_KEY: "file:///etc/hosts"}
        with self.assertRaises(ValueError):
            pull.pull_book_list()

    def test_the_command_names_the_books_that_are_new(self):
        library = [_library_book(7, "已有 (Known Already Book)", "", "Ann Lee")]
        with mock.patch.object(cli, "load_library_books", return_value=library), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["pull"]), 0)
        self.assertIn("2 books pulled, 1 new", out.getvalue())
        self.assertIn("Alive in the Age of AI", out.getvalue())
        self.assertNotIn("Known Already Book", out.getvalue())

    def test_the_server_pulls_once_a_day_and_retries_a_failure_after_an_hour(self):
        now = 1_000_000.0
        self.assertTrue(background.book_list_tick(now))
        self.assertFalse(background.book_list_tick(now + 23 * 3600))
        with mock.patch.dict(os.environ, {pull.PASSWORD_ENV: "wrong"}):
            self.assertFalse(background.book_list_tick(now + 24 * 3600))  # tried and failed
        self.assertFalse(background.book_list_tick(now + 24 * 3600 + 60))
        self.assertTrue(background.book_list_tick(now + 25 * 3600))

    def test_without_an_address_the_server_does_nothing(self):
        self.settings = {}
        self.assertFalse(background.book_list_tick(1_000_000.0))
        self.assertFalse(self.pulled.exists())


if __name__ == "__main__":
    unittest.main()
