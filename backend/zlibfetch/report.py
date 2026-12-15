"""Human-readable report of every wishlist book by outcome."""

from collections import Counter
from pathlib import Path
from typing import Any, Dict, List

from zlibfetch.state import (
    STATUS_DOWNLOADED, STATUS_FAILED, STATUS_IN_LIBRARY, STATUS_MAYBE_IN_LIBRARY, STATUS_NEEDS_REVIEW,
    STATUS_NOT_FOUND, STATUS_NOT_IN_LIBRARY, STATUS_PLANNED, StateRecord,
)

# Sections in reading order: what needs the reader's decision comes before what is settled
_SECTIONS = [
    (STATUS_NEEDS_REVIEW, "待确认（候选不够确定，未下载）"),
    (STATUS_MAYBE_IN_LIBRARY, "疑似已有（书名命中，作者不符，未下载）"),
    (STATUS_NOT_IN_LIBRARY, "已确认不是库内那本（等待搜索）"),
    (STATUS_FAILED, "下载失败"),
    (STATUS_NOT_FOUND, "zlib 没找到"),
    (STATUS_PLANNED, "试运行：将会下载"),
    (STATUS_DOWNLOADED, "已下载"),
    (STATUS_IN_LIBRARY, "图书馆已有"),
]


def _candidate_line(candidate: Dict[str, Any]) -> str:
    size_mb = candidate["size_bytes"] / (1024 * 1024)
    authors = ", ".join(candidate["authors"]) or "?"
    return (
        f"  - `{candidate['zlib_id']}` {candidate['name']} — {authors} "
        f"({candidate['year'] or '?'}, {candidate['extension']}, {size_mb:.1f} MB)"
    )


def _record_lines(record: StateRecord) -> List[str]:
    authors = ", ".join(record.authors) or "（清单无作者）"
    lines = [f"- **{record.english_title}** — {authors}"]
    if record.library_book:
        lines.append(f"  - 库内：{record.library_book}")
    if record.file_path:
        lines.append(f"  - 文件：{record.file_path}")
    if record.chosen:
        lines.append(_candidate_line(record.chosen).replace("  - ", "  - 选中：", 1))
    if record.note:
        lines.append(f"  - 备注：{record.note}")
    lines.extend(_candidate_line(candidate) for candidate in record.review)
    return lines


def write_report(records: List[StateRecord], path: Path, heading: str) -> None:
    """Writes the report atomically enough for a reader: whole file in one call."""
    counts = Counter(record.status for record in records)
    lines = [f"# {heading}", "", "、".join(f"{title.split('（')[0]} {counts.get(status, 0)}" for status, title in _SECTIONS), ""]
    for status, title in _SECTIONS:
        group = [record for record in records if record.status == status]
        if not group:
            continue
        lines += [f"## {title}（{len(group)}）", ""]
        for record in group:
            lines += _record_lines(record)
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
