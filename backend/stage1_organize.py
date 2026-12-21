"""High-concurrency stage-1 disk organizer: parse, LLM-classify, rename, move, and update catalog."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from catalog_sync import (  # noqa: E402
    CATALOG_CSV_PATH,
    CATALOG_XLSX_PATH,
    _read_existing_csv,
    _write_csv_atomic,
    write_minimal_xlsx,
)
from config import DATA_DIR, SUPPORTED_EXTENSIONS  # noqa: E402
import deepseek_client as ds  # noqa: E402
from enricher import classify_book_category  # noqa: E402
from parser import parse_ebook  # noqa: E402
from search.hanzi import preserve_script  # noqa: E402

logger = logging.getLogger("stage1_organize")

CANONICAL_CATEGORIES: Tuple[Tuple[str, str], ...] = (
    ("01", "数学与统计"),
    ("02", "人工智能与技术"),
    ("03", "商业管理与创投"),
    ("04", "销售与市场营销"),
    ("05", "金融与经济学"),
    ("06", "产品与UX设计"),
    ("07", "历史与地缘政治"),
    ("08", "社科政治与法律"),
    ("09", "心理学与脑科学"),
    ("10", "哲学宗教与通识"),
    ("11", "文学小说与艺术"),
    ("12", "自然科学与健康"),
    ("13", "人物传记与回忆录"),
    ("14", "个人成长与生活"),
)
CATEGORY_BY_CODE: Dict[str, str] = dict(CANONICAL_CATEGORIES)
CATEGORY_BY_NAME: Dict[str, str] = {name: code for code, name in CANONICAL_CATEGORIES}
CACHE_PATH = DATA_DIR / "stage1_llm_cache.json"
_CAT_DIR_RE = re.compile(r"^\d{2}_")
_UNSAFE_FILE_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
_CATEGORY_PROMPT = "、".join(f"{c}:{n}" for c, n in CANONICAL_CATEGORIES)
_SYSTEM_PROMPT = (
    "你是电子书编目专家。按每本书的元数据归入唯一一个分类，并规范命名与简介。\n"
    f"分类必须严格从以下14个选一：{_CATEGORY_PROMPT}\n"
    "要求：\n"
    "- cat_code: 两位编号(01-14)\n"
    "- category: 对应中文分类全名\n"
    "- clean_name: 去掉水印/网站后缀/促销语，保留原简繁体；格式为 `书名 (作者)` 或中英对照 `英文原名 (作者) (中文名)`\n"
    "- summary: 30-75字客观精准内容简介，禁止营销套话（如必读、经典、深入浅出等）\n"
    "- pub_year: 4位出版年份，未知留空\n"
    '只输出json：{"books":[{"id":0,"cat_code":"07","category":"历史与地缘政治","clean_name":"书名 (作者)","summary":"…","pub_year":"2024"}]}'
)


@dataclass
class Stage1Config:
    inbox_dir: Path
    dest_dir: Path
    source_name: str = "微信读书"
    batch_size: int = 15
    workers: int = 16
    parse_workers: int = 12
    dry_run: bool = False
    skip_xlsx: bool = False
    run_stage2: bool = False


def resolve_category(raw_code: str, raw_name: str, fallback_book: Optional[Dict[str, Any]] = None) -> Tuple[str, str]:
    """Resolve canonical (cat_code, category_name) from LLM output or rule fallback."""
    code = re.sub(r"\D", "", str(raw_code or "")).zfill(2) if re.search(r"\d", str(raw_code or "")) else ""
    if code in CATEGORY_BY_CODE:
        return code, CATEGORY_BY_CODE[code]
    name = re.sub(r"^\d+_", "", str(raw_name or "").strip())
    if name in CATEGORY_BY_NAME:
        return CATEGORY_BY_NAME[name], name
    for k, v in CATEGORY_BY_NAME.items():
        if k in name or name in k:
            return v, k
    if fallback_book:
        cat, _ = classify_book_category(
            fallback_book.get("title", ""),
            fallback_book.get("subtitle", ""),
            fallback_book.get("author", ""),
            fallback_book.get("tags") or [],
            fallback_book.get("raw_description", ""),
            fallback_book.get("toc") or [],
        )
        return CATEGORY_BY_NAME.get(cat, "14"), cat
    return "14", "个人成长与生活"


def _discover_inbox_files(inbox_dir: Path) -> List[Path]:
    files: List[Path] = []
    for root, dirnames, filenames in os.walk(inbox_dir):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith((".", "_")) and not _CAT_DIR_RE.match(d))
        for fn in sorted(filenames):
            if fn.startswith("."):
                continue
            p = Path(root) / fn
            if p.suffix.lower() in SUPPORTED_EXTENSIONS:
                files.append(p)
    return files


def _parse_one_book(idx: int, file_path: Path, source_name: str) -> Dict[str, Any]:
    parsed = parse_ebook(str(file_path), source_name=source_name)
    llm_item = {
        "id": idx,
        "filename": file_path.stem[:100],
        "title": (parsed.get("title") or file_path.stem)[:80],
        "author": (parsed.get("author") or "")[:50],
        "desc": (parsed.get("raw_description") or "")[:180],
        "toc": [str(t)[:40] for t in (parsed.get("toc") or [])[:6]],
    }
    return {"idx": idx, "path": file_path, "parsed": parsed, "llm_item": llm_item}


def _parse_books_parallel(files: List[Path], source_name: str, workers: int) -> List[Dict[str, Any]]:
    records: List[Optional[Dict[str, Any]]] = [None] * len(files)
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(files)))) as pool:
        futures = {pool.submit(_parse_one_book, i, p, source_name): i for i, p in enumerate(files)}
        for fut in as_completed(futures):
            idx = futures[fut]
            try:
                records[idx] = fut.result()
            except Exception as exc:
                logger.warning("Parse failed for %s: %s", files[idx], exc)
    return [r for r in records if r is not None]


def _load_cache(cache_path: Path) -> Dict[str, Dict[str, str]]:
    if not cache_path.exists():
        return {}
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        logger.warning("Failed reading stage1 cache %s: %s", cache_path, exc)
        return {}


def _save_cache(cache_path: Path, cache: Dict[str, Dict[str, str]]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, cache_path)


def _fallback_classified_entry(rec: Dict[str, Any]) -> Dict[str, str]:
    parsed = rec["parsed"]
    code, cat = resolve_category("", "", parsed)
    title = parsed.get("title") or rec["path"].stem
    author = parsed.get("author") or ""
    clean_name = f"{title} ({author})" if author and author != "未知作者" else title
    return {
        "cat_code": code,
        "category": cat,
        "clean_name": clean_name[:90],
        "summary": (parsed.get("raw_description") or "")[:120],
        "pub_year": parsed.get("pub_year") or "",
    }


def _parse_llm_batch_response(
    out: Dict[str, Any], by_idx: Dict[int, Dict[str, Any]]
) -> Dict[int, Dict[str, str]]:
    results: Dict[int, Dict[str, str]] = {}
    for item in out.get("books") or []:
        idx = int(item.get("id", -1))
        if idx not in by_idx:
            continue
        code, cat = resolve_category(item.get("cat_code", ""), item.get("category", ""), by_idx[idx]["parsed"])
        raw_clean = str(item.get("clean_name") or "").strip() or by_idx[idx]["path"].stem
        script_ref = (
            f"{by_idx[idx]['path'].stem} "
            f"{by_idx[idx]['parsed'].get('title') or ''} "
            f"{by_idx[idx]['parsed'].get('author') or ''}"
        )
        results[idx] = {
            "cat_code": code,
            "category": cat,
            "clean_name": preserve_script(raw_clean, script_ref, fallback=by_idx[idx]["path"].stem),
            "summary": str(item.get("summary") or "").strip(),
            "pub_year": str(item.get("pub_year") or "").strip()[:4],
        }
    for idx, rec in by_idx.items():
        results.setdefault(idx, _fallback_classified_entry(rec))
    return results


def _classify_batch(batch_recs: List[Dict[str, Any]], retries: int = 3) -> Dict[int, Dict[str, str]]:
    payload = json.dumps({"books": [r["llm_item"] for r in batch_recs]}, ensure_ascii=False)
    by_idx = {r["idx"]: r for r in batch_recs}
    for attempt in range(retries):
        try:
            out, _ = ds.chat_json(
                [{"role": "system", "content": _SYSTEM_PROMPT}, {"role": "user", "content": payload}],
                thinking=False,
                max_tokens=4000,
                timeout=90.0,
                feature="stage1_organize",
            )
            return _parse_llm_batch_response(out, by_idx)
        except Exception as exc:
            wait = 2**attempt * 2
            logger.warning("Stage1 LLM batch retry (%d/%d): %s", attempt + 1, retries, exc)
            time.sleep(wait)
    return {idx: _fallback_classified_entry(rec) for idx, rec in by_idx.items()}


def _merge_batch_results(
    batch_recs: List[Dict[str, Any]],
    batch_res: Dict[int, Dict[str, str]],
    results: Dict[int, Dict[str, str]],
    cache: Dict[str, Dict[str, str]],
) -> None:
    for rec in batch_recs:
        entry = batch_res[rec["idx"]]
        results[rec["idx"]] = entry
        fhash = rec["parsed"].get("file_hash") or ""
        if fhash:
            cache[fhash] = entry


def classify_books(
    parsed_books: List[Dict[str, Any]], cfg: Stage1Config, cache_path: Path = CACHE_PATH
) -> Dict[int, Dict[str, str]]:
    """Classify parsed books concurrently with hash cache resume."""
    cache = _load_cache(cache_path)
    results: Dict[int, Dict[str, str]] = {}
    todo: List[Dict[str, Any]] = []
    for rec in parsed_books:
        fhash = rec["parsed"].get("file_hash") or ""
        if fhash and fhash in cache:
            results[rec["idx"]] = cache[fhash]
        else:
            todo.append(rec)
    if not todo:
        return results

    batches = [todo[i : i + cfg.batch_size] for i in range(0, len(todo), cfg.batch_size)]
    t0, done, total = time.time(), len(results), len(parsed_books)
    with ThreadPoolExecutor(max_workers=max(1, min(cfg.workers, len(batches)))) as pool:
        futures = {pool.submit(_classify_batch, b): b for b in batches}
        for fut in as_completed(futures):
            _merge_batch_results(futures[fut], fut.result(), results, cache)
            done += len(futures[fut])
            rate = done / max(0.1, time.time() - t0)
            print(f"[stage1] LLM classified {done}/{total} ({rate:.1f} books/s)", flush=True)
    _save_cache(cache_path, cache)
    return results


def _build_target_path(dest_dir: Path, meta: Dict[str, str], ext: str, file_hash: str) -> Path:
    cat_folder = f"{meta['cat_code']}_{meta['category']}"
    stem = _UNSAFE_FILE_RE.sub("_", meta["clean_name"]).strip(" ._")[:110] or "未命名"
    target_dir = dest_dir / cat_folder
    candidate = target_dir / f"{stem}{ext}"
    if candidate.exists():
        candidate = target_dir / f"{stem} [{file_hash[:6]}]{ext}"
    # Same name, category, extension and hash prefix again: shutil.move would overwrite the archived copy
    counter = 2
    while candidate.exists():
        candidate = target_dir / f"{stem} [{file_hash[:6]}-{counter}]{ext}"
        counter += 1
    return candidate


def _move_book_file(src: Path, dst: Path, dry_run: bool) -> Path:
    if dry_run or src.resolve() == dst.resolve():
        return dst
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return dst


def _update_catalog_files(
    entries: List[Dict[str, str]],
    skip_xlsx: bool = False,
    csv_path: Path = CATALOG_CSV_PATH,
    xlsx_path: Path = CATALOG_XLSX_PATH,
) -> Dict[str, int]:
    rows = _read_existing_csv(csv_path)
    by_name = {r["电子书文件名"]: r for r in rows}
    max_seq = max((int(r["全局序号"]) for r in rows if r["全局序号"].isdigit()), default=0)
    updated = appended = 0
    for ent in entries:
        existing = by_name.get(ent["电子书文件名"])
        if existing:
            existing.update(ent)
            updated += 1
        else:
            max_seq += 1
            row = {"全局序号": str(max_seq), **ent}
            rows.append(row)
            by_name[ent["电子书文件名"]] = row
            appended += 1
    _write_csv_atomic(rows, csv_path)
    if not skip_xlsx:
        write_minimal_xlsx(rows, xlsx_path)
    return {"updated": updated, "appended": appended, "total": len(rows)}


def run_stage1(cfg: Stage1Config, cache_path: Path = CACHE_PATH) -> Dict[str, Any]:
    """Execute stage-1 parsing, concurrent LLM classification, file move, and catalog update."""
    t0 = time.time()
    files = _discover_inbox_files(cfg.inbox_dir)
    if not files:
        return {"discovered": 0, "moved": 0, "elapsed_sec": 0.0}

    parsed_books = _parse_books_parallel(files, cfg.source_name, cfg.parse_workers)
    classified = classify_books(parsed_books, cfg, cache_path=cache_path)

    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    catalog_entries: List[Dict[str, str]] = []
    moved = 0
    for rec in parsed_books:
        meta = classified[rec["idx"]]
        src: Path = rec["path"]
        dst = _build_target_path(cfg.dest_dir, meta, src.suffix.lower(), rec["parsed"].get("file_hash", ""))
        final_path = _move_book_file(src, dst, cfg.dry_run)
        if not cfg.dry_run:
            moved += 1
        catalog_entries.append({
            "分类编号": meta["cat_code"],
            "分类名称": meta["category"],
            "电子书文件名": final_path.name,
            "文件格式": src.suffix.lstrip(".").upper(),
            "出版年份": meta["pub_year"],
            "书库来源": cfg.source_name,
            "核心内容简要介绍": meta["summary"],
            "简介来源": "xlsx_curated",
            "简介更新时间": stamp,
        })

    cat_res = _update_catalog_files(catalog_entries, skip_xlsx=cfg.skip_xlsx) if not cfg.dry_run else {}
    elapsed = round(time.time() - t0, 2)
    return {"discovered": len(files), "parsed": len(parsed_books), "moved": moved, "catalog": cat_res, "elapsed_sec": elapsed}


def main() -> None:
    ap = argparse.ArgumentParser(description="阶段一高速磁盘整理（并发LLM分类 + 归档 + 目录同步）")
    ap.add_argument("inbox_dir", type=Path, help="待整理源目录")
    ap.add_argument("--dest", type=Path, default=None, help="分类归档根目录（默认与 inbox_dir 相同）")
    ap.add_argument("--source-name", default="微信读书", help="书库来源名称")
    ap.add_argument("--batch-size", type=int, default=15, help="每次 LLM 请求批大小")
    ap.add_argument("--workers", type=int, default=16, help="LLM 并发线程数")
    ap.add_argument("--dry-run", action="store_true", help="仅分类预览，不移动文件或写目录")
    ap.add_argument("--skip-xlsx", action="store_true", help="仅写 CSV，跳过较慢的 XLSX 压缩")
    ap.add_argument("--run-stage2", action="store_true", help="完成后自动触发阶段二入库")
    args = ap.parse_args()

    cfg = Stage1Config(
        inbox_dir=args.inbox_dir,
        dest_dir=args.dest or args.inbox_dir,
        source_name=args.source_name,
        batch_size=args.batch_size,
        workers=args.workers,
        dry_run=args.dry_run,
        skip_xlsx=args.skip_xlsx,
        run_stage2=args.run_stage2,
    )
    res = run_stage1(cfg)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if args.run_stage2 and not args.dry_run:
        import update_pipeline

        sys.argv = [sys.argv[0]]
        update_pipeline.main()


if __name__ == "__main__":
    main()
