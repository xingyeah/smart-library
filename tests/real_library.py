"""Whether this checkout has a library with books in it."""

import sqlite3

from config import DB_PATH


def has_books() -> bool:
    """False for a missing database and for the empty one that other tests leave behind in a fresh checkout."""
    if not DB_PATH.exists():
        return False
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return conn.execute("SELECT EXISTS (SELECT 1 FROM books)").fetchone()[0] == 1
    except sqlite3.OperationalError:  # no books table yet
        return False
    finally:
        conn.close()
