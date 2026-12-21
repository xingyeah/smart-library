"""On-device Apple Translation (macOS 26) through the native/apple_translate helper."""

import json
import logging
import subprocess
from pathlib import Path
from typing import List

logger = logging.getLogger("translator")

APPLE_TRANSLATE_BIN = Path(__file__).resolve().parent / "native" / "apple_translate"
_APPLE_LANG = {"zh-CN": "zh-Hans", "zh-TW": "zh-Hant"}

# A search query waits only a few seconds for its translation; a page of paragraphs gets up to a minute
APPLE_TIMEOUT_BASE_S, APPLE_TIMEOUT_PER_TEXT_S, APPLE_TIMEOUT_CAP_S = 6, 2, 60


def _translate_batch_via_apple(texts: List[str], source_lang: str = "auto", target_lang: str = "zh-CN") -> List[str]:
    """On-device Apple Translation (macOS 26). Empty list when the binary or language pack is missing."""
    if not texts or not APPLE_TRANSLATE_BIN.exists():
        return []
    try:
        proc = subprocess.run(
            [str(APPLE_TRANSLATE_BIN), source_lang, _APPLE_LANG.get(target_lang, target_lang)],
            input=json.dumps(texts, ensure_ascii=False).encode("utf-8"),
            capture_output=True,
            timeout=min(APPLE_TIMEOUT_CAP_S, APPLE_TIMEOUT_BASE_S + APPLE_TIMEOUT_PER_TEXT_S * len(texts)),
        )
    except Exception as e:
        logger.debug(f"Apple translate failed: {e}")
        return []
    if proc.returncode != 0:
        logger.debug(f"Apple translate unavailable: {proc.stderr.decode('utf-8', 'ignore').strip()}")
        return []
    out = json.loads(proc.stdout.decode("utf-8"))
    return out if len(out) == len(texts) and all(out) else []
