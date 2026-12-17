"""Isolated briefing wishlist management, Z-Library quick verification, and background sync."""

import logging
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
from typing import Any, Dict, List, Optional

import config
from database import DB_PATH, get_conn, write_tx
from search.authors import split_authors
from zlibfetch.booklist import (
    BookEntry,
    BOOK_TABLE_CELL_COUNT,
    UNRECOGNISED_SECTION_HEADING,
    _english_title_of,
    _is_book_row,
    _split_row,
    parse_book_list,
)
from zlibfetch.ingest import count_inbox_books, load_ingest_plan, run_ingest
from zlibfetch.library import LibraryBook, _library_book, find_library_match, load_library_books
from zlibfetch.report import write_report
from zlibfetch.runner import DEFAULT_MAX_DOWNLOADS, RunOptions, Runner, RunnerDeps
from zlibfetch.settings import DOWNLOAD_DIR_KEY, SettingsError, configured_path, load_settings
from zlibfetch.state import StateStore
from zlibfetch.strategy import SearchStrategy
from zlibfetch.textnorm import norm_text
from zlibfetch.zlibcli import SearchRequest, ZlibCliError, ZlibClient

logger = logging.getLogger("briefing.wishlist")

_file_lock = threading.Lock()
_add_lock = threading.Lock()
_sync_lock = threading.Lock()
_sync_state: Dict[str, Any] = {"running": False, "last_result": None, "last_error": ""}

_TABLE_HEADER = "| 英文名 | 中文名（参考） | 作者 | 来源文章 | 简介 | 备注 |\n| --- | --- | --- | --- | --- | --- |"
_ASCII_LETTERS_RE = re.compile(r"[A-Za-z]")
_UNRECOGNISED_LINE_RE = re.compile(rf"(?m)^{re.escape(UNRECOGNISED_SECTION_HEADING)}.*$")
_EN_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "into", "that", "this", "your", "how",
    "why", "what", "when", "who", "are", "was", "but", "not", "you", "other", "new",
})


def resolve_book_list_target() -> Path:
    """Resolve target wishlist Markdown: explicit env override > configured book_list_path > isolated briefing wishlist."""
    if os.environ.get("LIBRARY_BRIEFING_WISHLIST_PATH") is not None:
        return config.get_briefing_wishlist_path()
    raw = str(config.load_runtime_config(config.CONFIG_PATH).get("book_list_path") or "").strip()
    if raw:
        candidate = Path(raw).expanduser().resolve()
        if candidate.is_file():
            return candidate
    return config.get_briefing_wishlist_path()


def get_sync_status() -> Dict[str, Any]:
    """Return copy of background briefing wishlist download/ingest sync state."""
    with _sync_lock:
        return dict(_sync_state)


def sanitize_md_cell(value: Any) -> str:
    """Strip ASCII/Unicode linebreaks, pipes, and leading Markdown block prefixes from cells."""
    cleaned = re.sub(r"[\r\n\x0b\x0c\x1c-\x1e\x85\u2028\u2029|]+", " ", str(value or "")).strip()
    return re.sub(r"^[#>\-\*\s]+", "", cleaned).strip()[:200]


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=str(path.parent), prefix=".tmp_", suffix=".md", delete=False
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(text)
        os.replace(tmp_path, path)
    except BaseException:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


def _ensure_wishlist_template(path: Path) -> str:
    if path.exists():
        return path.read_text(encoding="utf-8")
    initial = f"# 每日思想早报 · 缺书心愿单\n\n{_TABLE_HEADER}\n\n{UNRECOGNISED_SECTION_HEADING}\n"
    _atomic_write_text(path, initial)
    return initial


