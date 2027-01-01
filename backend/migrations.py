"""SQLite schema migrations for the library database."""

import sqlite3
from typing import Callable

_MIGRATION_TRIGGER_SQL = """
DROP TRIGGER IF EXISTS books_au;
CREATE TRIGGER books_au AFTER UPDATE ON books
WHEN old.title IS NOT new.title OR old.subtitle IS NOT new.subtitle OR old.author IS NOT new.author
  OR old.translator IS NOT new.translator OR old.series IS NOT new.series OR old.category IS NOT new.category
  OR old.tags IS NOT new.tags OR old.summary IS NOT new.summary OR old.core_points IS NOT new.core_points
  OR old.hyde_queries IS NOT new.hyde_queries OR old.toc_text IS NOT new.toc_text
  OR old.pinyin_search IS NOT new.pinyin_search OR old.isbn IS NOT new.isbn
BEGIN
    INSERT INTO books_fts(
        books_fts, rowid, title, subtitle, author, translator, series,
        category, tags, summary, core_points, hyde_queries,
        toc_text, pinyin_search, isbn
    ) VALUES (
        'delete', old.id, old.title, old.subtitle, old.author, old.translator, old.series,
        old.category, old.tags, old.summary, old.core_points, old.hyde_queries,
        old.toc_text, old.pinyin_search, old.isbn
    );
    INSERT INTO books_fts(
        rowid, title, subtitle, author, translator, series,
        category, tags, summary, core_points, hyde_queries,
        toc_text, pinyin_search, isbn
    ) VALUES (
        new.id, new.title, new.subtitle, new.author, new.translator, new.series,
        new.category, new.tags, new.summary, new.core_points, new.hyde_queries,
        new.toc_text, new.pinyin_search, new.isbn
    );
END;
"""


def _migrate_v1(conn: sqlite3.Connection) -> None:
    """Classic-score/reading-progress columns (idempotent, guarded per column)."""
    existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(books)").fetchall()}
    if "classic_score" not in existing_cols:
        conn.execute("ALTER TABLE books ADD COLUMN classic_score REAL DEFAULT 0.0")
    if "douban_votes" not in existing_cols:
        conn.execute("ALTER TABLE books ADD COLUMN douban_votes INTEGER DEFAULT 0")
    if "is_anthology" not in existing_cols:
        conn.execute("ALTER TABLE books ADD COLUMN is_anthology INTEGER DEFAULT 0")
    for col, decl in (("last_opened_at", "TEXT"), ("read_progress", "REAL"), ("read_pos", "TEXT")):
        if col not in existing_cols:
            conn.execute(f"ALTER TABLE books ADD COLUMN {col} {decl}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_books_classic ON books(classic_score DESC)")


def _migrate_v2(conn: sqlite3.Connection) -> None:
    """Recreate books_au so only FTS-indexed column changes rewrite the FTS row."""
    conn.executescript(_MIGRATION_TRIGGER_SQL)


def _migrate_v3(conn: sqlite3.Connection) -> None:
    """Drop dead embedding columns (vectors live in data/bge_m3_vectors.npy; these were never written)."""
    existing = {r["name"] for r in conn.execute("PRAGMA table_info(books)").fetchall()}
    for col in ("embedding_blob", "hyde_embedding_blob"):
        if col in existing:
            conn.execute(f"ALTER TABLE books DROP COLUMN {col}")


