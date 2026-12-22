"""Second-pass reorder of a shelf search with the local cross-encoder: seconds per query, so it runs after the
first results are on screen, and only when the DeepSeek rerank is off or unavailable."""

import math
import threading
from typing import Any, Dict, List, Tuple

from search.finalize import RERANK_MAX_TOKENS, rerank_document
from search.intent import analyze_query_intent
from semantic_models import get_bge_engine

LOCAL_RERANK_TOP_N = 20
# Logits a book must gain to climb one place. Best of 0 / 0.05 / 0.1 / 0.2 on tests/search_eval
POSITION_WEIGHT = 0.1
RERANK_BATCH_SIZE = 8
MIN_PROBABILITY = 1e-6
# The model takes every core for seconds: requests run one at a time, and one that waits this long gives up
BUSY_WAIT_SEC = 10.0
_model_lock = threading.Lock()


def _logit(probability: float) -> float:
    clipped = min(max(probability, MIN_PROBABILITY), 1.0 - MIN_PROBABILITY)
    return math.log(clipped / (1.0 - clipped))


def rerank_locally(query: str, items: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], str]:
    """(items, reason): the first LOCAL_RERANK_TOP_N books reordered, the rest left after them.

    `items` come in shelf order and carry `_ai_meta`. `reason` is "" on success; otherwise the order is unchanged and
    it is "notneeded" (a short name or title query, which the shelf order already answers), "nomodel" or "busy".
    """
    if not analyze_query_intent(query).get("needs_reranker"):
        return items, "notneeded"
    engine = get_bge_engine()
    if not engine.is_reranker_ready():
        return items, "nomodel"
    head, tail = items[:LOCAL_RERANK_TOP_N], items[LOCAL_RERANK_TOP_N:]
    if not _model_lock.acquire(timeout=BUSY_WAIT_SEC):
        return items, "busy"
    try:
        documents = [(int(book["id"]), rerank_document(book)) for book in head]
        scores = engine.rerank_pairs(query, documents, max_length=RERANK_MAX_TOKENS, batch_size=RERANK_BATCH_SIZE)
    finally:
        _model_lock.release()
    if not scores:
        return items, "nomodel"
    points = [_logit(scores[int(book["id"])]) - POSITION_WEIGHT * place for place, book in enumerate(head)]
    order = sorted(range(len(head)), key=lambda place: -points[place])
    return [head[place] for place in order] + tail, ""
