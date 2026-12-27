"""An e-ink reader reopens the book it was showing when the system closed the app (frontend/assets/js/reader_restore.js)."""

import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JS_DIR = ROOT / "frontend" / "assets" / "js"
OPEN_BOOK_KEY = "lib_reader_open_book"

# Stands in for the page: `saved` is what the last run left behind, `loads` whether the book can still be read
HARNESS = """
const { saved, isEink, loads } = JSON.parse(process.argv[1]);
const store = new Map(Object.entries(saved));
globalThis.localStorage = {
  getItem: key => (store.has(key) ? store.get(key) : null),
  setItem: (key, value) => store.set(key, String(value)),
  removeItem: key => store.delete(key),
};
globalThis.window = { matchMedia: () => ({ matches: true }) };
globalThis.document = { addEventListener: () => {}, documentElement: { classList: { contains: name => isEink && name === 'eink' } } };
const { readerState } = await import('./frontend/assets/js/state.js');
const { readerHooks } = await import('./frontend/assets/js/reader_hooks.js');
const { rememberOpenBook, forgetOpenBook, restoreOpenBook } = await import('./frontend/assets/js/reader_restore.js');
const calls = [];
let savedWhileLoading = null;
readerHooks.openOnlineReader = async (...args) => {
  calls.push(['open', ...args]);
  savedWhileLoading = localStorage.getItem('lib_reader_open_book');
  Object.assign(readerState, { isOpen: true, bookId: args[0] });
  if (loads) rememberOpenBook(args[0]);
};
readerHooks.closeOnlineReader = () => { calls.push(['close']); readerState.isOpen = false; forgetOpenBook(); };
"""


def run_page(script, saved=None, is_eink=True, loads=True):
    setup = json.dumps({"saved": saved or {}, "isEink": is_eink, "loads": loads})
    result = subprocess.run(
        ["node", "--input-type=module", "-e", HARNESS + script, setup],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout)


REPORT_RESTORE = """
await restoreOpenBook();
console.log(JSON.stringify({ calls, savedWhileLoading, saved: localStorage.getItem('lib_reader_open_book') }));
"""


class RestoreOpenBookTest(unittest.TestCase):
    def test_book_left_open_is_reopened_at_its_saved_place(self):
        page = run_page(REPORT_RESTORE, saved={OPEN_BOOK_KEY: "42"})
        # No chapter argument: the server then answers with the saved chapter and position
        self.assertEqual(page["calls"], [["open", 42]])
        self.assertEqual(page["saved"], "42")

    def test_nothing_opens_when_the_last_book_was_closed(self):
        self.assertEqual(run_page(REPORT_RESTORE)["calls"], [])

    def test_phones_and_browsers_start_as_before(self):
        page = run_page(REPORT_RESTORE, saved={OPEN_BOOK_KEY: "42"}, is_eink=False)
        self.assertEqual(page["calls"], [])

    def test_book_that_cannot_be_read_any_more_leaves_the_shelf(self):
        page = run_page(REPORT_RESTORE, saved={OPEN_BOOK_KEY: "42"}, loads=False)
        self.assertEqual(page["calls"], [["open", 42], ["close"]])
        self.assertIsNone(page["saved"])

    def test_book_that_crashes_the_page_is_not_reopened_forever(self):
        self.assertIsNone(run_page(REPORT_RESTORE, saved={OPEN_BOOK_KEY: "42"})["savedWhileLoading"])

    def test_damaged_record_is_ignored(self):
        self.assertEqual(run_page(REPORT_RESTORE, saved={OPEN_BOOK_KEY: "x"})["calls"], [])


class RememberOpenBookTest(unittest.TestCase):
    def test_book_closed_while_it_loaded_is_not_remembered(self):
        page = run_page("""
            Object.assign(readerState, { isOpen: false, bookId: 42 });
            rememberOpenBook(42);
            console.log(JSON.stringify({ saved: localStorage.getItem('lib_reader_open_book') }));
        """)
        self.assertIsNone(page["saved"])

    def test_reader_and_startup_call_the_restore_functions(self):
        reader = (JS_DIR / "reader.js").read_text(encoding="utf-8")
        close_body = reader.split("export function closeOnlineReader()")[1].split("\n}\n")[0]
        self.assertIn("forgetOpenBook();", close_body)
        self.assertIn("rememberOpenBook(bookId);", reader)
        boot = (JS_DIR / "main.js").read_text(encoding="utf-8").split("// Initial boot")[1]
        # The back gesture and the page keys only notice a book opened after their watchers are set up
        self.assertGreater(boot.index("restoreOpenBook();"), boot.index("initBackStack();"))
        self.assertGreater(boot.index("restoreOpenBook();"), boot.index("initEinkReader();"))


if __name__ == "__main__":
    unittest.main()
