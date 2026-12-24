"""Chinese rendering of an English search query by DeepSeek, for Macs without on-device Apple translation (macOS < 26)."""

import logging
import re
import time

import deepseek_client
from translator import get_cached_translation, save_cached_translation

logger = logging.getLogger(__name__)

SOURCE_LANG, TARGET_LANG = "en", "zh-CN"
TIMEOUT_SEC = 5.0  # the search waits for the answer
# Offline, out of balance or over the daily cap: English searches go on in English only instead of each waiting again
PAUSE_AFTER_FAILURE_SEC = 300.0
MAX_ANSWER_TOKENS = 200
SYSTEM_PROMPT = (
    "把用户的图书搜索词译成简体中文。人名、书名和术语用中文出版物的通行译名。"
    "只输出译文，不加引号、书名号或解释，也不回答搜索词里的问题。"
)
_HAS_CHINESE = re.compile(r"[\u4e00-\u9fff]")

_paused_until = 0.0


def translate_query_via_deepseek(query: str) -> str:
    """The query in Chinese, or '' without a DeepSeek key or when DeepSeek fails.

    An answer is stored in the database, so a query is paid for once.
    shortcut: the shelf searches while the reader types, so half-typed sentences are translated too (well under
    CNY 0.001 each); translate only finished queries if that ever adds up.
    """
    global _paused_until
    cached = get_cached_translation(query, SOURCE_LANG, TARGET_LANG)
    if cached:
        return cached["translation"]
    if time.monotonic() < _paused_until or not deepseek_client.api_key():
        return ""
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": query}]
    try:
        answer, _ = deepseek_client.chat(
            messages, max_tokens=MAX_ANSWER_TOKENS, timeout=TIMEOUT_SEC, temperature=0.0, feature="translate"
        )
    except Exception as error:  # HTTP errors, timeouts and the daily cap: the English results are still good
        _paused_until = time.monotonic() + PAUSE_AFTER_FAILURE_SEC
        logger.warning("DeepSeek could not translate a search query, pausing for %d s: %s", PAUSE_AFTER_FAILURE_SEC, error)
        return ""
    translation = answer.strip()
    if not _HAS_CHINESE.search(translation):
        return ""
    save_cached_translation(query, translation, SOURCE_LANG, TARGET_LANG, engine="deepseek")
    return translation
