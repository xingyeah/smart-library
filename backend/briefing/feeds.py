"""RSS/Atom feed management and SSRF URL sanitization for Daily Briefing."""

from dataclasses import dataclass
import ipaddress
from pathlib import Path
import re
import socket
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse, urlunparse

from database import write_tx
from briefing.domains import resolve_feed_domain
from briefing.gmail_imap import is_gmail_uri, validate_gmail_uri

VALID_POOLS = ("public", "interest")
MIN_BODY_CHARS_MIN = 50
MIN_BODY_CHARS_MAX = 2000
_USERINFO_RE = re.compile(r"(https?://)([^/@\s]+)@", re.IGNORECASE)
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")


@dataclass(frozen=True)
class FeedSpec:
    """Validated specification for creating a briefing RSS/Atom feed."""

    name: str
    url: str
    pool: str
    category: str = ""
    min_body_chars: int = 150


def redact_url_userinfo(text: Any) -> str:
    """Mask embedded HTTP userinfo credentials before persisting or logging strings."""
    return _USERINFO_RE.sub(r"\1***@", str(text or ""))


def sanitize_http_url_display(raw_url: Any) -> str:
    """Allow only http/https links for client rendering and strip embedded userinfo."""
    cleaned = str(raw_url or "").strip()
    if not cleaned or "\r" in cleaned or "\n" in cleaned:
        return ""
    try:
        parsed = urlparse(cleaned)
    except ValueError:
        return ""
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return ""
    host = parsed.hostname
    netloc = f"{host}:{parsed.port}" if parsed.port else host
    return urlunparse((parsed.scheme.lower(), netloc, parsed.path, parsed.params, parsed.query, parsed.fragment))


def _is_forbidden_ip(raw_ip: str) -> bool:
    """Return True when IP belongs to loopback, private, CGNAT, link-local, or non-global space."""
    addr = ipaddress.ip_address(raw_ip.split("%", 1)[0])
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if isinstance(addr, ipaddress.IPv4Address) and addr in _CGNAT_NET:
        return True
    return (
        not addr.is_global
        or addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def resolve_verified_public_ip(host: str, port: int) -> str:
    """Resolve host via DNS, verify all returned IPs are public, and return first verified IP."""
    lower = host.lower().rstrip(".")
    if lower in ("localhost", "localhost.localdomain") or lower.endswith(".local"):
        raise ValueError(f"SSRF blocked hostname: {host}")
    try:
        ipaddress.ip_address(lower.split("%", 1)[0])
        if _is_forbidden_ip(lower):
            raise ValueError(f"SSRF blocked IP address: {host}")
        return lower.split("%", 1)[0]
    except ValueError as exc:
        if "SSRF blocked" in str(exc):
            raise
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"DNS lookup failed for host {host}: {exc}") from exc
    if not infos:
        raise ValueError(f"DNS returned no addresses for host: {host}")
    first_ip = ""
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        cand_ip = str(sockaddr[0]).split("%", 1)[0]
        cand_addr = ipaddress.ip_address(cand_ip)
        is_fake_ip = isinstance(cand_addr, ipaddress.IPv4Address) and cand_addr in _FAKE_IP_NET
        if _is_forbidden_ip(cand_ip) and not is_fake_ip:
            raise ValueError(f"SSRF blocked resolved IP {cand_ip} for host {host}")
        first_ip = first_ip or cand_ip
    return first_ip


def validate_public_http_url(raw_url: str, skip_dns: bool = False) -> str:
    """Validate http/https RSS target URL and reject loopback/private/CGNAT/link-local hosts."""
    cleaned = (raw_url or "").strip()
    if not cleaned or "\r" in cleaned or "\n" in cleaned:
        raise ValueError("Feed URL must be non-empty without control characters")
    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"Unsupported feed URL scheme or missing host: {redact_url_userinfo(cleaned)}")
    host = parsed.hostname.lower().rstrip(".")
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        raise ValueError(f"SSRF blocked hostname: {parsed.hostname}")
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
        if _is_forbidden_ip(host):
            raise ValueError(f"SSRF blocked IP address: {parsed.hostname}")
        return cleaned
    except ValueError as exc:
        if "SSRF blocked" in str(exc):
            raise
    if not skip_dns:
        port = parsed.port or (443 if scheme == "https" else 80)
        resolve_verified_public_ip(parsed.hostname, port)
    return cleaned


