"""Fetch wishlist books from Z-Library. Usage: .venv/bin/python scripts/zlib_fetch.py run --dry-run --limit 20"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from zlibfetch.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
