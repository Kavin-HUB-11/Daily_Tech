"""Resolve Google News redirect links to publisher URLs.

Strategy, in order (cheapest first):
1. Decode the URL token locally. Many Google News tokens embed the publisher URL as
   plain bytes inside base64. No network request is made.
2. Fetch the redirect through the hardened PageFetcher (URL policy, robots.txt,
   redirect and size limits). If the final URL left news.google.com, use it. If the page
   declares <link rel="canonical"> on the same host, that wins.
3. Otherwise report "unresolved". Nothing is guessed, and the original link is kept.

Every failure is captured in the returned Resolution. This module never raises for
network, policy or parsing problems.

Resolution statuses: resolved | unresolved | failed | blocked_robots | unsafe_url | not_applicable
"""
from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

from app.processing.fetch import PageFetcher

GOOGLE_NEWS_HOST = "news.google.com"
_URL_IN_BYTES = re.compile(rb"https?://[\x21-\x7e]{4,2048}")
_INVALID_URL_CHARS = re.compile(r'[<>"\s\\]')


@dataclass(frozen=True)
class Resolution:
    canonical_url: str | None
    status: str
    method: str | None = None
    error: str | None = None


def is_google_news_redirect(url: str) -> bool:
    parts = urlsplit(url)
    return (parts.hostname or "") == GOOGLE_NEWS_HOST and "/articles/" in parts.path


def _is_publisher_url(url: str) -> bool:
    parts = urlsplit(url)
    host = parts.hostname or ""
    return (
        parts.scheme in {"http", "https"}
        and "." in host
        and host != GOOGLE_NEWS_HOST
        and not host.endswith(".google.com")
        and len(url) <= 2048
    )


def decode_token_url(url: str) -> str | None:
    """Extract an embedded publisher URL from a Google News token, without network access."""
    token = urlsplit(url).path.rsplit("/", 1)[-1]
    token = token.replace("-", "+").replace("_", "/")
    try:
        raw = base64.b64decode(token + "=" * (-len(token) % 4), validate=False)
    except (binascii.Error, ValueError):
        return None
    match = _URL_IN_BYTES.search(raw)
    if not match:
        return None
    candidate = match.group(0).decode("ascii", "ignore")
    return candidate if _is_publisher_url(candidate) else None


class _CanonicalLinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.canonical: str | None = None

    def handle_starttag(self, tag, attrs):
        if tag != "link" or self.canonical is not None:
            return
        attr = {k.lower(): (v or "") for k, v in attrs}
        rel = attr.get("rel", "").lower().split()
        if "canonical" in rel and attr.get("href"):
            self.canonical = attr["href"].strip()


def extract_canonical_link(html_text: str, page_url: str) -> str | None:
    """Return <link rel=canonical> only when it points to the same host as the page.

    Cross-host canonicals are ignored. They are common on syndication pages and would
    silently change which site a story is attributed to.
    """
    parser = _CanonicalLinkParser()
    try:
        parser.feed(html_text)
    except Exception:  # noqa: BLE001 - malformed HTML must not fail resolution
        return None
    if not parser.canonical or _INVALID_URL_CHARS.search(parser.canonical):
        return None
    candidate = urljoin(page_url, parser.canonical)
    if not _is_publisher_url(candidate):
        return None
    if urlsplit(candidate).hostname != urlsplit(page_url).hostname:
        return None
    return candidate


def resolve_article_url(client: httpx.Client, url: str,
                        fetcher: PageFetcher | None = None) -> Resolution:
    if not is_google_news_redirect(url):
        return Resolution(canonical_url=url, status="not_applicable")

    decoded = decode_token_url(url)
    if decoded:
        return Resolution(canonical_url=decoded, status="resolved", method="token_decode")

    fetcher = fetcher or PageFetcher(client)
    page = fetcher.fetch(url)
    if page.status == "blocked_robots":
        return Resolution(None, "blocked_robots", "http_redirect", page.error)
    if page.status == "unsafe_url":
        return Resolution(None, "unsafe_url", "http_redirect", page.error)
    if page.status != "ok":
        return Resolution(None, "failed", "http_redirect", page.error)

    final_url = page.final_url or url
    if not _is_publisher_url(final_url):
        return Resolution(None, "unresolved", "http_redirect", "redirect stayed on Google News")

    canonical = None
    if "html" in page.content_type.lower():
        canonical = extract_canonical_link(page.body.decode("utf-8", "replace"), final_url)
    return Resolution(
        canonical_url=canonical or final_url,
        status="resolved",
        method="http_canonical" if canonical else "http_redirect",
    )
