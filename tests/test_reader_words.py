"""The words saved with a place are found again as the server finds them (frontend/assets/js/reader_words.js)."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from reading_position import find_share  # noqa: E402

SCRIPT = """
globalThis.window = { matchMedia: () => ({ matches: false }) };
globalThis.localStorage = { getItem: () => null };
globalThis.document = { addEventListener: () => {}, documentElement: { classList: { contains: () => false } } };
const { findWords, squeeze } = await import('./frontend/assets/js/reader_words.js');
console.log(JSON.stringify(JSON.parse(process.argv[1]).map(([text, words, near]) => {
  const at = findWords(squeeze(text), squeeze(words), near);
  return at < 0 ? null : at / squeeze(text).length;
})));
"""

CASES = [
    ["Before it. The quick brown fox jumps.", "The  quick\nbrown fo\u00adx", 0],
    ["同样的一句话在这里" + "，" * 500 + "同样的一句话在这里", "同样的一句话在这里", 0.9],
    ["同样的一句话在这里" + "，" * 500 + "同样的一句话在这里", "同样的一句话在这里", 0.1],
    ["y" * 100 + "and then the rest of it goes on for a good while", "[Note 12: see page 9]and then the rest of it goes on for a good while", 0],
    ["Something else entirely", "The quick brown fox", 0],
    ["Something else entirely", "else", 0],
]


class ReaderWordsTest(unittest.TestCase):
    def test_page_and_server_find_the_same_place(self):
        result = subprocess.run(["node", "--input-type=module", "-e", SCRIPT, json.dumps(CASES)],
                                cwd=ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [find_share(*case) for case in CASES])


if __name__ == "__main__":
    unittest.main()
