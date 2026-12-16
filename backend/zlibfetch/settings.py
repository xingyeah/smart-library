"""Where the wishlist, the download folder and the state live on this machine, from local/config.json."""

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import config

STATE_FILE_NAME = "zlib_state.sqlite"
REPORT_FILE_NAME = "zlib_report.md"
DRY_RUN_REPORT_FILE_NAME = "zlib_dry_run_report.md"
BOOK_LIST_KEY = "book_list_path"
DOWNLOAD_DIR_KEY = "zlib_download_dir"


class SettingsError(ValueError):
    """A required setting is missing; the message names the key and the config file to add it to."""


@dataclass
class Settings:
    book_list_path: Path
    download_dir: Path
    library_db_path: Path
    state_path: Path
    report_path: Path
    dry_run_report_path: Path


def configured_path(runtime_config: dict, key: str) -> Path:
    raw = runtime_config.get(key)
    if not raw:
        raise SettingsError(f"set {key!r} in {config.CONFIG_PATH}")
    return Path(str(raw)).expanduser().resolve()


def load_settings(book_list_override: Optional[str] = None, state_dir: Optional[Path] = None) -> Settings:
    runtime_config = config.load_runtime_config(config.CONFIG_PATH)
    book_list_path = Path(book_list_override).expanduser().resolve() if book_list_override else configured_path(runtime_config, BOOK_LIST_KEY)
    if not book_list_path.is_file():
        raise SettingsError(f"wishlist file not found: {book_list_path} (a symlink may be dangling)")
    resolved_state_dir = state_dir.expanduser().resolve() if state_dir is not None else config.DATA_DIR
    resolved_state_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        book_list_path=book_list_path,
        download_dir=configured_path(runtime_config, DOWNLOAD_DIR_KEY),
        library_db_path=config.DB_PATH,
        state_path=resolved_state_dir / STATE_FILE_NAME,
        report_path=resolved_state_dir / REPORT_FILE_NAME,
        dry_run_report_path=resolved_state_dir / DRY_RUN_REPORT_FILE_NAME,
    )
