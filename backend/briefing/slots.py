"""Briefing slots built without a model (--no-llm, an empty feed pool): search lines and placeholder topics."""

import re
from typing import Any, Dict, List, Set

from briefing import domains as domain_mod, feeds as feed_mod

_DEFAULT_FALLBACK_LINES = ("complex systems resilience", "cognitive decision bias")


def _normalize_search_lines(raw_lines: Any, topic: str) -> List[str]:
    lines = [str(x).strip()[:80] for x in (raw_lines or []) if str(x).strip()]
    lines = list(dict.fromkeys(lines))[:3]
    has_ascii_en = any(re.search(r"[A-Za-z]{3,}", line) for line in lines)
    if not has_ascii_en:
        en_tokens = " ".join(re.findall(r"[A-Za-z0-9\-]+", topic)[:5])
        lines.append((en_tokens or _DEFAULT_FALLBACK_LINES[0])[:80])
    while len(lines) < 2:
        lines.append((topic[:60] if topic else _DEFAULT_FALLBACK_LINES[len(lines) % 2])[:80])
    return lines[:3]


def _empty_public_slot() -> Dict[str, Any]:
    return {
        "slot_type": "public",
        "topic": "今日时政宏观暂无达标新篇",
        "search_lines": list(_DEFAULT_FALLBACK_LINES),
        "payload": {
            "slot_status": "empty_pool",
            "domain": "时政宏观",
            "phenomenon": "过去窗口内时政宏观 RSS 源暂未抓取到满足长度要求的新文章。",
            "mechanism": "系统保留该席位而不拿其他维度源冒充公共议题，防止视野失衡。",
            "perspectives": ["可在右抽屉检查时政宏观源连接或刷新重试。"],
            "open_question": "有哪些重要公共讨论发生于技术视角之外？",
            "sources": [],
            "books": [],
            "missing_books": [],
        },
    }


def _empty_interest_slot(domain: str = "AI工程科技") -> Dict[str, Any]:
    return {
        "slot_type": "interest",
        "topic": f"今日{domain}暂无达标新篇",
        "search_lines": list(_DEFAULT_FALLBACK_LINES),
        "payload": {
            "slot_status": "empty_pool",
            "domain": domain,
            "phenomenon": f"过去窗口内「{domain}」维度 RSS 源暂未抓取到满足长度要求的新文章。",
            "mechanism": "系统保留该维度席位并等待下次抓取，或可在右侧源设置增补该域订阅。",
            "perspectives": [f"可在右侧「历史与源设置」检查「{domain}」相关 RSS 源后重试。"],
            "open_question": f"当前「{domain}」方向有哪些经典长销著作尚未重读？",
            "sources": [],
            "books": [],
            "missing_books": [],
        },
    }


def _fallback_slot_from_item(item: Dict[str, Any], slot_type: str, domain: str = "") -> Dict[str, Any]:
    raw_title = str(item.get("title") or "未命名条目").strip()
    raw_snippet = str(item.get("body_text") or "")[:240].strip()
    has_zh_title = bool(re.search(r"[\u4e00-\u9fff]", raw_title))
    has_zh_body = bool(re.search(r"[\u4e00-\u9fff]", raw_snippet))
    feed_name = str(item.get("feed_name") or "外部信息源").strip()
    resolved_dom = domain or str(item.get("domain") or domain_mod.resolve_feed_domain(str(item.get("feed_category") or ""), slot_type))
    url = feed_mod.sanitize_http_url_display(item.get("link"))
    src = {
        "feed_id": int(item["feed_id"]),
        "feed_item_id": int(item["feed_item_id"]),
        "title": raw_title,
        "url": url,
        "feed_name": feed_name,
    }
    topic = raw_title[:80] if has_zh_title else f"外文专题待译：{feed_name}"[:80]
    phenomenon = raw_snippet if has_zh_body else f"来源《{feed_name}》的外文新篇（离线规则兜底未调用 AI 翻译，请点击「立即重刷」生成中文摘要）。"
    persp = raw_snippet[:120] if has_zh_body else "当前为离线规则兜底摘要，点击「立即重刷」即可生成全中文视角拆解。"
    return {
        "slot_type": slot_type,
        "topic": topic,
        "search_lines": _normalize_search_lines([raw_title, str(item.get("feed_category") or "")], raw_title),
        "payload": {
            "slot_status": "ready",
            "domain": resolved_dom,
            "phenomenon": phenomenon,
            "mechanism": f"来自 {feed_name}（{item.get('feed_category') or resolved_dom}）的规则聚类摘要（离线兜底模式）。",
            "perspectives": [persp],
            "open_question": f"《{topic[:32]}》背后的结构性假设有哪些值得检验的边界？",
            "sources": [src],
            "books": [],
            "missing_books": [],
        },
    }


def _pick_no_llm_slots(public_items: List[Dict[str, Any]], interest_items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    used_feeds: Set[int] = set()
    slots: List[Dict[str, Any]] = []
    if public_items:
        lead = public_items[0]
        used_feeds.add(int(lead["feed_id"]))
        slots.append(_fallback_slot_from_item(lead, "public", "时政宏观"))
    else:
        slots.append(_empty_public_slot())
    interest_slots: List[Dict[str, Any]] = []
    for dom in domain_mod.MACRO_DOMAINS[1:]:
        cand = next((it for it in interest_items if it.get("domain") == dom and int(it["feed_id"]) not in used_feeds), None)
        if cand is not None:
            used_feeds.add(int(cand["feed_id"]))
            interest_slots.append(_fallback_slot_from_item(cand, "interest", dom))
    if not interest_slots:
        for item in interest_items:
            if int(item["feed_id"]) not in used_feeds:
                used_feeds.add(int(item["feed_id"]))
                interest_slots.append(_fallback_slot_from_item(item, "interest"))
                break
    if not interest_slots:
        interest_slots.append(_empty_interest_slot())
    return slots + interest_slots
