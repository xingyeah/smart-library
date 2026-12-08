import argparse
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

from archiver import _enrich_new_books, rebuild_vector_cache, run_organize_pipeline  # noqa: E402
from classic_scorer import backfill_languages_and_classic_scores  # noqa: E402
from config import DATA_DIR  # noqa: E402
from optimize_summaries import run_summary_optimization  # noqa: E402


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="智能书库增量更新与数据优化流水线")
    parser.add_argument("--sync-vectors", action="store_true", help="同步等待 BGE-M3 向量编码完成")
    parser.add_argument("--full-optimize", action="store_true", help="对全库执行简介与目录优化")
    parser.add_argument("--no-ai", action="store_true", help="跳过新增书目的 DeepSeek AI 丰富化")
    return parser.parse_args()


def _progress(st: Dict[str, Any]) -> None:
    print(
        f"  [扫描进度] 已扫描 {st['scanned_files']} | 新增藏书 {st['indexed_books']} | "
        f"合并重复 {st['duplicates_merged']} | 待审冲突 {st['conflicts_found']}",
        flush=True,
    )


def _spawn_background_bge_sync() -> None:
    log_path = DATA_DIR / "bge_sync.log"
    log_fp = open(log_path, "ab")
    proc = subprocess.Popen(
        [sys.executable, str(BASE_DIR / "build_bge_index.py"), "--sync-status"],
        stdout=log_fp,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )
    log_fp.close()
    print(f"   - BGE-M3 向量编码已转入后台 (PID={proc.pid}, 日志: {log_path})", flush=True)


def _sync_vectors(new_ids: List[int], full_optimize: bool, sync_vectors: bool) -> int:
    if not new_ids and not full_optimize:
        print("   - 无新增或全量变更书目，跳过向量重建", flush=True)
        return 0
    if sync_vectors:
        vec_res = rebuild_vector_cache(reencode_ids=new_ids)
        return int(vec_res.get("synced_vectors", 0))
    _spawn_background_bge_sync()
    return 0


def main() -> None:
    args = _parse_args()
    print("==================================================", flush=True)
    print("🚀 开始执行智能书库增量更新与数据优化流水线...", flush=True)
    print("==================================================", flush=True)
    t0 = time.time()

    org_res = run_organize_pipeline(
        limit_per_dir=None,
        run_type="incremental_cli",
        enable_ocr=True,
        max_workers=8,
        progress_callback=_progress,
        rebuild_vectors=False,
        enrich_ai_books=False,
    )
    new_ids: List[int] = list(org_res.get("new_ids") or [])
    print(
        f"\n✅ 第一阶段完成：发现 {org_res.get('total_discovered')} | 跳过 {org_res.get('already_indexed')} | "
        f"新增 {org_res.get('indexed_books')} | 合并 {org_res.get('duplicates_merged')}",
        flush=True,
    )

    opt_res = run_summary_optimization(only_ids=None if args.full_optimize else new_ids, rebuild_vectors=False)
    print(
        f"✅ 第二阶段完成：匹配目录 {opt_res.get('matched_with_xlsx')} | "
        f"双语修复 {opt_res.get('bilingual_repaired')} | 更新 {opt_res.get('updated_books')}",
        flush=True,
    )

    if new_ids:
        if not args.no_ai:
            _enrich_new_books(new_ids)
        backfill_languages_and_classic_scores(only_ids=set(new_ids))

    synced = _sync_vectors(new_ids, args.full_optimize, args.sync_vectors)
    total_time = round(time.time() - t0, 2)
    print("\n==================================================", flush=True)
    print(f"🎉 全部数据更新完成！同步向量: {synced} | 耗时: {total_time} 秒", flush=True)
    print("==================================================", flush=True)


if __name__ == "__main__":
    main()
