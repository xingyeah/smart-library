from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
import fcntl
import hashlib
import json
import logging
import os
import queue
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Tuple

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

ENCODE_SUB_BATCH = 4
BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

from database import get_conn
from semantic_models import (
    BGE_M3_ONNX,
    BGE_M3_TOKENIZER,
    BGE_VEC_META_PATH,
    BGE_VEC_NPY_PATH,
    EMBED_DIM,
    get_bge_engine,
    load_vectors_for_meta,
    vector_file_stamp,
)

logger = logging.getLogger("build_bge_index")

EMBED_MAX_LENGTH = 512
PASSAGE_SCHEMA_VERSION = 2
SUMMARY_MAX_CHARS = 360
CORE_POINTS_MAX_CHARS = 180
TOC_MAX_CHARS = 80
MAX_KEYWORDS = 8
MAX_CORE_POINTS = 4
# Pirate-scan promo lines in some tables of contents ('公众号首页回复书名…', '加微信【…】免费领取'); chapter titles
# that merely name WeChat ('微信打败米聊') must stay.
TOC_AD_LINE = re.compile(
    r"公众号.{0,12}(回复|留言|搜索|关注)|加微信|微信[号:：【\[]|免费领取|下载地址|每日发布新书|收藏了.{0,10}电子书"
)
TOC_ENTRY_SEPARATOR = " | "

_worker_session = None
_worker_tokenizer = None
_worker_input_names: List[str] = []


def _create_worker_session() -> Tuple[ort.InferenceSession, List[str], Tokenizer]:
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 1
    opts.inter_op_num_threads = 1
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess = ort.InferenceSession(str(BGE_M3_ONNX), sess_options=opts, providers=["CPUExecutionProvider"])
    in_names = [inp.name for inp in sess.get_inputs()]
    tok = Tokenizer.from_file(str(BGE_M3_TOKENIZER))
    tok.enable_truncation(max_length=EMBED_MAX_LENGTH)
    tok.enable_padding(pad_id=1, pad_token="<pad>")
    return sess, in_names, tok


def _run_session_batch(
    sess_bundle: Tuple[ort.InferenceSession, List[str], Tokenizer],
    batch: List[Tuple[int, str]],
) -> Tuple[List[int], np.ndarray]:
    sess, in_names, tok = sess_bundle
    indices = [p[0] for p in batch]
    texts = [p[1] if p[1].strip() else " " for p in batch]
    encoded = tok.encode_batch(texts)
    input_ids = np.array([e.ids for e in encoded], dtype=np.int64)
    attention_mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
    feeds = {"input_ids": input_ids, "attention_mask": attention_mask}
    if "token_type_ids" in in_names:
        feeds["token_type_ids"] = np.zeros_like(input_ids, dtype=np.int64)
    outputs = sess.run(None, feeds)
    vec = next(
        (o.astype(np.float32) for o in outputs if isinstance(o, np.ndarray) and o.ndim == 2 and o.shape[1] == EMBED_DIM),
        None,
    )
    if vec is None:
        vec = outputs[0].astype(np.float32)[:, 0, :]
    norms = np.maximum(np.linalg.norm(vec, axis=1, keepdims=True), 1e-12)
    return indices, vec / norms


def _print_encode_progress(done: int, total: int, t0: float) -> None:
    rate = done / max(0.1, time.time() - t0)
    eta = (total - done) / max(0.1, rate)
    print(
        f"  [bge-m3 并行编码进度] {done}/{total} ({round(done*100/total, 1)}%) | 速度: {round(rate, 1)} 本/秒 | 预计剩余: {round(eta, 1)}s",
        flush=True,
    )


def _collect_encoded(futures: List[Any], total: int, t0: float) -> List[Tuple[List[int], np.ndarray]]:
    results: List[Tuple[List[int], np.ndarray]] = []
    done = 0
    for fut in as_completed(futures):
        res = fut.result()
        results.append(res)
        done += len(res[0])
        if done == total or done % 40 < ENCODE_SUB_BATCH:
            _print_encode_progress(done, total, t0)
    return results


