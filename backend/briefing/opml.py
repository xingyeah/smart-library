"""OPML 2.0 export and safe bulk import helpers for dual-pool briefing feeds."""

from pathlib import Path
import re
from typing import Any, Dict, List, Set, Tuple
import xml.etree.ElementTree as ET

from briefing import feeds as feed_mod
from database import write_tx

OPML_MAX_BYTES = 512 * 1024
OPML_MAX_FEEDS = 200
_UNSAFE_XML_RE = re.compile(r"<!\s*(DOCTYPE|ENTITY)\b", re.IGNORECASE)
_PUBLIC_POOL_LABELS = {"public", "时政宏观", "时政宏观池"}


def _pool_from_label(label: str, default_pool: str) -> str:
    norm = (label or "").strip().lower()
    if norm in _PUBLIC_POOL_LABELS:
        return "public"
    if norm in ("interest", "多元深度池", "兴趣池"):
        return "interest"
    return default_pool if default_pool in feed_mod.VALID_POOLS else "interest"


def export_opml(feeds: List[Dict[str, Any]]) -> str:
    """Serialize non-Gmail briefing feeds into OPML 2.0 XML grouped by pool."""
    root = ET.Element("opml", {"version": "2.0"})
    head = ET.SubElement(root, "head")
    ET.SubElement(head, "title").text = "My Library Daily Briefing Feeds"
    body = ET.SubElement(root, "body")
    groups: Dict[str, ET.Element] = {}
    for pool in ("public", "interest"):
        label = "public" if pool == "public" else "interest"
        groups[pool] = ET.SubElement(body, "outline", {"text": label, "title": label})
    for item in feeds:
        url = str(item.get("url") or "").strip()
        if not url or feed_mod.is_gmail_uri(url):
            continue
        safe_url = feed_mod.redact_url_userinfo(url)
        pool = str(item.get("pool") or "interest")
        parent = groups.get(pool, groups["interest"])
        name = str(item.get("name") or safe_url).strip()
        category = str(item.get("category") or "").strip()
        attrs = {"type": "rss", "text": name, "title": name, "xmlUrl": safe_url}
        if category:
            attrs["category"] = category
        ET.SubElement(parent, "outline", attrs)
    ET.indent(root, space="  ") if hasattr(ET, "indent") else None
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def _walk_outlines(
    node: ET.Element, folder_pool: str, folder_cat: str, out: List[feed_mod.FeedSpec], seen: Set[str]
) -> None:
    for child in node.findall("outline"):
        xml_url = (child.attrib.get("xmlUrl") or child.attrib.get("xmlurl") or "").strip()
        label = (child.attrib.get("title") or child.attrib.get("text") or "").strip()
        if xml_url:
            if xml_url in seen or len(out) >= OPML_MAX_FEEDS:
                continue
            seen.add(xml_url)
            category = (child.attrib.get("category") or folder_cat or "").strip()[:40]
            out.append(feed_mod.FeedSpec(name=(label or xml_url)[:80], url=xml_url, pool=folder_pool, category=category))
            continue
        next_pool = _pool_from_label(label, folder_pool)
        next_cat = "" if label.strip().lower() in _PUBLIC_POOL_LABELS or label.strip().lower() in ("interest", "多元深度池", "兴趣池") else label[:40]
        _walk_outlines(child, next_pool, next_cat or folder_cat, out, seen)


def parse_opml(xml_text: str, default_pool: str = "interest") -> List[feed_mod.FeedSpec]:
    """Parse OPML XML into deduplicated FeedSpec entries, rejecting unsafe DTD/ENTITY declarations."""
    if not isinstance(xml_text, str) or not xml_text.strip():
        raise ValueError("OPML content is empty")
    if len(xml_text.encode("utf-8")) > OPML_MAX_BYTES:
        raise ValueError(f"OPML exceeds max size ({OPML_MAX_BYTES} bytes)")
    if _UNSAFE_XML_RE.search(xml_text):
        raise ValueError("OPML must not contain DOCTYPE or ENTITY declarations")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid OPML XML: {exc}") from exc
    body = root.find("body")
    if body is None:
        raise ValueError("OPML is missing <body> element")
    pool = default_pool if default_pool in feed_mod.VALID_POOLS else "interest"
    specs: List[feed_mod.FeedSpec] = []
    _walk_outlines(body, pool, "", specs, set())
    return specs


def _validate_spec_outside_tx(spec: feed_mod.FeedSpec) -> Tuple[str, str, str, str, int]:
    name = (spec.name or "").strip()
    if not name or len(name) > 80:
        raise ValueError("Feed name must be 1..80 characters")
    if spec.pool not in feed_mod.VALID_POOLS:
        raise ValueError(f"pool must be one of {feed_mod.VALID_POOLS}")
    raw_url = (spec.url or "").strip()
    if feed_mod.is_gmail_uri(raw_url):
        raise ValueError("Gmail URIs are not supported in OPML import")
    safe_url = feed_mod.redact_url_userinfo(feed_mod.validate_public_http_url(raw_url))
    min_chars = max(feed_mod.MIN_BODY_CHARS_MIN, min(feed_mod.MIN_BODY_CHARS_MAX, int(spec.min_body_chars)))
    return (name, safe_url, spec.pool, (spec.category or "").strip()[:40], min_chars)


def _insert_validated_feeds(db_path: Path, validated: List[Tuple[str, str, str, str, int]]) -> Tuple[int, int]:
    if not validated:
        return (0, 0)
    imported = 0
    skipped = 0
    with write_tx(db_path) as conn:
        for row in validated:
            cur = conn.execute(
                "INSERT OR IGNORE INTO briefing_feeds "
                "(name, url, pool, category, min_body_chars, is_builtin) VALUES (?, ?, ?, ?, ?, 0)",
                row,
            )
            imported += 1 if cur.rowcount else 0
            skipped += 0 if cur.rowcount else 1
    return (imported, skipped)


def import_opml(db_path: Path, xml_text: str, default_pool: str = "interest") -> Dict[str, Any]:
    """Validate OPML feed URLs outside SQLite write lock, then batch-insert new feeds."""
    specs = parse_opml(xml_text, default_pool=default_pool)
    validated: List[Tuple[str, str, str, str, int]] = []
    failed: List[Dict[str, str]] = []
    for spec in specs:
        try:
            validated.append(_validate_spec_outside_tx(spec))
        except (ValueError, OSError) as exc:
            failed.append({"url": feed_mod.redact_url_userinfo(spec.url), "reason": str(exc)})
    imported, skipped = _insert_validated_feeds(db_path, validated)
    return {"total_parsed": len(specs), "imported": imported, "skipped": skipped, "failed": failed}
