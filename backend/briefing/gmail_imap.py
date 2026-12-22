"""Read-only Gmail IMAP newsletter fetcher with optional HTTP CONNECT proxy tunneling."""

import datetime
from email import message_from_bytes
from email.header import decode_header, make_header
from email.utils import parseaddr
import hashlib
from html.parser import HTMLParser
import imaplib
import logging
import os
from pathlib import Path
import re
import socket
import ssl
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import config

logger = logging.getLogger("briefing.gmail_imap")

GMAIL_IMAP_HOST = "imap.gmail.com"
GMAIL_IMAP_PORT = 993
GMAIL_URI_PREFIX = "gmail://"
IMAP_TIMEOUT_SEC = 20.0
MAX_GMAIL_MESSAGES = 25
MAX_BODY_CHARS = 8000
LOOKBACK_DAYS = 15
MIN_BODY_CHARS = 60

_SENDER_RE = re.compile(r"^[a-z0-9._%+\-@]+$")
_LABEL_BAD_RE = re.compile(r'[\r\n\x00-\x1f"]')
_NOISE_SUBJECT_RE = re.compile(
    r"给你发了消息|条动态更新|新推荐好友|关系网络中|共享了一些 Google 账号数据|安全警报|验证码|"
    r"security alert|verify your email|verification code|claim your \$|\d+%\s*off\b|"
    r"best offer|sale is on|days left to see|year-end budget|feels like your style",
    re.I,
)
_UNSUB_TAIL_RE = re.compile(
    r"(?im)^\s*(?:to\s+unsubscribe|unsubscribe|you\s+(?:are\s+receiving|received)\s+this\s+(?:email|message)|"
    r"manage\s+your\s+(?:email\s+)?preferences|不想再接收|退订|取消订阅).*$"
)


def _utc_iso(dt: Optional[datetime.datetime] = None) -> str:
    if dt is None:
        target = datetime.datetime.now(datetime.timezone.utc)
    elif dt.tzinfo is None:
        target = dt.replace(tzinfo=datetime.timezone.utc)
    else:
        target = dt.astimezone(datetime.timezone.utc)
    return target.strftime("%Y-%m-%dT%H:%M:%SZ")


def is_gmail_uri(raw_url: Any) -> bool:
    """Return True when URI uses the internal gmail:// scheme."""
    return str(raw_url or "").strip().lower().startswith(GMAIL_URI_PREFIX)


def parse_gmail_uri(raw_url: str) -> Optional[Tuple[str, str]]:
    """Parse gmail://label/<name> or gmail://sender/<email_or_domain>, returning (kind, value)."""
    cleaned = str(raw_url or "").strip()
    if not cleaned.lower().startswith(GMAIL_URI_PREFIX):
        return None
    rest = cleaned[len(GMAIL_URI_PREFIX) :]
    if "/" not in rest:
        return None
    kind, value = rest.split("/", 1)
    kind = kind.strip().lower()
    value = value.strip()
    if not value or len(value) > 80 or _LABEL_BAD_RE.search(value):
        return None
    if kind == "label":
        return ("label", value)
    if kind == "sender":
        low = value.lower()
        if "." not in low or not _SENDER_RE.match(low):
            return None
        return ("sender", low)
    return None


def validate_gmail_uri(raw_url: str) -> str:
    """Validate and normalize a gmail:// feed URI, raising ValueError on malformed syntax."""
    parsed = parse_gmail_uri(raw_url)
    if not parsed:
        raise ValueError("Gmail 订阅地址格式无效，请使用 gmail://label/Newsletter 或 gmail://sender/news@example.com")
    kind, value = parsed
    return f"{GMAIL_URI_PREFIX}{kind}/{value}"