def _encode_parallel_sessions(paired_missing: List[Tuple[int, str]], t0: float) -> List[Tuple[List[int], np.ndarray]]:
    """Encode missing passages across multi-session threads using longest-first scheduling."""
    sorted_pairs = sorted(paired_missing, key=lambda x: len(x[1]))
    batches = [sorted_pairs[s : s + ENCODE_SUB_BATCH] for s in range(0, len(sorted_pairs), ENCODE_SUB_BATCH)]
    batches.reverse()  # longest-first eliminates straggler tail latency

    max_workers = min(8, os.cpu_count() or 4, len(batches))
    sess_pool: queue.Queue = queue.Queue()
    for _ in range(max_workers):
        sess_pool.put(_create_worker_session())

    def _work(batch: List[Tuple[int, str]]) -> Tuple[List[int], np.ndarray]:
        bundle = sess_pool.get()
        try:
            return _run_session_batch(bundle, batch)
        finally:
            sess_pool.put(bundle)

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(_work, b) for b in batches]
        try:
            return _collect_encoded(futures, len(sorted_pairs), t0)
        finally:  # after Ctrl-C or an error, leaving the pool would otherwise wait for every queued batch
            pool.shutdown(wait=False, cancel_futures=True)


def _row_str(row: Any, key: str) -> str:
    try:
        val = row[key]
    except (KeyError, IndexError, TypeError):
        return ""
    return str(val).strip() if val is not None else ""


def _parse_json_list(raw: str) -> List[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except Exception:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(x).strip() for x in parsed if str(x or "").strip()]


def compute_passage_hash(passage: str) -> str:
    payload = f"v{PASSAGE_SCHEMA_VERSION}:{EMBED_MAX_LENGTH}:{passage}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def strip_toc_ads(toc_text: str) -> str:
    """The table of contents without promo entries."""
    entries = toc_text.split(TOC_ENTRY_SEPARATOR)
    return TOC_ENTRY_SEPARATOR.join(e for e in entries if not TOC_AD_LINE.search(e)).strip()


def build_book_passage(row: Any) -> str:
    title = _row_str(row, "clean_title") or _row_str(row, "title")
    subtitle = _row_str(row, "subtitle")
    author = _row_str(row, "author")
    cat = _row_str(row, "ai_category") or _row_str(row, "category")
    sub = _row_str(row, "subfield")
    summary = _row_str(row, "summary")
    toc_text = strip_toc_ads(_row_str(row, "toc_text"))

    head = f"《{title}》"
    if subtitle and subtitle not in title:
        head += f" ({subtitle[:60]})"
    if author and author != "未知作者":
        head += f" 作者：{author[:40]}"
    domain = "/".join(dict.fromkeys(x for x in (cat, sub) if x))
    if domain:
        head += f" 领域：{domain}"
    meta_bits = "/".join(x for x in (_row_str(row, "kind"), _row_str(row, "level")) if x)
    if meta_bits:
        head += f" 类型：{meta_bits}"

    parts = [head + "。"]
    kws = _parse_json_list(_row_str(row, "keywords"))[:MAX_KEYWORDS]
    if kws:
        parts.append("关键词：" + "、".join(kws) + "。")
    if summary:
        parts.append(summary[:SUMMARY_MAX_CHARS])
    if _row_str(row, "summary_source") == "ai_refreshed":
        cps = _parse_json_list(_row_str(row, "core_points"))[:MAX_CORE_POINTS]
        if cps:
            parts.append(" 看点：" + "；".join(cps)[:CORE_POINTS_MAX_CHARS])
    if toc_text:
        parts.append(" 章节：" + toc_text[:TOC_MAX_CHARS])
    return "".join(parts)


