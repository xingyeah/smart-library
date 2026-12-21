"""Concurrent RSS 2.0 / Atom fetcher with redirect SSRF defense and optional proxy."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime
from email.utils import parsedate_to_datetime
import hashlib
from html.parser import HTMLParser
import logging
from pathlib import Path
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin, urlparse
import xml.etree.ElementTree as ET
import xml.parsers.expat as xml_expat

import httpx

import config
from database import DB_PATH, get_conn, write_tx
from briefing import feeds as feed_mod

logger = logging.getLogger("briefing.fetch")

MAX_FEED_BYTES = 2 * 1024 * 1024
FETCH_TIMEOUT_SEC = 10.0
TOTAL_FEED_TIMEOUT_SEC = 25.0
MAX_REDIRECTS = 3
MIN_STORED_BODY_CHARS = 60
_ATOM_NS = "{http://www.w3.org/2005/Atom}"
_CONTENT_ENCODED_TAG = "{http://purl.org/rss/1.0/modules/content/}encoded"
_DC_DATE_TAG = "{http://purl.org/dc/elements/1.1/}date"


def _utc_iso(dt: Optional[datetime.datetime] = None) -> str:
    """Format an aware/naive datetime into fixed 20-char UTC ISO-8601 string."""
    if dt is None:
        target = datetime.datetime.now(datetime.timezone.utc)
    elif dt.tzinfo is None:
        target = dt.replace(tzinfo=datetime.timezone.utc)
    else:
        target = dt.astimezone(datetime.timezone.utc)
    return target.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso_fallback(text: str, fallback_iso: str) -> str:
    try:
        iso_text = text[:-1] + "+00:00" if text.endswith("Z") else text
        return _utc_iso(datetime.datetime.fromisoformat(iso_text))
    except (TypeError, ValueError, OverflowError):
        return fallback_iso


def parse_published_at(raw_date: str, fallback_iso: str) -> str:
    """Parse RFC 2822 or ISO-8601 timestamps into canonical 20-char UTC ISO-8601 clamped to fallback_iso."""
    text = (raw_date or "").strip()
    if not text:
        return fallback_iso
    try:
        parsed_iso = _utc_iso(parsedate_to_datetime(text))
    except (TypeError, ValueError, OverflowError):
        parsed_iso = _parse_iso_fallback(text, fallback_iso)
    return fallback_iso if parsed_iso > fallback_iso else parsed_iso


def validate_proxy_url(raw_proxy: str) -> str:
    """Lazily validate optional proxy URL (http/https allowed, including loopback)."""
    proxy = (raw_proxy or "").strip()
    if not proxy:
        return ""
    if "\r" in proxy or "\n" in proxy:
        raise ValueError("briefing_proxy contains control characters")
    parsed = urlparse(proxy)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise ValueError("briefing_proxy must use http:// or https:// with a valid host")
    return proxy


class _HtmlStripper(HTMLParser):
    """Lightweight HTML-to-plain-text extractor skipping script and style blocks."""

    def __init__(self) -> None:
        super().__init__()
        self._chunks: List[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag.lower() in ("script", "style", "noscript"):
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in ("script", "style", "noscript") and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self._chunks.append(data)

    def get_text(self) -> str:
        return " ".join(" ".join(self._chunks).split())


def _strip_html(raw_html: str) -> str:
    stripper = _HtmlStripper()
    stripper.feed(raw_html or "")
    stripper.close()
    return stripper.get_text()


def _read_stream_bytes(resp: httpx.Response, deadline: float) -> bytes:
    buf = bytearray()
    for chunk in resp.iter_bytes(chunk_size=16384):
        if time.monotonic() > deadline:
            raise TimeoutError("Feed download exceeded total stream deadline")
        buf.extend(chunk)
        if len(buf) > MAX_FEED_BYTES:
            raise ValueError(f"Feed payload exceeds {MAX_FEED_BYTES} bytes")
    return bytes(buf)


def _fetch_single_hop(client: httpx.Client, url: str, deadline: float, skip_dns: bool = False) -> tuple:
    if time.monotonic() > deadline:
        raise TimeoutError("Feed download exceeded total deadline")
    target = feed_mod.validate_public_http_url(url, skip_dns=skip_dns)
    with client.stream("GET", target) as resp:
        if resp.status_code in (301, 302, 303, 307, 308):
            return False, urljoin(target, resp.headers.get("location") or "")
        resp.raise_for_status()
        return True, _read_stream_bytes(resp, deadline)


def _read_capped_response(client: httpx.Client, url: str, skip_dns: bool = False) -> bytes:
    """Follow up to MAX_REDIRECTS SSRF-checked hops within wall-clock and size limits."""
    current = url
    deadline = time.monotonic() + TOTAL_FEED_TIMEOUT_SEC
    for hop in range(MAX_REDIRECTS + 1):
        done, payload = _fetch_single_hop(client, current, deadline, skip_dns=skip_dns)
        if done:
            return payload
        if not payload or hop >= MAX_REDIRECTS:
            raise ValueError(f"Redirect blocked or exceeded {MAX_REDIRECTS} hops")
        current = payload
    raise ValueError(f"Exceeded {MAX_REDIRECTS} redirects")


def _child_text(elem: ET.Element, tags: tuple) -> str:
    for tag in tags:
        found = elem.find(tag)
        if found is not None:
            raw = "".join(found.itertext()).strip()
            if raw:
                return raw
    return ""


def _atom_link(entry: ET.Element) -> str:
    fallback = ""
    for link_el in entry.findall(f"{_ATOM_NS}link") + entry.findall("link"):
        href = (link_el.attrib.get("href") or link_el.text or "").strip()
        if not href:
            continue
        rel = (link_el.attrib.get("rel") or "alternate").lower()
        if rel == "alternate":
            return href
        fallback = fallback or href
    return fallback


def _parse_entry(elem: ET.Element, is_atom: bool, fetched_iso: str) -> Optional[Dict[str, str]]:
    if is_atom:
        title = _strip_html(_child_text(elem, (f"{_ATOM_NS}title", "title")))
        raw_link = _atom_link(elem)
        raw_guid = _child_text(elem, (f"{_ATOM_NS}id", "id"))
        raw_pub = _child_text(elem, (f"{_ATOM_NS}published", f"{_ATOM_NS}updated", "published", "updated"))
        raw_body = _child_text(elem, (f"{_ATOM_NS}content", f"{_ATOM_NS}summary", "content", "summary"))
    else:
        title = _strip_html(_child_text(elem, ("title",)))
        raw_link = _child_text(elem, ("link",))
        raw_guid = _child_text(elem, ("guid",))
        raw_pub = _child_text(elem, ("pubDate", _DC_DATE_TAG, "published", "updated"))
        raw_body = _child_text(elem, (_CONTENT_ENCODED_TAG, "description", "summary", "content"))
    body_text = _strip_html(raw_body)
    if len(body_text) < MIN_STORED_BODY_CHARS:
        return None
    clean_link = feed_mod.sanitize_http_url_display(raw_link)
    content_hash = hashlib.sha256(f"{title}\n{body_text}".encode("utf-8")).hexdigest()
    guid = raw_guid or clean_link or content_hash
    return {
        "guid": guid[:500],
        "title": title[:300],
        "link": clean_link[:1000],
        "published_at": parse_published_at(raw_pub, fetched_iso),
        "body_text": body_text[:8000],
        "content_hash": content_hash,
        "fetched_at": fetched_iso,
    }


def _forbid_dtd_declaration(*_args: Any) -> None:
    raise ValueError("XML DOCTYPE/ENTITY declarations are forbidden")


def _assert_no_dtd(xml_bytes: bytes) -> None:
    parser = xml_expat.ParserCreate()
    for handler_name in (
        "StartDoctypeDeclHandler",
        "EntityDeclHandler",
        "UnparsedEntityDeclHandler",
        "NotationDeclHandler",
        "ExternalEntityRefHandler",
    ):
        setattr(parser, handler_name, _forbid_dtd_declaration)
    parser.Parse(xml_bytes, True)


def parse_feed_xml(xml_bytes: bytes, fetched_iso: str) -> List[Dict[str, str]]:
    """Parse RSS 2.0 or Atom XML bytes with DTD/entity expansion blocked."""
    _assert_no_dtd(xml_bytes)
    root = ET.fromstring(xml_bytes)
    rss_items = root.findall(".//item")
    is_atom = not rss_items
    elements = root.findall(f"{_ATOM_NS}entry") + root.findall("entry") if is_atom else rss_items
    parsed: List[Dict[str, str]] = []
    for elem in elements:
        item = _parse_entry(elem, is_atom, fetched_iso)
        if item is not None:
            parsed.append(item)
    return parsed


class _PinnedDnsTransport(httpx.HTTPTransport):
    """Pin outbound direct sockets to the verified public IP to block DNS rebinding."""

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host or ""
        port = request.url.port or (443 if request.url.scheme == "https" else 80)
        pinned_ip = feed_mod.resolve_verified_public_ip(host, port)
        netloc = request.url.netloc.decode("ascii") if isinstance(request.url.netloc, bytes) else str(request.url.netloc or host)
        if "host" not in request.headers:
            request.headers["host"] = netloc
        if request.url.scheme == "https" and "sni_hostname" not in request.extensions:
            request.extensions["sni_hostname"] = host
        pinned_host = f"[{pinned_ip}]" if ":" in pinned_ip else pinned_ip
        request.url = request.url.copy_with(host=pinned_host)
        return super().handle_request(request)


def _fetch_one_feed(feed: Dict[str, Any], proxy_url: str) -> Dict[str, Any]:
    feed_id = int(feed["id"])
    fetched_iso = _utc_iso()
    try:
        headers = {"User-Agent": "SmartLibraryBriefing/1.0 (+local-reader)"}
        with httpx.Client(
            follow_redirects=False,
            proxy=proxy_url or None,
            transport=None if proxy_url else _PinnedDnsTransport(),
            trust_env=False,
            timeout=httpx.Timeout(FETCH_TIMEOUT_SEC, connect=5.0),
            headers=headers,
        ) as client:
            raw = _read_capped_response(client, str(feed["url"]), skip_dns=bool(proxy_url))
        items = parse_feed_xml(raw, fetched_iso)
        return {"feed_id": feed_id, "ok": True, "items": items, "error": "", "fetched_iso": fetched_iso}
    except Exception as exc:
        err = feed_mod.redact_url_userinfo(exc)[:400]
        logger.warning("Briefing fetch failed feed_id=%s (%s): %s", feed_id, feed.get("name"), err)
        return {"feed_id": feed_id, "ok": False, "items": [], "error": err, "fetched_iso": fetched_iso}


def _save_feed_result(conn: Any, res: Dict[str, Any]) -> int:
    fid = res["feed_id"]
    if not res["ok"]:
        conn.execute(
            "UPDATE briefing_feeds SET consecutive_failures = consecutive_failures + 1, "
            "last_error = ?, last_fetched_at = ? WHERE id = ?",
            (res["error"], res["fetched_iso"], fid),
        )
        return 0
    inserted = 0
    for item in res["items"]:
        cur = conn.execute(
            "INSERT OR IGNORE INTO feed_items "
            "(feed_id, guid, title, link, published_at, body_text, content_hash, fetched_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (fid, item["guid"], item["title"], item["link"], item["published_at"], item["body_text"], item["content_hash"], item["fetched_at"]),
        )
        inserted += max(0, int(cur.rowcount or 0))
    conn.execute(
        "UPDATE briefing_feeds SET consecutive_failures = 0, last_error = '', last_fetched_at = ? WHERE id = ?",
        (res["fetched_iso"], fid),
    )
    return inserted


def _persist_fetch_results(db_path: Path, results: List[Dict[str, Any]]) -> Dict[str, int]:
    inserted = 0
    succeeded = 0
    failed = 0
    with write_tx(db_path) as conn:
        for res in results:
            if res["ok"]:
                succeeded += 1
            else:
                failed += 1
            inserted += _save_feed_result(conn, res)
    return {"feeds_total": len(results), "feeds_ok": succeeded, "feeds_failed": failed, "items_inserted": inserted}


def fetch_all_enabled_feeds(db_path: Path = DB_PATH) -> Dict[str, int]:
    """Fetch all enabled feeds concurrently outside DB locks and persist in one short transaction."""
    proxy_url = validate_proxy_url(config.get_briefing_proxy())
    conn = get_conn(db_path)
    try:
        enabled = feed_mod.list_feeds(conn, only_enabled=True)
    finally:
        conn.close()
    if not enabled:
        return {"feeds_total": 0, "feeds_ok": 0, "feeds_failed": 0, "items_inserted": 0}
    from briefing import gmail_imap

    gmail_feeds = [f for f in enabled if gmail_imap.is_gmail_uri(f.get("url"))]
    http_feeds = [f for f in enabled if not gmail_imap.is_gmail_uri(f.get("url"))]
    results: List[Dict[str, Any]] = []
    if http_feeds:
        with ThreadPoolExecutor(max_workers=5) as pool:
            futures = [pool.submit(_fetch_one_feed, feed, proxy_url) for feed in http_feeds]
            for fut in as_completed(futures):
                results.append(fut.result())
    if gmail_feeds:
        results.extend(gmail_imap.fetch_gmail_feeds(gmail_feeds, proxy_url))
    return _persist_fetch_results(db_path, results)
