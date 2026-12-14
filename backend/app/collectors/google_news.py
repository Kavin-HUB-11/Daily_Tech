"""Google News RSS search feeds (Atom/RSS parsed with feedparser)."""
from __future__ import annotations

import feedparser
import httpx

from app.collectors.base import CollectorError, RawArticle, SourceAdapter
from app.core.time import parse_struct_time
from app.processing.normalize import (
    clean_text,
    split_publisher_suffix_fallback,
    strip_publisher_suffix,
)


class GoogleNewsAdapter(SourceAdapter):
    """Endpoint is a full Google News RSS search URL, e.g.
    https://news.google.com/rss/search?q=artificial+intelligence&hl=en-IN&gl=IN&ceid=IN:en
    """

    adapter_key = "google_news_rss"

    def fetch(self, client: httpx.Client) -> list[RawArticle]:
        response = self.get(client, self.endpoint)
        feed = feedparser.parse(response.content)
        if feed.bozo and not feed.entries:
            raise CollectorError(f"unparseable feed: {feed.bozo_exception}")

        articles: list[RawArticle] = []
        for entry in feed.entries:
            raw_title = clean_text(entry.get("title"))
            link = entry.get("link")
            if not raw_title or not link:
                continue
            source_title = entry.get("source", {}).get("title") if entry.get("source") else None
            if source_title:
                headline, publisher = strip_publisher_suffix(raw_title, source_title)
            else:
                headline, publisher = split_publisher_suffix_fallback(raw_title)
            articles.append(
                RawArticle(
                    title=headline,
                    url=link,
                    published_at=parse_struct_time(entry.get("published_parsed")),
                    summary=clean_text(entry.get("summary")),
                    publisher=publisher,
                    external_id=entry.get("id") or link,
                )
            )
        return articles