def _insert_row_into_markdown(text: str, heading: str, row_line: str) -> str:
    sec_match = re.search(rf"(?m)^{re.escape(heading)}\s*$", text)
    if sec_match:
        after_sec = text[sec_match.end():]
        next_sec = re.search(r"(?m)^##\s+", after_sec)
        insert_at = sec_match.end() + (next_sec.start() if next_sec else len(after_sec))
        head, tail = text[:insert_at].rstrip(), text[insert_at:].lstrip("\n")
        return f"{head}\n{row_line}\n\n{tail}" if tail else f"{head}\n{row_line}\n"
    block = f"{heading}\n\n{_TABLE_HEADER}\n{row_line}"
    marker = _UNRECOGNISED_LINE_RE.search(text)
    if marker:
        head, tail = text[:marker.start()].rstrip(), text[marker.start():]
        return f"{head}\n\n{block}\n\n{tail}"
    return f"{text.rstrip()}\n\n{block}\n\n{UNRECOGNISED_SECTION_HEADING}\n"


def append_wishlist_markdown(row_data: Dict[str, Any]) -> bool:
    """Append a sanitized 6-column book row into the target wishlist Markdown (deduplicated by English title)."""
    title_en = sanitize_md_cell(row_data.get("title_en"))
    if not title_en or len(_ASCII_LETTERS_RE.findall(title_en)) < 3:
        return False
    wl_path = resolve_book_list_target()
    brief_date = sanitize_md_cell(row_data.get("brief_date")) or "—"
    topic = sanitize_md_cell(row_data.get("topic")) or "综合"
    date_dot = brief_date.replace("-", ".") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", brief_date) else ""
    heading = f"## {date_dot}每日早报推荐" if date_dot else "## 每日早报推荐"
    row_line = "| " + " | ".join(
        [
            title_en,
            sanitize_md_cell(row_data.get("title_zh")) or "—",
            sanitize_md_cell(row_data.get("author")) or "—",
            sanitize_md_cell(f"每日思想早报/{topic}"),
            sanitize_md_cell(row_data.get("why")) or "每日思想早报推荐",
            sanitize_md_cell(f"来源：每日早报自动推荐；日期：{brief_date}"),
        ]
    ) + " |"
    with _file_lock:
        text = _ensure_wishlist_template(wl_path)
        existing_keys = {entry.key for entry in parse_book_list(wl_path).entries}
        if norm_text(title_en) in existing_keys:
            return False
        _atomic_write_text(wl_path, _insert_row_into_markdown(text, heading, row_line))
    return True


def _probe_zlib_status(title_en: str) -> str:
    if not title_en.strip():
        return "zh_local_only"
    client = ZlibClient()
    client.retry_waits_seconds = ()
    client.search_timeout_seconds = 15
    try:
        hits = client.search(SearchRequest(query=title_en.strip(), page=1))
        return "verified" if hits else "not_found"
    except ZlibCliError as exc:
        logger.warning("Zlib probe unavailable for '%s': %s", title_en, exc)
        return "cli_unavailable"
    except Exception as exc:
        logger.warning("Zlib probe failed for '%s': %s", title_en, exc)
        return "cli_unavailable"


def _find_existing_wishlist_row(conn: Any, title_en: str, title_zh: str) -> Optional[Dict[str, Any]]:
    norm_en = norm_text(title_en)
    norm_zh = norm_text(title_zh)
    for row in conn.execute("SELECT * FROM briefing_wishlist ORDER BY id DESC").fetchall():
        if norm_en and norm_text(row["title_en"]) == norm_en:
            return dict(row)
        if norm_zh and norm_text(row["title_zh"]) == norm_zh:
            return dict(row)
    return None


def _lookup_existing_wishlist(db_path: Path, title_en: str, title_zh: str) -> Optional[Dict[str, Any]]:
    conn = get_conn(db_path)
    try:
        return _find_existing_wishlist_row(conn, title_en, title_zh)
    finally:
        conn.close()


def _existing_reply(existing: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "ok": True,
        "already_exists": True,
        "zlib_status": existing["zlib_status"],
        "exported_to_md": bool(existing["exported_to_md"]),
        "warning": "",
    }