_BOOK_PASSAGE_SELECT = """
    SELECT b.id, b.title, b.subtitle, b.author, b.category, b.summary,
           b.summary_source, b.core_points, b.toc_text,
           m.clean_title, m.keywords, m.level, m.kind, m.ai_category, m.subfield
    FROM books b
    LEFT JOIN book_ai_meta m ON m.book_id = b.id
"""


def refresh_book_vector_in_memory(book_id: int, conn_factory: Any = None) -> bool:
    """Re-encode one active book and swap its vector in RAM immediately after AI enrichment."""
    conn = (conn_factory or get_conn)()
    try:
        row = conn.execute(
            f"{_BOOK_PASSAGE_SELECT} WHERE b.id = ? AND b.is_deleted = 0",
            (int(book_id),),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return False
    engine = get_bge_engine()
    if not engine.is_embedder_ready() or not engine.load_vector_index():
        return False
    vecs = engine.encode_texts([build_book_passage(row)], max_length=EMBED_MAX_LENGTH, batch_size=1)
    return engine.upsert_book_vector(int(book_id), vecs[0])


_sync_lock = threading.Lock()


def sync_bge_m3_index(force_full: bool = False, batch_size: int = 48, reencode_ids=()) -> Dict[str, Any]:
    """
    Build or incrementally update the 1024-dim BAAI/bge-m3 dense vector index for all books.
    reencode_ids: books whose text changed (metadata edit), encoded again even if cached.
    """
    # An organize run and a metadata save can rebuild at once, and so can the server and a command-line run in
    # another process: the whole read-encode-write cycle is one critical section, not just the final file swap
    with _sync_lock, _cross_process_lock():
        return _sync_bge_m3_index(force_full, batch_size, reencode_ids)


@contextmanager
def _cross_process_lock() -> Iterator[None]:
    """Exclusive flock on bge_m3_meta.lock, so a second process waits for the first and then finds nothing to do."""
    lock_path = BGE_VEC_META_PATH.with_suffix(".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w", encoding="utf-8") as lock_fp:
        fcntl.flock(lock_fp.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_fp.fileno(), fcntl.LOCK_UN)


def _load_existing_bge_cache(force_full: bool) -> Tuple[Dict[int, np.ndarray], Dict[int, str], List[int]]:
    existing_map: Dict[int, np.ndarray] = {}
    existing_hashes: Dict[int, str] = {}
    old_ids: List[int] = []
    if force_full or not (BGE_VEC_NPY_PATH.exists() and BGE_VEC_META_PATH.exists()):
        return existing_map, existing_hashes, old_ids
    try:
        with open(BGE_VEC_META_PATH, "r", encoding="utf-8") as mf:
            meta = json.load(mf)
        old_ids = [int(x) for x in (meta.get("book_ids") or [])]
        old_hashes = meta.get("passage_hashes") or []
        old_mat = load_vectors_for_meta(meta, BGE_VEC_NPY_PATH)
        if old_mat is None:
            return {}, {}, []
        if old_mat.ndim == 2 and old_mat.shape[0] == len(old_ids) and old_mat.shape[1] == EMBED_DIM:
            for idx, bid in enumerate(old_ids):
                existing_map[bid] = old_mat[idx]
            if len(old_hashes) == len(old_ids):
                existing_hashes = {bid: str(h) for bid, h in zip(old_ids, old_hashes)}
    except Exception:
        return {}, {}, []
    return existing_map, existing_hashes, old_ids


def _write_bge_outputs(final_mat: np.ndarray, all_ids: List[int], all_hashes: List[str]) -> None:
    """Called with the cross-process lock held by sync_bge_m3_index."""
    tmp_npy = BGE_VEC_NPY_PATH.with_name(f".{BGE_VEC_NPY_PATH.name}.{os.getpid()}.tmp.npy")
    tmp_meta = BGE_VEC_META_PATH.with_name(f".{BGE_VEC_META_PATH.name}.{os.getpid()}.tmp.json")
    try:
        np.save(str(tmp_npy), final_mat)
        vectors_stamp = vector_file_stamp(tmp_npy.stat())  # a rename keeps size and mtime
        tmp_npy.replace(BGE_VEC_NPY_PATH)
        meta = {
            "count": len(all_ids), "dim": EMBED_DIM, "max_length": EMBED_MAX_LENGTH,
            "passage_version": PASSAGE_SCHEMA_VERSION, "model": "BAAI/bge-m3", "book_ids": all_ids,
            "passage_hashes": all_hashes, "updated_at": time.time(), "vectors_stamp": vectors_stamp,
        }
        with open(tmp_meta, "w", encoding="utf-8") as mf:
            json.dump(meta, mf)
        tmp_meta.replace(BGE_VEC_META_PATH)
    except BaseException:
        tmp_npy.unlink(missing_ok=True)
        tmp_meta.unlink(missing_ok=True)
        raise


def _sync_bge_m3_index(force_full: bool, batch_size: int, reencode_ids) -> Dict[str, Any]:
    t0 = time.time()
    engine = get_bge_engine()
    if not engine.is_embedder_ready():
        return {"ok": False, "error": "bge-m3 ONNX model not found"}

    conn = get_conn()
    try:
        rows = conn.execute(
            f"{_BOOK_PASSAGE_SELECT} WHERE b.is_deleted = 0 ORDER BY b.id ASC"
        ).fetchall()
    finally:
        conn.close()

    existing_map, existing_hashes, old_ids = _load_existing_bge_cache(force_full)
    all_ids: List[int] = []
    all_hashes: List[str] = []
    missing_indices: List[int] = []
    missing_texts: List[str] = []
    final_mat = np.zeros((len(rows), EMBED_DIM), dtype=np.float32)

    for i, r in enumerate(rows):
        bid = int(r["id"])
        passage = build_book_passage(r)
        p_hash = compute_passage_hash(passage)
        all_ids.append(bid)
        all_hashes.append(p_hash)
        cache_valid = bid in existing_map and bid not in reencode_ids and (
            bid not in existing_hashes or existing_hashes[bid] == p_hash
        )
        if cache_valid:
            final_mat[i] = existing_map[bid]
        else:
            missing_indices.append(i)
            missing_texts.append(passage)

    total_to_encode = len(missing_texts)
    print(
        f"[bge-m3] Total books: {len(rows)} | Reused cached: {len(rows) - total_to_encode} | To encode: {total_to_encode}",
        flush=True,
    )

    if total_to_encode == 0 and all_ids == old_ids and BGE_VEC_NPY_PATH.exists():
        engine.load_vector_index()
        return {
            "ok": True,
            "total_books": len(all_ids),
            "newly_encoded": 0,
            "elapsed_sec": round(time.time() - t0, 2),
        }

    if total_to_encode > 0:
        if total_to_encode <= 16:
            vecs = engine.encode_texts(missing_texts, max_length=EMBED_MAX_LENGTH, batch_size=8)
            for idx_in_missing, row_i in enumerate(missing_indices):
                final_mat[row_i] = vecs[idx_in_missing]
        else:
            paired_missing = list(zip(missing_indices, missing_texts))
            for row_indices, chunk_vecs in _encode_parallel_sessions(paired_missing, t0):
                for r_i, v in zip(row_indices, chunk_vecs):
                    final_mat[r_i] = v

    _write_bge_outputs(final_mat, all_ids, all_hashes)
    engine.load_vector_index()
    elapsed_total = round(time.time() - t0, 2)
    return {
        "ok": True,
        "total_books": len(all_ids),
        "newly_encoded": total_to_encode,
        "elapsed_sec": elapsed_total,
    }


if __name__ == "__main__":
    force = "--force" in sys.argv
    res = sync_bge_m3_index(force_full=force)
    if "--sync-status" in sys.argv and res.get("ok"):
        c = get_conn()
        try:
            c.execute("UPDATE books SET index_status = 'SYNCED' WHERE index_status != 'SYNCED'")
            c.commit()
        finally:
            c.close()
    print(json.dumps(res, ensure_ascii=False, indent=2))
