"""The shelf reranks a finished search only: Enter or 搜索 in the suggestion list, never the lists shown while typing."""

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PAGE_STUB = r"""
const elements = {};
const makeElement = id => ({
  id, value: '', innerHTML: '', innerText: '', dataset: {}, style: {}, blur() {}, focus() {}, setAttribute() {},
  classList: { add() {}, remove() {}, toggle() {}, contains: () => false }, querySelectorAll: () => [], querySelector: () => null,
});
const element = id => (elements[id] ||= makeElement(id));
globalThis.window = globalThis;
globalThis.matchMedia = () => ({ matches: false, addEventListener() {} });
globalThis.addEventListener = () => {};
globalThis.localStorage = { getItem: key => (key === 'aiRerank' ? '0' : null), setItem() {} };  // the local rerank only
globalThis.document = {
  body: makeElement('body'), documentElement: makeElement('html'), addEventListener() {},
  getElementById: element, querySelector: () => null, querySelectorAll: () => [], createElement: () => makeElement(''),
};
const requests = [];
const books = [{ id: 1, title: 'A' }, { id: 2, title: 'B' }];
globalThis.fetch = async (url, options) => {
  requests.push(String(url).split('?')[0]);
  const answer = String(url).startsWith('/api/books') ? { items: books, total: 2, page: 1, page_size: 24 } : { ok: true, ids: [2, 1] };
  return { ok: true, status: 200, json: async () => answer };
};
const { appState } = await import('./frontend/assets/js/state.js');
const shelf = await import('./frontend/assets/js/shelf.js');
const command = await import('./frontend/assets/js/home_command.js');
globalThis.loadShelfBooks = shelf.loadShelfBooks;
appState.currentTab = 'shelf';
const input = element('shelf-search-input');
document.activeElement = input;
const settle = () => new Promise(resolve => setTimeout(resolve, 400));  // longer than the typing pause
const reranks = () => requests.filter(url => url.includes('rerank')).length;
input.value = '讲宇宙起源的科普书';
"""


class ShelfRerankTriggerTest(unittest.TestCase):
    def _run_in_page(self, script):
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", PAGE_STUB + script],
            cwd=str(ROOT), capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        return proc.stdout.strip()

    def test_typing_searches_without_a_rerank(self):
        out = self._run_in_page("shelf.debounceShelfSearch(); await settle(); console.log(requests.join(' '));")
        self.assertIn("/api/books", out)
        self.assertNotIn("rerank", out)

    def test_picking_search_reranks_once_even_right_after_typing(self):
        out = self._run_in_page(
            "command.renderCommandSuggest(); shelf.debounceShelfSearch(); command.runCommandSuggest(0);"
            "await settle(); console.log(requests.filter(url => url === '/api/books').length, reranks());"
        )
        self.assertEqual(out, "1 1")  # the typing search that was still waiting is dropped


if __name__ == "__main__":
    unittest.main()
