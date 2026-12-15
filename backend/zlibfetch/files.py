"""Checking a downloaded file and moving it to its final, readable name."""

import re
import shutil
import zipfile
from pathlib import Path

from zlibfetch.booklist import BookEntry
from zlibfetch.candidates import FORMAT_PRIORITY

MIN_FILE_BYTES = 10 * 1024
MAX_STEM_CHARS = 120
MAX_AUTHOR_CHARS = 40
TITLE_AUTHOR_SEPARATOR = " - "
UNKNOWN_AUTHOR_LABEL = "Unknown"
EPUB_MIMETYPE_MEMBER = "mimetype"
PDF_SIGNATURE = b"%PDF"
MOBI_SIGNATURE = b"BOOKMOBI"
MOBI_SIGNATURE_OFFSET = 60
_FORBIDDEN_NAME_CHARS = re.compile(r"[\\/:*?\"<>|\x00-\x1f]+")


class InvalidDownloadError(ValueError):
    """The saved file is not a usable e-book; the message names the file and what is wrong."""


def _check_signature(path: Path, extension: str) -> None:
    if extension == "epub":
        if not zipfile.is_zipfile(path) or EPUB_MIMETYPE_MEMBER not in zipfile.ZipFile(path).namelist():
            raise InvalidDownloadError(f"{path.name}: not an EPUB (no zip with a mimetype entry)")
        return
    with path.open("rb") as handle:
        head = handle.read(MOBI_SIGNATURE_OFFSET + len(MOBI_SIGNATURE))
    if extension == "pdf" and not head.startswith(PDF_SIGNATURE):
        raise InvalidDownloadError(f"{path.name}: not a PDF (missing %PDF header)")
    if extension in ("mobi", "azw3") and head[MOBI_SIGNATURE_OFFSET:] != MOBI_SIGNATURE:
        raise InvalidDownloadError(f"{path.name}: not a MOBI/AZW3 file (missing BOOKMOBI header)")


def validate_ebook(path: Path) -> str:
    """Returns the file's extension without the dot. Raises InvalidDownloadError for a bad file."""
    extension = path.suffix.lower().lstrip(".")
    if extension not in FORMAT_PRIORITY:
        raise InvalidDownloadError(f"{path.name}: unexpected format {extension!r}")
    size = path.stat().st_size
    if size < MIN_FILE_BYTES:
        raise InvalidDownloadError(f"{path.name}: only {size} bytes")
    try:
        _check_signature(path, extension)
    except zipfile.BadZipFile as exc:
        raise InvalidDownloadError(f"{path.name}: corrupt zip: {exc}") from exc
    return extension


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", _FORBIDDEN_NAME_CHARS.sub(" ", text)).strip(" ._")


def book_file_stem(entry: BookEntry) -> str:
    """'<English title> - <authors>' with characters filesystems reject removed. Only the title is cut when too long:
    the library's filename parser needs the author after the separator."""
    authors = _clean(", ".join(entry.authors) or UNKNOWN_AUTHOR_LABEL)[:MAX_AUTHOR_CHARS].strip(" ._")
    title_room = MAX_STEM_CHARS - len(authors) - len(TITLE_AUTHOR_SEPARATOR)
    title = _clean(entry.english_title)[:title_room].strip(" ._")
    return f"{title}{TITLE_AUTHOR_SEPARATOR}{authors}"


def install_download(saved: Path, entry: BookEntry, target_dir: Path) -> Path:
    """Validates `saved` and moves it to `target_dir`, then removes its partial folder. A file already there is kept."""
    partial_dir = saved.parent
    try:
        extension = validate_ebook(saved)
        final_path = target_dir / f"{book_file_stem(entry)}.{extension}"
        if final_path.exists():
            raise InvalidDownloadError(f"{final_path.name} already exists in {target_dir}")
        saved.replace(final_path)
        return final_path
    finally:
        shutil.rmtree(partial_dir, ignore_errors=True)
