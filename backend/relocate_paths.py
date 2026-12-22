"""
Move the library to another disk or machine: rewrite the absolute file paths the database stores.

The database keeps absolute paths to every book file and every Library/ hardlink. When the books move (another
disk, another Mac) those paths must follow, or nothing opens. Each --map is OLD=NEW: a stored path equal to OLD,
or under OLD/, gets OLD replaced by NEW. Longer prefixes are applied first, and a path is rewritten by one rule
at most.

  plan     read-only: how many stored paths each rule would rewrite, column by column
  apply    back up the database, then rewrite every rule in one transaction
  orphans  read-only, run BEFORE moving: Library/ files whose source file is gone. The Library/ hardlink is then the
           only copy, so copy these (rsync --files-from) along with the books; relink cannot recreate them
  relink   recreate the Library/ hardlinks the database lists but the disk lacks (after the books were copied)
  verify   read-only: how many stored paths point at no file, with the first 20

Usage (from the repository root; the database is the one local/config.json names):
  .venv/bin/python backend/relocate_paths.py plan  --map /path/to/old/books=/path/to/new/books
  .venv/bin/python backend/relocate_paths.py apply --map /path/to/old/books=/path/to/new/books
  .venv/bin/python backend/relocate_paths.py orphans > library_only.txt
  .venv/bin/python backend/relocate_paths.py relink
  .venv/bin/python backend/relocate_paths.py verify
"""

import argparse
import os
import sqlite3
import sys
from pathlib import Path
from typing import Dict, List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

from config import DB_PATH, LIBRARY_DIR, is_path_within  # noqa: E402
from database import backup_database, get_conn, write_tx  # noqa: E402

# Every column that stores an absolute file path; cover_path is a URL under /covers/ and needs no change
PATH_COLUMNS = (
    ("books", "primary_path"),
    ("books", "archived_path"),
    ("book_files", "original_path"),
    ("book_files", "archived_path"),
    ("conflict_inbox", "file_path"),
    ("file_ops_log", "src_path"),
    ("file_ops_log", "dst_path"),
)
MISSING_SHOWN = 20

Rule = Tuple[str, str]


def parse_rules(raw_maps: List[str]) -> List[Rule]:
    """OLD=NEW strings -> (old, new) pairs without trailing slashes, longest OLD first.
    ValueError on a malformed pair, a relative path or the same OLD twice."""
    rules: Dict[str, str] = {}
    for raw in raw_maps:
        old, sep, new = raw.partition("=")
        old, new = old.rstrip("/"), new.rstrip("/")
        if not sep or not old.startswith("/") or not new.startswith("/"):
            raise ValueError(f"--map needs two absolute paths as OLD=NEW: {raw!r}")
        if old in rules:
            raise ValueError(f"--map lists {old!r} twice")
        rules[old] = new
    return sorted(rules.items(), key=lambda rule: len(rule[0]), reverse=True)


def _match_sql(column: str) -> str:
    # substr, not LIKE: book paths contain '_' and '%', which LIKE treats as wildcards
    return f"({column} = ? OR substr({column}, 1, ?) = ?)"


def _match_args(old: str) -> Tuple[str, int, str]:
    return old, len(old) + 1, old + "/"


def count_matches(conn: sqlite3.Connection, rules: List[Rule]) -> Dict[Tuple[str, str, str], int]:
    """(table, column, old prefix) -> number of stored paths that rule would rewrite."""
    counts = {}
    for table, column in PATH_COLUMNS:
        for old, _new in rules:
            sql = f"SELECT COUNT(*) FROM {table} WHERE {_match_sql(column)}"
            counts[(table, column, old)] = conn.execute(sql, _match_args(old)).fetchone()[0]
    return counts


def rewrite_paths(conn: sqlite3.Connection, rules: List[Rule]) -> int:
    """Rewrite every stored path under one rule's OLD to its NEW, inside the caller's transaction.
    Rows are picked before any update, so a path a rule just wrote is never rewritten by a later rule."""
    changed = 0
    for table, column in PATH_COLUMNS:
        new_paths: Dict[int, str] = {}
        for old, new in rules:
            sql = f"SELECT rowid, {column} FROM {table} WHERE {_match_sql(column)}"
            for rowid, path in conn.execute(sql, _match_args(old)).fetchall():
                new_paths.setdefault(rowid, new + path[len(old):])  # rules run longest first: the first match wins
        conn.executemany(f"UPDATE {table} SET {column} = ? WHERE rowid = ?",
                         [(path, rowid) for rowid, path in new_paths.items()])
        changed += len(new_paths)
    return changed