def _persist_wishlist_locked(db_path: Path, body: Dict[str, Any], status: str) -> Dict[str, Any]:
    title_en = str(body.get("title_en") or "").strip()[:200]
    title_zh = str(body.get("title_zh") or "").strip()[:200]
    existing = _lookup_existing_wishlist(db_path, title_en, title_zh)
    if existing:
        return _existing_reply(existing)
    warning = ""
    if title_en and len(_ASCII_LETTERS_RE.findall(title_en)) < 3:
        warning = "title_en contains fewer than 3 ASCII letters; zlibfetch booklist parser will skip it"
    exported = append_wishlist_markdown(body) if (title_en and status in ("verified", "cli_unavailable")) else False
    with write_tx(db_path) as conn:
        conn.execute(
            "INSERT INTO briefing_wishlist "
            "(title_en, title_zh, author, why, brief_date, topic, source_feed, zlib_status, exported_to_md) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                title_en,
                title_zh,
                str(body.get("author") or "").strip()[:120],
                str(body.get("why") or "").strip()[:240],
                str(body.get("brief_date") or "").strip()[:20],
                str(body.get("topic") or "").strip()[:80],
                str(body.get("source_feed") or "").strip()[:80],
                status,
                1 if exported else 0,
            ),
        )
    return {"ok": True, "already_exists": False, "zlib_status": status, "exported_to_md": exported, "warning": warning}


def add_to_briefing_wishlist(db_path: Path, body: Dict[str, Any]) -> Dict[str, Any]:
    """Deduplicate, probe Z-Library with 0 retries, persist DB row, and export Markdown when eligible."""
    title_en = str(body.get("title_en") or "").strip()[:200]
    title_zh = str(body.get("title_zh") or "").strip()[:200]
    if not title_en and not title_zh:
        raise ValueError("Either title_en or title_zh must be non-empty")
    existing = _lookup_existing_wishlist(db_path, title_en, title_zh)
    if existing:
        return _existing_reply(existing)
    status = _probe_zlib_status(title_en)
    with _add_lock:
        return _persist_wishlist_locked(db_path, body, status)


def auto_export_missing_books(db_path: Path, brief_date: str, slots: List[Dict[str, Any]]) -> int:
    """Auto-append eligible missing_books from a briefing run into the configured download list."""
    raw_items: List[Dict[str, Any]] = []
    for slot in slots or []:
        payload = slot.get("payload") or {}
        src_feed = str(((payload.get("sources") or [{}])[0]).get("feed_name") or "").strip()[:80]
        for mb in payload.get("missing_books") or []:
            title_en = str(mb.get("title_en") or "").strip()[:200]
            if len(_ASCII_LETTERS_RE.findall(title_en)) < 3:
                continue
            raw_items.append({
                "title_en": title_en,
                "title_zh": str(mb.get("title_zh") or "").strip()[:200],
                "author": str(mb.get("author") or "").strip()[:120],
                "why": str(mb.get("why") or "").strip()[:240],
                "brief_date": brief_date,
                "topic": str(slot.get("topic") or "").strip()[:80],
                "source_feed": src_feed,
            })
    if not raw_items:
        return 0
    conn = get_conn(db_path)
    try:
        lib_books = _load_candidate_library_books(conn, raw_items)
    finally:
        conn.close()
    exported_count = 0
    with _add_lock:
        for item in raw_items:
            entry = BookEntry(item["title_en"], item["title_zh"], split_authors(item["author"]))
            if lib_books and find_library_match(entry, lib_books) is not None:
                continue
            res = _persist_wishlist_locked(db_path, item, "cli_unavailable")
            if not res.get("already_exists") and res.get("exported_to_md"):
                exported_count += 1
    return exported_count


