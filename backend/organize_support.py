"""Bookkeeping around an organize run: the post-import index sync, AI enrichment of new books, run counters."""

from typing import Any, Dict, List, Optional

from database import get_conn


def rebuild_vector_cache(reencode_ids=()) -> Dict[str, Any]:
    """Synchronize language/classic scores and 1024-dim BGE-M3 dense vector index."""
    from classic_scorer import backfill_languages_and_classic_scores
    from build_bge_index import sync_bge_m3_index
    import search_engine

    only_ids = set(reencode_ids) if reencode_ids else None
    classic_res = backfill_languages_and_classic_scores(only_ids=only_ids)
    bge_res = sync_bge_m3_index(force_full=False, reencode_ids=set(reencode_ids))
    search_engine.reset_corpus_caches()  # new authors / IDF counts without a restart
    search_engine._ensure_author_lexicon()  # rebuilt here, in the reindex thread, not by the next search

    conn = get_conn()
    try:
        conn.execute("UPDATE books SET index_status = 'SYNCED' WHERE index_status != 'SYNCED'")
        conn.commit()
    finally:
        conn.close()
    return {
        "synced_vectors": bge_res.get("total_books", 0),
        "encoded_new": bge_res.get("newly_encoded", 0),
        "classic_updated": classic_res.get("total_books", 0),
    }


def _enrich_new_books(ids: List[int]) -> None:
    """DeepSeek clean title + tags for books this run added; skipped without a key, never fails the run."""
    if not ids:
        return
    try:
        import deepseek_client
        import enrich_ai

        if not deepseek_client.api_key():
            return
        for i in range(0, len(ids), 500):  # stay under SQLite's bound-parameter limit
            enrich_ai.cmd_run(limit=0, ids=ids[i : i + 500], category="", force=False, workers=16, reindex=False)
    except Exception as e:
        print(f"[organize] AI enrichment of new books skipped: {e}", flush=True)


def _update_run_stats(
    conn, run_id: int, stats: Dict[str, Any], status: Optional[str] = None, detail_json: Optional[str] = None
) -> None:
    """Persist pipeline progress and completion counters to organize_runs."""
    cols = ["scanned_files", "indexed_books", "archived_links", "duplicates_merged", "conflicts_found", "ocr_triggered", "summary_generated"]
    clause = ", ".join(f"{c} = ?" for c in cols)
    params = [stats[c] for c in cols]
    if status:
        clause += ", status = ?, finished_at = CURRENT_TIMESTAMP"
        params.append(status)
    if detail_json:
        clause += ", detail_json = ?"
        params.append(detail_json)
    params.append(run_id)
    conn.execute(f"UPDATE organize_runs SET {clause} WHERE id = ?", tuple(params))


def _mark_run_failed(run_id: int) -> None:
    """A run that died stops showing as 'running'; its counters so far stay as they were saved."""
    conn = get_conn()
    try:
        conn.execute(
            "UPDATE organize_runs SET status = 'failed', finished_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'running'",
            (run_id,),
        )
        conn.commit()
    finally:
        conn.close()