def relink_library(conn: sqlite3.Connection) -> Dict[str, int]:
    """Create each Library/ hardlink book_files lists that is missing on disk, from its original file.
    Hardlinks only work inside one disk: a source on another disk counts as failed."""
    stats = {"present": 0, "created": 0, "source_missing": 0, "failed": 0}
    rows = conn.execute(
        "SELECT original_path, archived_path FROM book_files "
        "WHERE archived_path IS NOT NULL AND archived_path != '' AND archived_path != original_path"
    ).fetchall()
    for src, dst in rows:
        if not is_path_within(dst, LIBRARY_DIR):
            continue
        stats[_relink_one(src, dst)] += 1
    return stats


def library_only_files(conn: sqlite3.Connection) -> List[str]:
    """Library/-relative paths of hardlinks whose source file is gone: the hardlink holds the only copy left."""
    rows = conn.execute(
        "SELECT DISTINCT original_path, archived_path FROM book_files "
        "WHERE archived_path IS NOT NULL AND archived_path != '' AND archived_path != original_path"
    ).fetchall()
    found = {
        os.path.relpath(dst, LIBRARY_DIR) for src, dst in rows
        if is_path_within(dst, LIBRARY_DIR) and not os.path.exists(src) and os.path.exists(dst)
    }
    return sorted(found)


def _relink_one(src: str, dst: str) -> str:
    if os.path.exists(dst):
        return "present"
    if not os.path.exists(src):
        return "source_missing"
    try:
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        os.link(src, dst)
    except OSError as exc:
        print(f"  link failed: {dst} ({exc.strerror})", file=sys.stderr)
        return "failed"
    return "created"


def find_missing(conn: sqlite3.Connection) -> Tuple[int, List[str]]:
    """(missing count, first MISSING_SHOWN) over the live path columns of books not deleted."""
    missing: List[str] = []
    sources = (
        ("books", "SELECT primary_path FROM books WHERE is_deleted = 0"),
        ("books", "SELECT archived_path FROM books WHERE is_deleted = 0"),
        ("book_files", "SELECT f.original_path FROM book_files f JOIN books b ON b.id = f.book_id WHERE b.is_deleted = 0"),
        ("book_files", "SELECT f.archived_path FROM book_files f JOIN books b ON b.id = f.book_id WHERE b.is_deleted = 0"),
    )
    for table, sql in sources:
        for (path,) in conn.execute(sql):
            if path and not os.path.exists(path):
                missing.append(f"{table}: {path}")
    return len(missing), missing[:MISSING_SHOWN]


def _cmd_plan(rules: List[Rule]) -> None:
    conn = get_conn(DB_PATH)
    try:
        counts = count_matches(conn, rules)
    finally:
        conn.close()
    for old, new in rules:
        total = sum(n for (_t, _c, prefix), n in counts.items() if prefix == old)
        print(f"{old}\n  -> {new}\n  {total} paths")
        for (table, column, prefix), n in counts.items():
            if prefix == old and n:
                print(f"     {table}.{column}: {n}")


def _cmd_apply(rules: List[Rule]) -> None:
    print(f"backup: {backup_database()}")
    with write_tx(DB_PATH) as conn:
        changed = rewrite_paths(conn, rules)
    print(f"rewrote {changed} paths")


def _cmd_orphans() -> None:
    conn = get_conn(DB_PATH)
    try:
        paths = library_only_files(conn)
    finally:
        conn.close()
    for path in paths:
        print(path)
    print(f"{len(paths)} files exist only in {LIBRARY_DIR}", file=sys.stderr)


def _cmd_relink() -> None:
    conn = get_conn(DB_PATH)
    try:
        stats = relink_library(conn)
    finally:
        conn.close()
    print(f"Library: {LIBRARY_DIR}")
    print(", ".join(f"{name} {n}" for name, n in stats.items()))


def _cmd_verify() -> None:
    conn = get_conn(DB_PATH)
    try:
        count, shown = find_missing(conn)
    finally:
        conn.close()
    print(f"{count} stored paths point at no file")
    for line in shown:
        print(f"  {line}")
    if count:
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("plan", "apply", "orphans", "relink", "verify"))
    parser.add_argument("--map", action="append", default=[], metavar="OLD=NEW")
    args = parser.parse_args()
    print(f"database: {DB_PATH}", file=sys.stderr)
    if args.command in ("plan", "apply"):
        try:
            rules = parse_rules(args.map)
        except ValueError as exc:
            parser.error(str(exc))
        if not rules:
            parser.error(f"{args.command} needs at least one --map OLD=NEW")
        (_cmd_plan if args.command == "plan" else _cmd_apply)(rules)
    elif args.command == "orphans":
        _cmd_orphans()
    elif args.command == "relink":
        _cmd_relink()
    else:
        _cmd_verify()


if __name__ == "__main__":
    main()