def _item_fragments(item: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    title_en = str(item.get("title_en") or "").strip()
    if title_en:
        en_tokens = [t for t in re.findall(r"[A-Za-z0-9]{3,}", title_en) if t.lower() not in _EN_STOPWORDS]
        if not en_tokens:
            en_tokens = re.findall(r"[A-Za-z0-9]{3,}", title_en)
        out.extend(en_tokens[:3])
    title_zh = str(item.get("title_zh") or "").strip()
    if title_zh:
        out.extend(re.findall(r"[\u4e00-\u9fff]{2,}", title_zh)[:3])
    return out


def _item_fts_queries(item: Dict[str, Any]) -> List[str]:
    queries: List[str] = []
    title_en = str(item.get("title_en") or "").strip()
    if title_en:
        en_tokens = [t for t in re.findall(r"[A-Za-z0-9]{3,}", title_en) if t.lower() not in _EN_STOPWORDS][:3]
        if not en_tokens:
            en_tokens = re.findall(r"[A-Za-z0-9]{3,}", title_en)[:3]
        if en_tokens:
            queries.append(" ".join(f'"{t.replace(chr(34), chr(34) * 2)}"*' for t in en_tokens[:2]))
    title_zh = str(item.get("title_zh") or "").strip()
    if title_zh:
        zh_tokens = re.findall(r"[\u4e00-\u9fff]{2,}", title_zh)[:2]
        if zh_tokens:
            queries.append(" ".join(f'"{t}"*' for t in zh_tokens))
    return queries


def _extract_title_fragments(missing_books: List[Dict[str, Any]]) -> List[str]:
    seen: List[str] = []
    for item in missing_books:
        for tok in _item_fragments(item):
            if tok not in seen:
                seen.append(tok)
    return seen[:12]


def _query_exact_and_fts(conn: Any, norms: List[str], missing_books: List[Dict[str, Any]]) -> Dict[int, LibraryBook]:
    by_id: Dict[int, LibraryBook] = {}
    if norms:
        marks = ",".join("?" for _ in norms)
        for r in conn.execute(
            f"SELECT id, title, COALESCE(subtitle, ''), COALESCE(author, '') FROM books WHERE is_deleted = 0 AND COALESCE(norm_title, '') IN ({marks})",
            norms,
        ).fetchall():
            by_id[int(r[0])] = _library_book(*r)
    for item in missing_books:
        for fts_expr in _item_fts_queries(item):
            try:
                for r in conn.execute(
                    "SELECT b.id, b.title, COALESCE(b.subtitle, ''), COALESCE(b.author, '') "
                    "FROM books b JOIN books_fts f ON f.rowid = b.id "
                    "WHERE b.is_deleted = 0 AND books_fts MATCH ? ORDER BY b.id DESC LIMIT 60",
                    (fts_expr,),
                ).fetchall():
                    by_id[int(r[0])] = _library_book(*r)
            except sqlite3.OperationalError as exc:
                logger.debug("books_fts candidate query skipped, falling back to LIKE: %s", exc)
    return by_id


def _load_candidate_library_books(conn: Any, missing_books: List[Dict[str, Any]]) -> List[LibraryBook]:
    """Query candidate books via norm_title + books_fts without full 20k+ scans on HTTP GET."""
    norms = [norm_text(raw) for item in missing_books for raw in (item.get("title_en"), item.get("title_zh")) if norm_text(raw)]
    frags = _extract_title_fragments(missing_books)
    if not norms and not frags:
        return []
    by_id = _query_exact_and_fts(conn, norms, missing_books)
    if by_id or not frags:
        return list(by_id.values())
    clauses = ["(title LIKE ? OR COALESCE(subtitle, '') LIKE ? OR COALESCE(norm_title, '') LIKE ?)" for _ in frags[:8]]
    params = [v for frag in frags[:8] for v in (f"%{frag}%", f"%{frag}%", f"%{frag.lower()}%")]
    sql = (
        "SELECT id, title, COALESCE(subtitle, ''), COALESCE(author, '') "
        f"FROM books WHERE is_deleted = 0 AND ({' OR '.join(clauses)}) ORDER BY id DESC LIMIT 120"
    )
    return [_library_book(*r) for r in conn.execute(sql, params).fetchall()]


def mark_booklist_rows_acquired(items: List[Dict[str, Any]]) -> int:
    """Annotate matching briefing rows inside the target download Markdown as 已入库."""
    keys = {norm_text(str(it.get("title_en") or "")) for it in items if norm_text(str(it.get("title_en") or ""))}
    if not keys:
        return 0
    wl_path = resolve_book_list_target()
    with _file_lock:
        if not wl_path.is_file():
            return 0
        lines = wl_path.read_text(encoding="utf-8").splitlines(keepends=True)
        in_briefing_sec = False
        updated = 0
        new_lines: List[str] = []
        for ln in lines:
            stripped = ln.strip()
            if stripped.startswith("## "):
                in_briefing_sec = "每日早报" in stripped
            if _is_book_row(stripped):
                cells = _split_row(stripped)
                en_title = _english_title_of(cells[0]) if len(cells) == BOOK_TABLE_CELL_COUNT else None
                is_briefing_row = in_briefing_sec or (len(cells) == BOOK_TABLE_CELL_COUNT and ("每日思想早报" in cells[3] or "每日早报" in cells[5]))
                if en_title and is_briefing_row and norm_text(en_title) in keys and "已入库" not in cells[5]:
                    cells[5] = "已入库" if cells[5] in ("", "—", "-") else f"{cells[5]}；已入库"
                    eol = "\n" if ln.endswith("\n") else ""
                    ln = "| " + " | ".join(cells) + " |" + eol
                    updated += 1
            new_lines.append(ln)
        if updated:
            _atomic_write_text(wl_path, "".join(new_lines))
        return updated


def _hydrate_single_missing(
    item: Dict[str, Any], lib_books: List[LibraryBook], wl_rows: List[Dict[str, Any]],
    acquired_ids: List[int], acquired_items: List[Dict[str, Any]],
) -> Dict[str, Any]:
    entry = BookEntry(
        english_title=str(item.get("title_en") or "").strip(),
        chinese_title=str(item.get("title_zh") or "").strip(),
        authors=split_authors(str(item.get("author") or "")),
    )
    matched = find_library_match(entry, lib_books) if (entry.english_title or entry.chinese_title) else None
    wl = _match_wishlist_row(wl_rows, entry.english_title, entry.chinese_title)
    wl_status = wl["zlib_status"] if wl else None
    exported = bool(wl["exported_to_md"]) if wl else False
    if matched is not None:
        wl_status = "acquired"
        if wl and wl["zlib_status"] != "acquired":
            acquired_ids.append(int(wl["id"]))
            acquired_items.append(item)
    copy_item = dict(item)
    copy_item["wishlist_status"] = wl_status
    copy_item["exported_to_md"] = exported
    copy_item["matched_book_id"] = matched.book_id if matched else None
    return copy_item


def hydrate_missing_books(db_path: Path, missing_books: List[Dict[str, Any]], conn: Any = None) -> List[Dict[str, Any]]:
    """Attach wishlist_status/exported_to_md and reconcile acquired books against library.db."""
    if not missing_books:
        return []
    own_conn = conn is None
    active_conn = get_conn(db_path) if own_conn else conn
    try:
        lib_books = _load_candidate_library_books(active_conn, missing_books)
        wl_rows = [dict(r) for r in active_conn.execute("SELECT * FROM briefing_wishlist ORDER BY id DESC").fetchall()]
    finally:
        if own_conn:
            active_conn.close()
    acquired_ids: List[int] = []
    acquired_items: List[Dict[str, Any]] = []
    hydrated = [_hydrate_single_missing(item, lib_books, wl_rows, acquired_ids, acquired_items) for item in missing_books]
    if acquired_ids:
        with write_tx(db_path) as wconn:
            marks = ",".join("?" for _ in acquired_ids)
            wconn.execute(f"UPDATE briefing_wishlist SET zlib_status = 'acquired' WHERE id IN ({marks})", acquired_ids)
        mark_booklist_rows_acquired(acquired_items)
    return hydrated


def reconcile_all_wishlist(db_path: Path = DB_PATH) -> Dict[str, int]:
    """Scan all briefing_wishlist rows against library.db and annotate acquired items in Markdown."""
    conn = get_conn(db_path)
    try:
        rows = [dict(r) for r in conn.execute("SELECT * FROM briefing_wishlist ORDER BY id DESC").fetchall()]
        pending = [r for r in rows if r["zlib_status"] != "acquired"]
        lib_books = _load_candidate_library_books(conn, pending) if pending else []
    finally:
        conn.close()
    newly_acquired_ids: List[int] = []
    all_acquired_items: List[Dict[str, Any]] = [r for r in rows if r["zlib_status"] == "acquired"]
    for row in pending:
        entry = BookEntry(row["title_en"], row["title_zh"], split_authors(row["author"]))
        if lib_books and find_library_match(entry, lib_books) is not None:
            newly_acquired_ids.append(int(row["id"]))
            all_acquired_items.append(row)
    if newly_acquired_ids:
        with write_tx(db_path) as wconn:
            marks = ",".join("?" for _ in newly_acquired_ids)
            wconn.execute(f"UPDATE briefing_wishlist SET zlib_status = 'acquired' WHERE id IN ({marks})", newly_acquired_ids)
    md_updated = mark_booklist_rows_acquired(all_acquired_items)
    return {"checked": len(pending), "acquired": len(newly_acquired_ids), "md_updated": md_updated}


def _match_wishlist_row(rows: List[Dict[str, Any]], title_en: str, title_zh: str) -> Optional[Dict[str, Any]]:
    norm_en = norm_text(title_en)
    norm_zh = norm_text(title_zh)
    for row in rows:
        if norm_en and norm_text(row.get("title_en") or "") == norm_en:
            return row
        if norm_zh and norm_text(row.get("title_zh") or "") == norm_zh:
            return row
    return None


def _run_sync_worker(db_path: Path, wl_path: Path) -> None:
    try:
        settings = load_settings(str(wl_path), state_dir=config.DATA_DIR / "briefing_zlib")
        with _file_lock:
            parsed = parse_book_list(settings.book_list_path)
        client = ZlibClient()
        settings.download_dir.mkdir(parents=True, exist_ok=True)
        store_db = StateStore(settings.state_path)
        try:
            deps = RunnerDeps(client, SearchStrategy(client), store_db, load_library_books(db_path), settings.download_dir)
            result = Runner(deps, RunOptions(DEFAULT_MAX_DOWNLOADS, DEFAULT_MAX_DOWNLOADS, False, False, False)).run(parsed.entries)
            write_report(store_db.all_records(), settings.report_path, "每日早报心愿单下载报告")
        finally:
            store_db.close()
        ingested = 0
        if count_inbox_books(settings.download_dir) > 0:
            try:
                ingested = run_ingest(load_ingest_plan())
            except SettingsError as exc:
                raise SettingsError(f"下载完成，自动入库未执行: {exc}") from exc
        with _sync_lock:
            _sync_state["last_result"] = {"processed": len(result.records), "ingested": ingested, "stop_reason": result.stop_reason or ""}
            _sync_state["last_error"] = ""
    except Exception as exc:
        logger.exception("Briefing wishlist sync worker failed")
        with _sync_lock:
            _sync_state["last_error"] = str(exc)[:300]
    finally:
        with _sync_lock:
            _sync_state["running"] = False


def _read_wishlist_ok(wl_path: Path) -> bool:
    with _file_lock:
        if not wl_path.is_file():
            return False
        try:
            return UNRECOGNISED_SECTION_HEADING in wl_path.read_text(encoding="utf-8")
        except OSError:
            return False


def start_wishlist_sync(db_path: Path = DB_PATH) -> Dict[str, Any]:
    """Validate preflight configuration and launch isolated background zlibfetch+ingest sync."""
    runtime_cfg = config.load_runtime_config(config.CONFIG_PATH)
    configured_path(runtime_cfg, DOWNLOAD_DIR_KEY)
    wl_path = resolve_book_list_target()
    if not _read_wishlist_ok(wl_path):
        raise ValueError(f"briefing_wishlist_malformed: missing file or {UNRECOGNISED_SECTION_HEADING} anchor in {wl_path}")
    with _sync_lock:
        if _sync_state["running"]:
            raise RuntimeError("briefing_sync_conflict")
        _sync_state["running"] = True
        _sync_state["last_error"] = ""
    try:
        threading.Thread(target=_run_sync_worker, args=(db_path, wl_path), daemon=True).start()
    except Exception:
        with _sync_lock:
            _sync_state["running"] = False
        raise
    return {"ok": True, "status": "running"}