def list_feeds(conn: Any, only_enabled: bool = False) -> List[Dict[str, Any]]:
    """Return configured briefing feeds ordered by pool, built-in status, and id."""
    where = "WHERE is_enabled = 1" if only_enabled else ""
    rows = conn.execute(
        f"SELECT id, name, url, pool, category, min_body_chars, is_enabled, is_builtin, "
        f"consecutive_failures, last_fetched_at, last_error, created_at "
        f"FROM briefing_feeds {where} ORDER BY pool ASC, is_builtin DESC, id ASC"
    ).fetchall()
    out: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["domain"] = resolve_feed_domain(str(item.get("category") or ""), str(item.get("pool") or "interest"))
        out.append(item)
    return out


def add_feed(db_path: Path, spec: FeedSpec) -> Dict[str, Any]:
    """Validate and insert a custom briefing feed, raising ValueError on a bad spec and IntegrityError on a duplicate URL.

    Takes a path instead of a connection because validation resolves the host, which must not hold the write lock.
    """
    name = (spec.name or "").strip()
    if not name or len(name) > 80:
        raise ValueError("Feed name must be 1..80 characters")
    if spec.pool not in VALID_POOLS:
        raise ValueError(f"pool must be one of {VALID_POOLS}")
    raw_url = (spec.url or "").strip()
    url = validate_gmail_uri(raw_url) if is_gmail_uri(raw_url) else redact_url_userinfo(validate_public_http_url(raw_url))
    min_chars = max(60, min(2000, int(spec.min_body_chars)))
    with write_tx(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO briefing_feeds (name, url, pool, category, min_body_chars, is_builtin) "
            "VALUES (?, ?, ?, ?, ?, 0)",
            (name, url, spec.pool, (spec.category or "").strip()[:40], min_chars),
        )
        row = conn.execute("SELECT * FROM briefing_feeds WHERE id = ?", (cur.lastrowid,)).fetchone()
    item = dict(row)
    item["domain"] = resolve_feed_domain(str(item.get("category") or ""), str(item.get("pool") or "interest"))
    return item


def validate_min_body_chars(value: Any) -> int:
    """Validate that min_body_chars is an integer (not bool) in [MIN_BODY_CHARS_MIN, MIN_BODY_CHARS_MAX]."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"min_body_chars must be an integer in [{MIN_BODY_CHARS_MIN}, {MIN_BODY_CHARS_MAX}]")
    if value < MIN_BODY_CHARS_MIN or value > MIN_BODY_CHARS_MAX:
        raise ValueError(f"min_body_chars must be in [{MIN_BODY_CHARS_MIN}, {MIN_BODY_CHARS_MAX}]")
    return value


def update_feed_min_chars(conn: Any, feed_id: int, min_body_chars: int) -> Optional[Dict[str, Any]]:
    """Update a feed's min_body_chars inside a transaction, returning enriched row or None if absent."""
    validated = validate_min_body_chars(min_body_chars)
    row = conn.execute("SELECT id FROM briefing_feeds WHERE id = ?", (feed_id,)).fetchone()
    if not row:
        return None
    conn.execute("UPDATE briefing_feeds SET min_body_chars = ? WHERE id = ?", (validated, feed_id))
    updated = conn.execute("SELECT * FROM briefing_feeds WHERE id = ?", (feed_id,)).fetchone()
    item = dict(updated)
    item["domain"] = resolve_feed_domain(str(item.get("category") or ""), str(item.get("pool") or "interest"))
    return item


def toggle_feed(conn: Any, feed_id: int, is_enabled: bool) -> Optional[Dict[str, Any]]:
    """Idempotently set feed enabled flag and return updated row or None if absent."""
    row = conn.execute("SELECT id FROM briefing_feeds WHERE id = ?", (feed_id,)).fetchone()
    if not row:
        return None
    conn.execute("UPDATE briefing_feeds SET is_enabled = ? WHERE id = ?", (1 if is_enabled else 0, feed_id))
    updated = conn.execute("SELECT * FROM briefing_feeds WHERE id = ?", (feed_id,)).fetchone()
    return dict(updated)


def delete_feed(conn: Any, feed_id: int) -> bool:
    """Delete a custom feed; protect built-in feeds (is_builtin=1) with ValueError."""
    row = conn.execute("SELECT id, is_builtin FROM briefing_feeds WHERE id = ?", (feed_id,)).fetchone()
    if not row:
        return False
    if int(row["is_builtin"]) == 1:
        raise ValueError("builtin_protected")
    conn.execute("DELETE FROM briefing_feeds WHERE id = ?", (feed_id,))
    return True
