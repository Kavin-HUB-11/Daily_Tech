"""Pure functions that clean titles, URLs and summaries. No I/O, easy to test."""
from __future__ import annotations

import html
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_TRACKING_PARAMS = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "ref_src", "source"}
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def normalize_url(url: str) -> str:
    """Canonical form used for duplicate detection.

    Lowercases scheme and host, drops default ports, fragments and tracking
    parameters, sorts the remaining query parameters and strips a trailing slash.
    """
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower() or "https"
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    port = parts.port
    netloc = host
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host}:{port}"

    query_pairs = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
    ]
    query = urlencode(sorted(query_pairs))

    path = parts.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    return urlunsplit((scheme, netloc, path, query, ""))


def clean_text(value: str | None) -> str | None:
    """Unescape HTML entities, strip tags and collapse whitespace."""
    if not value:
        return None
    text = html.unescape(value)
    text = _TAG_RE.sub(" ", text)
    text = _WS_RE.sub(" ", text).strip()
    return text or None


def strip_publisher_suffix(title: str, publisher: str | None) -> tuple[str, str | None]:
    """Remove Google News' ' - Publisher' suffix when we know the publisher exactly.

    Exact-match only: a headline that merely contains a dash is never altered.
    """
    if publisher:
        suffix = f" - {publisher}"
        if title.endswith(suffix) and len(title) > len(suffix):
            return title[: -len(suffix)].strip(), publisher
    return title.strip(), None


def split_publisher_suffix_fallback(title: str) -> tuple[str, str | None]:
    """Best-effort split for feed items that carry no <source> element.

    Deliberately strict: the tail must be at most three words and 30 characters,
    otherwise the title is returned unchanged rather than guessing a publisher.
    """
    head, sep, tail = title.rpartition(" - ")
    if sep and head and tail and len(tail) <= 30 and len(tail.split()) <= 3:
        return head.strip(), tail.strip()
    return title.strip(), None


def truncate(value: str | None, limit: int) -> str | None:
    if value is None or len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


def normalize_publisher(name: str | None) -> str | None:
    """Comparable publisher key: lowercase, no 'www.', no leading 'the', punctuation removed."""
    if not name:
        return None
    key = name.strip().lower()
    if key.startswith("www."):
        key = key[4:]
    if key.startswith("the "):
        key = key[4:]
    key = re.sub(r"[^a-z0-9]+", " ", key).strip()
    return key or None
