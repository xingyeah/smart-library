"""Takes what sits in the zlib inbox through the library's standard intake.

Stage 1 (classify, rename, file into NN_分类, write the catalog), stage 2 (ingest, enrich, vectors) and the title
translation that gives an English book its `中文 (English)` name. Every step can be repeated: a failed run is
finished by running it again.
"""

import os
import shutil
import sqlite3
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List

import config
from catalog_sync import CATALOG_CSV_PATH, CATALOG_XLSX_PATH
from zlibfetch.settings import DOWNLOAD_DIR_KEY, configured_path

BACKEND_DIR = Path(config.BASE_DIR) / "backend"
BACKUP_DIR = Path(config.BASE_DIR) / "backups"
INGEST_DEST_KEY = "zlib_ingest_dest_dir"
DEEPSEEK_KEY_VARIABLE = "DEEPSEEK_API_KEY"
SQLITE_TIMEOUT_SECONDS = 60
TRANSLATE_WORKERS = "8"
PRE_INGEST_BACKUPS_KEPT = 3  # each set is ~390 MB (database plus two catalogs) and nothing else removes them

# Books the title translation has not seen and that still lack a Chinese name
REGISTER_TITLES_SQL = (
    "INSERT INTO title_repair (book_id, old_title, en_title, en_source) "
    "SELECT id, title, title, 'current_title' FROM books "
    "WHERE id > ? AND is_deleted = 0 AND title NOT GLOB '*[一-龥]*' ON CONFLICT(book_id) DO NOTHING"
)
PENDING_TITLES_SQL = "SELECT COUNT(*) FROM title_repair WHERE status IN ('planned', 'translated', 'english_only')"


class IngestError(RuntimeError):
    """An intake step failed; the message names the step. Running ingest again resumes it."""


StepRunner = Callable[[List[str]], int]


@dataclass
class IngestPlan:
    inbox_dir: Path
    dest_dir: Path
    library_db_path: Path


def run_step(command: List[str]) -> int:
    return subprocess.run(command, cwd=config.BASE_DIR, check=False).returncode


def load_ingest_plan() -> IngestPlan:
    runtime_config = config.load_runtime_config(config.CONFIG_PATH)
    return IngestPlan(
        inbox_dir=configured_path(runtime_config, DOWNLOAD_DIR_KEY),
        dest_dir=configured_path(runtime_config, INGEST_DEST_KEY),
        library_db_path=config.DB_PATH,
    )


def _script(name: str, *arguments: str) -> List[str]:
    return [sys.executable, "-u", str(BACKEND_DIR / name), *arguments]


def count_inbox_books(inbox_dir: Path) -> int:
    """Book files waiting in the inbox, hidden files and folders left out like stage 1 leaves them out."""
    if not inbox_dir.is_dir():
        return 0
    suffixes = {suffix.lower() for suffix in config.SUPPORTED_EXTENSIONS}
    return sum(
        1
        for path in inbox_dir.rglob("*")
        if path.is_file() and path.suffix.lower() in suffixes and not any(part.startswith((".", "_")) for part in path.relative_to(inbox_dir).parts)
    )


def back_up_library(plan: IngestPlan) -> Path:
    """Copy of library.db plus the two catalog files; the database goes through sqlite so the live copy stays consistent."""
    BACKUP_DIR.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    database_copy = BACKUP_DIR / f"library.db.bak-{stamp}-pre-ingest"
    source = sqlite3.connect(plan.library_db_path, timeout=SQLITE_TIMEOUT_SECONDS)
    target = sqlite3.connect(database_copy)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    for catalog in (CATALOG_CSV_PATH, CATALOG_XLSX_PATH):
        if catalog.exists():
            shutil.copy2(catalog, BACKUP_DIR / f"{catalog.stem}.bak-{stamp}-pre-ingest{catalog.suffix}")
    _prune_pre_ingest_backups()
    return database_copy


def _prune_pre_ingest_backups() -> None:
    """Keep the newest PRE_INGEST_BACKUPS_KEPT sets; a set is every file carrying one run's timestamp."""
    stamps = sorted(p.name[len("library.db.bak-"):-len("-pre-ingest")] for p in BACKUP_DIR.glob("library.db.bak-*-pre-ingest"))
    for stamp in stamps[:-PRE_INGEST_BACKUPS_KEPT]:
        for old in BACKUP_DIR.glob(f"*.bak-{stamp}-pre-ingest*"):
            old.unlink()


def _highest_book_id(db_path: Path) -> int:
    connection = sqlite3.connect(db_path, timeout=SQLITE_TIMEOUT_SECONDS)
    try:
        return connection.execute("SELECT COALESCE(MAX(id), 0) FROM books").fetchone()[0]
    finally:
        connection.close()


def _register_new_titles(db_path: Path, highest_id_before: int) -> int:
    """Queues the books stage 2 just added; returns how many titles are now waiting for translation."""
    connection = sqlite3.connect(db_path, timeout=SQLITE_TIMEOUT_SECONDS)
    try:
        connection.execute(REGISTER_TITLES_SQL, (highest_id_before,))
        connection.commit()
        return connection.execute(PENDING_TITLES_SQL).fetchone()[0]
    finally:
        connection.close()


def _require_step(run: StepRunner, name: str, command: List[str]) -> None:
    exit_code = run(command)
    if exit_code != 0:
        raise IngestError(f"{name} failed with exit code {exit_code}; run ingest again to resume")


def run_ingest(plan: IngestPlan, run: StepRunner = run_step, log: Callable[[str], None] = print) -> int:
    """Runs the three intake steps; returns how many books the inbox held. Raises IngestError when a step fails."""
    if not os.environ.get(DEEPSEEK_KEY_VARIABLE):
        raise IngestError(f"{DEEPSEEK_KEY_VARIABLE} is not set: run through `zsh -ic '...'` so ~/.zshrc is loaded")
    waiting = count_inbox_books(plan.inbox_dir)
    log(f"{waiting} books in the inbox")
    if waiting:
        log(f"backup: {back_up_library(plan)}")
        log("== stage 1: classify, rename, file, catalog")
        _require_step(run, "stage 1", _script("stage1_organize.py", str(plan.inbox_dir), "--dest", str(plan.dest_dir), "--source-name", plan.dest_dir.name))
    highest_id_before = _highest_book_id(plan.library_db_path)
    log("== stage 2: ingest, enrich, vectors")
    _require_step(run, "stage 2", _script("update_pipeline.py", "--sync-vectors"))
    pending_titles = _register_new_titles(plan.library_db_path, highest_id_before)
    log(f"== titles: {pending_titles} waiting for a 中文 (English) name")
    if not pending_titles:
        return waiting
    _require_step(run, "title translation", _script("repair_titles.py", "translate", "--workers", TRANSLATE_WORKERS))
    _require_step(run, "title apply", _script("repair_titles.py", "apply"))
    return waiting
