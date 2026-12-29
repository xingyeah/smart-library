"""Every relative link in the Markdown files, and every docs/ path named in the source, points at a file that exists."""

import re
import unittest
from pathlib import Path
from typing import Iterator, Tuple
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
LINK = re.compile(r"\]\(([^)\s]+)\)")
FENCED_CODE = re.compile(r"```.*?```", re.DOTALL)
DOCS_PATH = re.compile(r"\bdocs/[\w./-]+\.md\b")
SOURCE_GLOBS = ("backend/**/*.py", "tests/*.py", "scripts/*", "frontend/assets/*/*", "ios/**/*.swift", "android/*/src/**/*.kt")


def markdown_links() -> Iterator[Tuple[Path, Path]]:
    # A symlink at the root is a private list outside the repository, not documentation
    pages = [*ROOT.glob("*.md"), *ROOT.glob("docs/**/*.md"), ROOT / "ios" / "README.md", ROOT / "android" / "README.md"]
    for page in pages:
        if page.is_symlink() or not page.exists():
            continue
        for target in LINK.findall(FENCED_CODE.sub("", page.read_text(encoding="utf-8"))):
            path = unquote(target.split("#")[0])
            if path and "://" not in path and not path.startswith("mailto:"):
                yield page, page.parent / path


def source_references() -> Iterator[Tuple[Path, Path]]:
    for pattern in SOURCE_GLOBS:
        for source in ROOT.glob(pattern):
            if source.is_file():
                for path in DOCS_PATH.findall(source.read_text(encoding="utf-8", errors="ignore")):
                    yield source, ROOT / path


class DocsLinksTest(unittest.TestCase):
    def test_every_referenced_file_exists(self):
        broken = {f"{source.relative_to(ROOT)} -> {target}" for source, target in [*markdown_links(), *source_references()]
                  if not target.exists()}
        self.assertEqual(sorted(broken), [])


if __name__ == "__main__":
    unittest.main()