def _strip_quotes(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        return val[1:-1].strip()
    return val


def _read_dotenv_fallback(env_path: Path) -> Dict[str, str]:
    found: Dict[str, str] = {}
    if not env_path.is_file():
        return found
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, val = stripped.split("=", 1)
            key = key.strip()
            if key in ("GMAIL_IMAP_EMAIL", "GMAIL_IMAP_APP_PASSWORD"):
                found[key] = _strip_quotes(val)
    except OSError as exc:
        logger.warning("Failed reading local/.env for Gmail IMAP: %s", exc)
    return found


def load_gmail_credentials() -> Tuple[str, str]:
    """Load Gmail IMAP email and app password from env or local/.env without logging secrets."""
    email_addr = _strip_quotes(os.environ.get("GMAIL_IMAP_EMAIL") or "")
    app_pwd = _strip_quotes(os.environ.get("GMAIL_IMAP_APP_PASSWORD") or "")
    if not email_addr or not app_pwd:
        fallback = _read_dotenv_fallback(config.BASE_DIR / "local" / ".env")
        email_addr = email_addr or fallback.get("GMAIL_IMAP_EMAIL", "")
        app_pwd = app_pwd or fallback.get("GMAIL_IMAP_APP_PASSWORD", "")
    app_pwd = re.sub(r"\s+", "", app_pwd)
    return email_addr, app_pwd


def mask_email(addr: str) -> str:
    """Return a privacy-safe masked email string for logs and API status responses."""
    raw = (addr or "").strip()
    if "@" not in raw:
        return ""
    local, domain = raw.split("@", 1)
    head = local[:1] if local else "*"
    return f"{head}***@{domain}"


def _open_tunnel_socket(proxy_url: str, target_host: str, target_port: int) -> socket.socket:
    parsed = urlparse(proxy_url)
    p_host = parsed.hostname or ""
    p_port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    sock = socket.create_connection((p_host, p_port), timeout=IMAP_TIMEOUT_SEC)
    try:
        connect_req = f"CONNECT {target_host}:{target_port} HTTP/1.1\r\nHost: {target_host}:{target_port}\r\n\r\n"
        sock.sendall(connect_req.encode("ascii"))
        resp = b""
        while b"\r\n\r\n" not in resp and len(resp) < 4096:
            chunk = sock.recv(1024)
            if not chunk:
                break
            resp += chunk
        status_line = resp.split(b"\r\n", 1)[0].decode("latin1", errors="ignore")
        if " 200 " not in status_line:
            raise OSError(f"HTTP proxy CONNECT failed: {status_line[:120]}")
        return sock
    except Exception:
        sock.close()
        raise


class _ProxyIMAP4SSL(imaplib.IMAP4_SSL):
    """IMAP4_SSL client tunneling through an HTTP CONNECT proxy using stdlib sockets only."""

    def __init__(self, proxy_url: str, host: str, port: int) -> None:
        self._proxy_url = proxy_url
        super().__init__(host=host, port=port, timeout=IMAP_TIMEOUT_SEC)

    def _create_socket(self, timeout: Optional[float]) -> socket.socket:
        raw_sock = _open_tunnel_socket(self._proxy_url, self.host, self.port)
        raw_sock.settimeout(timeout)
        ctx = self.ssl_context or ssl.create_default_context()
        return ctx.wrap_socket(raw_sock, server_hostname=self.host)


def _open_imap_client(proxy_url: str) -> imaplib.IMAP4_SSL:
    if proxy_url:
        return _ProxyIMAP4SSL(proxy_url, GMAIL_IMAP_HOST, GMAIL_IMAP_PORT)
    return imaplib.IMAP4_SSL(GMAIL_IMAP_HOST, GMAIL_IMAP_PORT, timeout=IMAP_TIMEOUT_SEC)


class _EmailHtmlStripper(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._chunks: List[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag.lower() in ("script", "style", "noscript", "head"):
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low in ("script", "style", "noscript", "head") and self._skip_depth > 0:
            self._skip_depth -= 1
        elif self._skip_depth == 0 and low in ("p", "div", "br", "li", "tr", "footer"):
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self._chunks.append(data)

    def get_text(self) -> str:
        raw = "".join(self._chunks)
        lines = [" ".join(ln.split()) for ln in raw.splitlines()]
        return "\n".join(ln for ln in lines if ln)


def _decode_mime_header(raw_val: Any) -> str:
    text = str(raw_val or "").strip()
    if not text:
        return ""
    try:
        return " ".join(str(make_header(decode_header(text))).split())
    except Exception:
        return " ".join(text.split())


def _decode_part_payload(part: Any) -> str:
    raw = part.get_payload(decode=True)
    if not isinstance(raw, (bytes, bytearray)):
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def _collect_mime_parts(msg: Any) -> Tuple[List[str], List[str]]:
    plain_parts: List[str] = []
    html_parts: List[str] = []
    parts = [p for p in msg.walk() if p.get_content_disposition() != "attachment"] if msg.is_multipart() else [msg]
    for part in parts:
        ctype = part.get_content_type()
        if ctype == "text/html":
            html_parts.append(_decode_part_payload(part))
        elif ctype == "text/plain" or not msg.is_multipart():
            plain_parts.append(_decode_part_payload(part))
    return plain_parts, html_parts


def _extract_email_body(msg: Any) -> str:
    plain_parts, html_parts = _collect_mime_parts(msg)
    text = "\n".join(p.strip() for p in plain_parts if p.strip())
    if len(text) < MIN_BODY_CHARS and html_parts:
        stripper = _EmailHtmlStripper()
        stripper.feed("\n".join(html_parts))
        stripper.close()
        text = stripper.get_text()
    cut_floor = int(len(text) * 0.7)
    for match in _UNSUB_TAIL_RE.finditer(text):
        if match.start() >= cut_floor:
            text = text[: match.start()].rstrip()
            break
    return " ".join(text.split())[:MAX_BODY_CHARS]


def _parse_email_date(raw_date: str, fallback_iso: str) -> str:
    from briefing.fetch import parse_published_at

    return parse_published_at(raw_date, fallback_iso)


def parse_email_bytes(raw_bytes: bytes, fetched_iso: str) -> Optional[Dict[str, str]]:
    """Parse raw RFC 822 email bytes into a feed_items record dict plus sender_email."""
    msg = message_from_bytes(raw_bytes)
    title = _decode_mime_header(msg.get("Subject"))[:200]
    body_text = _extract_email_body(msg)
    if not title or _NOISE_SUBJECT_RE.search(title) or len(body_text) < MIN_BODY_CHARS:
        return None
    _, sender_email = parseaddr(_decode_mime_header(msg.get("From")))
    sender_email = sender_email.lower().strip()
    published_at = _parse_email_date(str(msg.get("Date") or ""), fetched_iso)
    content_hash = hashlib.sha256(f"{title}\n{body_text[:1000]}".encode("utf-8")).hexdigest()
    raw_mid = str(msg.get("Message-ID") or "").strip().strip("<>")[:240]
    guid = f"gmail:{raw_mid}" if raw_mid else f"gmail:{content_hash}"
    return {
        "guid": guid,
        "title": title,
        "link": "",
        "published_at": published_at,
        "body_text": body_text,
        "content_hash": content_hash,
        "fetched_at": fetched_iso,
        "sender_email": sender_email,
    }


def _match_sender_feed(sender_email: str, sender_feeds: List[Tuple[str, int]]) -> Optional[int]:
    if not sender_email:
        return None
    for rule, feed_id in sender_feeds:
        if "@" in rule:
            if sender_email == rule:
                return feed_id
        elif sender_email.endswith(f"@{rule}") or sender_email.endswith(f".{rule}"):
            return feed_id
    return None


def _fetch_msg_date_ts(imap: imaplib.IMAP4_SSL, mid: bytes) -> float:
    from email.utils import parsedate_to_datetime

    f_status, msg_data = imap.fetch(mid, "(BODY.PEEK[HEADER.FIELDS (DATE)])")
    if f_status != "OK" or not msg_data:
        return 0.0
    raw_hdr = next((part[1] for part in msg_data if isinstance(part, tuple) and isinstance(part[1], bytes)), b"")
    try:
        dt = parsedate_to_datetime(str(message_from_bytes(raw_hdr).get("Date") or ""))
        return dt.timestamp()
    except Exception:
        return 0.0


def _pick_newest_msg_ids(imap: imaplib.IMAP4_SSL, msg_ids: List[bytes], limit: int) -> List[bytes]:
    """Return up to `limit` newest message IDs regardless of IMAP server sequence order."""
    if len(msg_ids) <= limit:
        return list(msg_ids)
    first_ts = _fetch_msg_date_ts(imap, msg_ids[0])
    last_ts = _fetch_msg_date_ts(imap, msg_ids[-1])
    if first_ts >= last_ts:
        return msg_ids[:limit]
    return list(reversed(msg_ids[-limit:]))


def _select_and_fetch_label(
    imap: imaplib.IMAP4_SSL,
    label: str,
    fetched_iso: str,
    max_messages: int = MAX_GMAIL_MESSAGES,
) -> Tuple[bool, List[Dict[str, str]], str]:
    escaped = label.replace("\\", "\\\\").replace('"', '\\"')
    status, _ = imap.select(f'"{escaped}"', readonly=True)
    if status != "OK":
        return False, [], f"Gmail 标签不存在或无法读取: {label}"
    since_str = (datetime.date.today() - datetime.timedelta(days=LOOKBACK_DAYS)).strftime("%d-%b-%Y")
    s_status, data = imap.search(None, f'(SINCE "{since_str}")')
    if s_status != "OK":
        return False, [], f"Gmail 搜索标签失败: {label}"
    msg_ids = _pick_newest_msg_ids(imap, (data[0] or b"").split(), max_messages)
    parsed_items: List[Dict[str, str]] = []
    for mid in msg_ids:
        f_status, msg_data = imap.fetch(mid, "(BODY.PEEK[])")
        if f_status != "OK" or not msg_data:
            continue
        raw_bytes = next((part[1] for part in msg_data if isinstance(part, tuple) and isinstance(part[1], bytes)), b"")
        if not raw_bytes:
            continue
        item = parse_email_bytes(raw_bytes, fetched_iso)
        if item is not None:
            parsed_items.append(item)
    return True, parsed_items, ""


def _safe_error(exc: Exception, password: str) -> str:
    msg = str(exc)
    if password:
        msg = msg.replace(password, "***")
    return msg[:300]


def _close_imap_quietly(imap: Optional[imaplib.IMAP4_SSL]) -> None:
    if imap is None:
        return
    try:
        imap.logout()
    except (OSError, imaplib.IMAP4.error) as exc:
        logger.debug("Ignoring IMAP logout error: %s", exc)


def _partition_gmail_feeds(
    gmail_feeds: List[Dict[str, Any]], fetched_iso: str
) -> Tuple[List[Tuple[Dict[str, Any], str]], List[Tuple[str, int]], Dict[int, Dict[str, Any]]]:
    label_feeds: List[Tuple[Dict[str, Any], str]] = []
    sender_rules: List[Tuple[str, int]] = []
    results: Dict[int, Dict[str, Any]] = {}
    for feed in gmail_feeds:
        fid = int(feed["id"])
        parsed = parse_gmail_uri(str(feed.get("url") or ""))
        if not parsed:
            results[fid] = {"feed_id": fid, "ok": False, "items": [], "error": "无效的 gmail:// 地址", "fetched_iso": fetched_iso}
            continue
        kind, val = parsed
        if kind == "label":
            label_feeds.append((feed, val))
        else:
            sender_rules.append((val, fid))
            results[fid] = {"feed_id": fid, "ok": True, "items": [], "error": "", "fetched_iso": fetched_iso}
    return label_feeds, sender_rules, results


def _route_label_items(
    items: List[Dict[str, str]], sender_rules: List[Tuple[str, int]], results: Dict[int, Dict[str, Any]]
) -> List[Dict[str, str]]:
    unmatched: List[Dict[str, str]] = []
    for item in items:
        target_fid = _match_sender_feed(item.pop("sender_email", ""), sender_rules)
        if target_fid is not None:
            results[target_fid]["items"].append(item)
        else:
            unmatched.append(item)
    return unmatched


def _apply_session_failure(
    results: Dict[int, Dict[str, Any]],
    feed_groups: Tuple[List[Tuple[Dict[str, Any], str]], List[Tuple[str, int]]],
    err_meta: Tuple[str, str],
) -> None:
    label_feeds, sender_rules = feed_groups
    err, fetched_iso = err_meta
    for feed, _ in label_feeds:
        fid = int(feed["id"])
        if fid not in results:
            results[fid] = {"feed_id": fid, "ok": False, "items": [], "error": err, "fetched_iso": fetched_iso}
    for _, fid in sender_rules:
        if not results[fid]["items"]:
            results[fid].update({"ok": False, "error": err})


def fetch_gmail_feeds(gmail_feeds: List[Dict[str, Any]], proxy_url: str) -> List[Dict[str, Any]]:
    """Fetch all enabled gmail:// feeds over one read-only IMAP session and route sender rules."""
    fetched_iso = _utc_iso()
    email_addr, app_pwd = load_gmail_credentials()
    if not email_addr or not app_pwd:
        err = "Gmail IMAP 未配置（请在 local/.env 设置 GMAIL_IMAP_EMAIL 与 GMAIL_IMAP_APP_PASSWORD）"
        return [{"feed_id": int(f["id"]), "ok": False, "items": [], "error": err, "fetched_iso": fetched_iso} for f in gmail_feeds]
    label_feeds, sender_rules, results = _partition_gmail_feeds(gmail_feeds, fetched_iso)
    if not label_feeds:
        _apply_session_failure(results, (label_feeds, sender_rules), ("请先添加一个 Gmail 标签源（例如 gmail://label/Newsletter）", fetched_iso))
        return list(results.values())
    imap: Optional[imaplib.IMAP4_SSL] = None
    try:
        imap = _open_imap_client(proxy_url)
        imap.login(email_addr, app_pwd)
        for feed, label in label_feeds:
            fid = int(feed["id"])
            ok, items, err = _select_and_fetch_label(imap, label, fetched_iso)
            bucket = _route_label_items(items, sender_rules, results) if ok else []
            results[fid] = {"feed_id": fid, "ok": ok, "items": bucket, "error": err, "fetched_iso": fetched_iso}
    except Exception as exc:
        err = _safe_error(exc, app_pwd)
        logger.warning("Gmail IMAP session failed (%s): %s", mask_email(email_addr), err)
        _apply_session_failure(results, (label_feeds, sender_rules), (err, fetched_iso))
    finally:
        _close_imap_quietly(imap)
    return list(results.values())


def test_gmail_connection(label: str = "Newsletter", proxy_url: str = "") -> Dict[str, Any]:
    """Perform a read-only IMAP probe for a Gmail label without mutating DB or mail flags."""
    email_addr, app_pwd = load_gmail_credentials()
    if not email_addr or not app_pwd:
        return {"ok": False, "configured": False, "error": "未配置 GMAIL_IMAP_EMAIL / GMAIL_IMAP_APP_PASSWORD"}
    target_label = (label or "Newsletter").strip()
    if _LABEL_BAD_RE.search(target_label):
        return {"ok": False, "configured": True, "error": "标签名包含非法字符"}
    imap: Optional[imaplib.IMAP4_SSL] = None
    try:
        imap = _open_imap_client(proxy_url)
        imap.login(email_addr, app_pwd)
        escaped = target_label.replace("\\", "\\\\").replace('"', '\\"')
        status, _ = imap.select(f'"{escaped}"', readonly=True)
        if status != "OK":
            return {"ok": False, "configured": True, "email_masked": mask_email(email_addr), "error": f"Gmail 标签不存在或无法读取: {target_label}"}
        since_str = (datetime.date.today() - datetime.timedelta(days=LOOKBACK_DAYS)).strftime("%d-%b-%Y")
        s_status, data = imap.search(None, f'(SINCE "{since_str}")')
        if s_status != "OK":
            return {"ok": False, "configured": True, "email_masked": mask_email(email_addr), "error": f"Gmail 搜索标签失败: {target_label}"}
        msg_ids = (data[0] or b"").split()
        subjects: List[str] = []
        for mid in _pick_newest_msg_ids(imap, msg_ids, 3):
            f_status, msg_data = imap.fetch(mid, "(BODY.PEEK[HEADER.FIELDS (SUBJECT)])")
            if f_status != "OK" or not msg_data:
                continue
            raw_hdr = next((part[1] for part in msg_data if isinstance(part, tuple) and isinstance(part[1], bytes)), b"")
            subj = _decode_mime_header(message_from_bytes(raw_hdr).get("Subject"))[:120]
            if subj:
                subjects.append(subj)
        return {"ok": True, "configured": True, "email_masked": mask_email(email_addr), "label": target_label, "recent_count": len(msg_ids), "sample_subjects": subjects}
    except Exception as exc:
        return {"ok": False, "configured": True, "email_masked": mask_email(email_addr), "error": _safe_error(exc, app_pwd)}
    finally:
        _close_imap_quietly(imap)