def _migrate_v4(conn: sqlite3.Connection) -> None:
    """Create book_external_meta table and indexes for multi-source metadata."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS book_external_meta (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
            source TEXT NOT NULL,
            external_id TEXT DEFAULT '',
            rating REAL DEFAULT 0.0,
            raw_rating REAL DEFAULT 0.0,
            votes INTEGER DEFAULT 0,
            description TEXT DEFAULT '',
            reviews_json TEXT DEFAULT '[]',
            status TEXT DEFAULT 'success',
            fetched_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(book_id, source)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ext_meta_book ON book_external_meta(book_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ext_meta_source ON book_external_meta(source)")


def _migrate_v5(conn: sqlite3.Connection) -> None:
    """Soft deletion column for removed books."""
    existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(books)").fetchall()}
    if "is_deleted" not in existing_cols:
        conn.execute("ALTER TABLE books ADD COLUMN is_deleted INTEGER DEFAULT 0")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_books_is_deleted ON books(is_deleted)")


def _migrate_v6(conn: sqlite3.Connection) -> None:
    """Per-file metadata read from inside the file (OPF / EXTH / PDF info): the signal for telling whether two
    files of one record are the same work, which file names alone get wrong."""
    existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(book_files)").fetchall()}
    for col in ("embedded_title", "embedded_author", "isbn"):
        if col not in existing_cols:
            conn.execute(f"ALTER TABLE book_files ADD COLUMN {col} TEXT DEFAULT ''")


def _migrate_v7(conn: sqlite3.Connection) -> None:
    """Lets the classics of one category be read best first without sorting it (exploration picks)."""
    conn.execute("CREATE INDEX IF NOT EXISTS idx_books_category_classic ON books(category, classic_score DESC)")


def _migrate_v8(conn: sqlite3.Connection) -> None:
    """When the reader last marked a book (favourite, reading status, rating). updated_at cannot serve: metadata
    refreshes move it. A book marked before this column existed takes the time it was last opened, the nearest
    thing on record; one never opened stays without."""
    existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(books)").fetchall()}
    if "marked_at" not in existing_cols:
        conn.execute("ALTER TABLE books ADD COLUMN marked_at TEXT")
    # What "marked" means is spelled out here, not imported: a migration must keep doing what it did when it ran
    conn.execute(
        "UPDATE books SET marked_at = last_opened_at "
        "WHERE marked_at IS NULL AND COALESCE(last_opened_at, '') != '' AND (is_favorite = 1 "
        "OR COALESCE(reading_status, 'unread') NOT IN ('unread', '') OR COALESCE(user_rating, 0) > 0)")


def _migrate_v9(conn: sqlite3.Connection) -> None:
    """Consolidate ai_usage, ai_rerank_cache, and title_repair into schema migrations."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_usage (
            day TEXT,
            feature TEXT,
            calls INTEGER DEFAULT 0,
            tokens_in INTEGER DEFAULT 0,
            tokens_out INTEGER DEFAULT 0,
            cost REAL DEFAULT 0,
            PRIMARY KEY (day, feature)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_rerank_cache (
            key TEXT PRIMARY KEY,
            scores TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS title_repair (
            book_id INTEGER PRIMARY KEY,
            old_title TEXT,
            en_title TEXT,
            en_source TEXT,
            zh_title TEXT,
            status TEXT DEFAULT 'planned'
        )
        """
    )


def _migrate_v10(conn: sqlite3.Connection) -> None:
    """Books the reader swiped away on the tonight page, kept as a record of what they did not want."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS book_skips (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER NOT NULL,
            context TEXT NOT NULL,
            query TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_book_skips_book ON book_skips(book_id, created_at)")


def _migrate_v11(conn: sqlite3.Connection) -> None:
    """What the reader searched for, newest id last, shown back as search suggestions on phone and desktop."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS search_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            query TEXT NOT NULL UNIQUE,
            used_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )


def _migrate_v12(conn: sqlite3.Connection) -> None:
    """What the reader wanted from each tonight search, and where they asked to see a search afresh."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS search_wants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER NOT NULL,
            query TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_search_wants_query ON search_wants(query)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS search_resets (
            query TEXT PRIMARY KEY,
            after_skip_id INTEGER NOT NULL
        )
        """
    )


def _migrate_v13(conn: sqlite3.Connection) -> None:
    """DeepSeek's reading of each tonight search sentence, and its 0-10 verdict on each book it judged for it."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_query_understanding (
            query TEXT PRIMARY KEY,
            payload TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_query_judgments (
            query TEXT NOT NULL,
            book_id INTEGER NOT NULL,
            score INTEGER NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            round INTEGER NOT NULL,
            PRIMARY KEY (query, book_id)
        )
        """
    )


_BUILTIN_BRIEFING_FEEDS = (
    ("The Conversation", "https://theconversation.com/global/home-page.atom", "public", "学术公共", 200),
    ("Noema Magazine", "https://www.noemamag.com/feed/", "public", "思想前沿", 200),
    ("Project Syndicate", "https://www.project-syndicate.org/rss", "public", "宏观经济", 150),
    ("The Guardian World", "https://www.theguardian.com/world/rss", "public", "国际评论", 200),
    ("NPR News", "https://feeds.npr.org/1001/rss.xml", "public", "公共新闻", 150),
    ("FT中文网", "https://www.ftchinese.com/rss/feed", "public", "财经商业", 80),
    ("MIT Technology Review", "https://www.technologyreview.com/feed/", "interest", "科技前沿", 200),
    ("少数派", "https://sspai.com/feed", "interest", "效率科技", 100),
    ("阮一峰博客", "https://www.ruanyifeng.com/blog/atom.xml", "interest", "技术随笔", 200),
    ("Quanta Magazine", "https://api.quantamagazine.org/feed/", "interest", "基础科学", 200),
    ("Astral Codex Ten", "https://www.astralcodexten.com/feed", "interest", "认知社科", 200),
    ("Farnam Street", "https://fs.blog/feed/", "interest", "思维决策", 200),
)

_MULTIDIM_BRIEFING_FEEDS = (
    ("Works in Progress", "https://worksinprogress.substack.com/feed", "interest", "商业战略", 150),
    ("Marginal Revolution", "https://feeds.feedburner.com/marginalrevolution/feed", "interest", "商业战略", 150),
    ("Not Boring", "https://www.notboring.co/feed", "interest", "商业战略", 150),
    ("PsyPost", "https://www.psypost.org/feed", "interest", "科学心理", 150),
    ("Psyche", "https://psyche.co/feed", "interest", "科学心理", 80),
    ("Nautilus", "https://nautil.us/feed/", "interest", "科学心理", 80),
    ("Neuroscience News", "https://neurosciencenews.com/feed/", "interest", "科学心理", 120),
    ("Literary Hub", "https://lithub.com/feed/", "interest", "人文历史艺术", 150),
    ("Open Culture", "https://www.openculture.com/feed", "interest", "人文历史艺术", 150),
    ("The Public Domain Review", "https://publicdomainreview.org/rss.xml", "interest", "人文历史艺术", 100),
)


_BRIEFING_DDL = (
    """
    CREATE TABLE IF NOT EXISTS briefing_feeds (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        url TEXT UNIQUE NOT NULL,
        pool TEXT NOT NULL CHECK (pool IN ('public', 'interest')),
        category TEXT NOT NULL DEFAULT '',
        min_body_chars INTEGER NOT NULL DEFAULT 150,
        is_enabled INTEGER NOT NULL DEFAULT 1,
        is_builtin INTEGER NOT NULL DEFAULT 0,
        consecutive_failures INTEGER NOT NULL DEFAULT 0,
        last_fetched_at TEXT NOT NULL DEFAULT '',
        last_error TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS feed_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        feed_id INTEGER NOT NULL REFERENCES briefing_feeds(id) ON DELETE CASCADE,
        guid TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        link TEXT NOT NULL DEFAULT '',
        published_at TEXT NOT NULL,
        body_text TEXT NOT NULL DEFAULT '',
        content_hash TEXT NOT NULL,
        fetched_at TEXT NOT NULL,
        UNIQUE(feed_id, guid)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_feed_items_pub ON feed_items(published_at, feed_id)",
    "CREATE INDEX IF NOT EXISTS idx_feed_items_fetched_at ON feed_items(fetched_at)",
    """
    CREATE TABLE IF NOT EXISTS briefing_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        brief_date TEXT NOT NULL,
        trigger_source TEXT NOT NULL CHECK (trigger_source IN ('schedule', 'cli', 'manual')),
        status TEXT NOT NULL CHECK (status IN ('running', 'ready', 'failed', 'cap_reached')),
        degraded_reason TEXT NOT NULL DEFAULT '',
        lease_owner TEXT NOT NULL DEFAULT '',
        lease_expires_at TEXT NOT NULL,
        cost_cny REAL NOT NULL DEFAULT 0.0,
        started_at TEXT NOT NULL,
        finished_at TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_briefing_runs_date_status ON briefing_runs(brief_date, status, id DESC)",
    """
    CREATE TABLE IF NOT EXISTS daily_briefings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id INTEGER NOT NULL REFERENCES briefing_runs(id) ON DELETE CASCADE,
        brief_date TEXT NOT NULL,
        slot_index INTEGER NOT NULL,
        slot_type TEXT NOT NULL CHECK (slot_type IN ('public', 'interest')),
        topic TEXT NOT NULL,
        thread_key TEXT NOT NULL DEFAULT '',
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE(run_id, slot_index)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_daily_briefings_date ON daily_briefings(brief_date, run_id DESC, slot_index)",
    """
    CREATE TABLE IF NOT EXISTS briefing_feedback (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        brief_date TEXT NOT NULL,
        slot_index INTEGER NOT NULL,
        topic TEXT NOT NULL DEFAULT '',
        signal TEXT NOT NULL CHECK (signal IN ('useful', 'shallow', 'off_topic')),
        note TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL,
        UNIQUE(brief_date, slot_index, topic)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS briefing_memory (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        summary_text TEXT NOT NULL DEFAULT '',
        manual_override TEXT NOT NULL DEFAULT '',
        last_distilled_at TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS briefing_wishlist (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title_en TEXT NOT NULL DEFAULT '',
        title_zh TEXT NOT NULL DEFAULT '',
        author TEXT NOT NULL DEFAULT '',
        why TEXT NOT NULL DEFAULT '',
        brief_date TEXT NOT NULL DEFAULT '',
        topic TEXT NOT NULL DEFAULT '',
        source_feed TEXT NOT NULL DEFAULT '',
        zlib_status TEXT NOT NULL DEFAULT 'verified' CHECK (zlib_status IN ('verified', 'not_found', 'cli_unavailable', 'zh_local_only', 'acquired')),
        exported_to_md INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
)


def _migrate_v14(conn: sqlite3.Connection) -> None:
    """Daily Briefing v1 schema and built-in dual-pool 12 RSS/Atom seed feeds."""
    for ddl in _BRIEFING_DDL:
        conn.execute(ddl)
    conn.execute("INSERT OR IGNORE INTO briefing_memory (id) VALUES (1)")
    conn.executemany(
        "INSERT OR IGNORE INTO briefing_feeds (name, url, pool, category, min_body_chars, is_builtin) "
        "VALUES (?, ?, ?, ?, ?, 1)",
        _BUILTIN_BRIEFING_FEEDS,
    )


def _migrate_v15(conn: sqlite3.Connection) -> None:
    """Scope briefing_feedback uniqueness by (brief_date, slot_index, topic) across same-day refreshes."""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='briefing_feedback'"
    ).fetchone()
    if not row or "UNIQUE(brief_date, slot_index, topic)" in str(row["sql"] or ""):
        return
    # A leftover from an earlier run that stopped half way must not block the retry
    conn.execute("DROP TABLE IF EXISTS briefing_feedback_v15")
    conn.execute(
        """
        CREATE TABLE briefing_feedback_v15 (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            brief_date TEXT NOT NULL,
            slot_index INTEGER NOT NULL,
            topic TEXT NOT NULL DEFAULT '',
            signal TEXT NOT NULL CHECK (signal IN ('useful', 'shallow', 'off_topic')),
            note TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            UNIQUE(brief_date, slot_index, topic)
        )
        """
    )
    conn.execute(
        """
        INSERT OR IGNORE INTO briefing_feedback_v15 (id, brief_date, slot_index, topic, signal, note, updated_at)
        SELECT id, brief_date, slot_index, topic, signal, note, updated_at FROM briefing_feedback
        """
    )
    conn.execute("DROP TABLE briefing_feedback")
    conn.execute("ALTER TABLE briefing_feedback_v15 RENAME TO briefing_feedback")


def _migrate_v16(conn: sqlite3.Connection) -> None:
    """Seed verified feeds for business, science/psychology, and humanities/arts; re-enable Noema."""
    conn.executemany(
        "INSERT OR IGNORE INTO briefing_feeds (name, url, pool, category, min_body_chars, is_builtin) "
        "VALUES (?, ?, ?, ?, ?, 1)",
        _MULTIDIM_BRIEFING_FEEDS,
    )
    conn.execute("UPDATE briefing_feeds SET is_enabled = 1 WHERE name = 'Noema Magazine'")


def _migrate_v17(conn: sqlite3.Connection) -> None:
    """Global bookshelf sync pool shared across KOReader clients."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS shelf_sync_books (
            book_id INTEGER PRIMARY KEY,
            added_by_device_id TEXT NOT NULL,
            added_by_device_name TEXT NOT NULL,
            added_at INTEGER NOT NULL,
            last_reported_at INTEGER NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_shelf_sync_books_added_at ON shelf_sync_books(added_at DESC)"
    )


def _migrate_v18(conn: sqlite3.Connection) -> None:
    """Add per-book shelf group (collection) list and LWW timestamp to shelf_sync_books."""
    existing = {r["name"] for r in conn.execute("PRAGMA table_info(shelf_sync_books)").fetchall()}
    if "groups_json" not in existing:
        conn.execute("ALTER TABLE shelf_sync_books ADD COLUMN groups_json TEXT NOT NULL DEFAULT '[]'")
    if "groups_updated_at" not in existing:
        conn.execute("ALTER TABLE shelf_sync_books ADD COLUMN groups_updated_at INTEGER NOT NULL DEFAULT 0")


_MIGRATIONS = [
    (1, _migrate_v1),
    (2, _migrate_v2),
    (3, _migrate_v3),
    (4, _migrate_v4),
    (5, _migrate_v5),
    (6, _migrate_v6),
    (7, _migrate_v7),
    (8, _migrate_v8),
    (9, _migrate_v9),
    (10, _migrate_v10),
    (11, _migrate_v11),
    (12, _migrate_v12),
    (13, _migrate_v13),
    (14, _migrate_v14),
    (15, _migrate_v15),
    (16, _migrate_v16),
    (17, _migrate_v17),
    (18, _migrate_v18),
]


def _apply_one_migration(conn: sqlite3.Connection, target: int, apply: Callable[[sqlite3.Connection], None]) -> None:
    """One migration and its version bump in a single write transaction: a crash leaves the old version intact.

    Python's sqlite3 runs DDL outside a transaction unless one is opened by hand, so a rebuild such as v15 used to
    leave a half-done schema behind. The version is read again after the lock is won, because another process
    starting at the same moment may have applied this migration while we waited.
    """
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("PRAGMA user_version").fetchone()[0] < target:
            apply(conn)
            conn.execute(f"PRAGMA user_version = {target}")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def apply_migrations(conn: sqlite3.Connection) -> None:
    """Run all pending schema migrations up to the latest target version."""
    for target, apply in _MIGRATIONS:
        if conn.execute("PRAGMA user_version").fetchone()[0] < target:
            _apply_one_migration(conn, target, apply)
