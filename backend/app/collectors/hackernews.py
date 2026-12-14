"""Hacker News via the official Firebase API (no key, no scraping)."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx

from app.collectors.base import CollectorError, RawArticle, SourceAdapter
from app.processing.normalize import clean_text

log = logging.getLogger(__name__)

ITEM_URL = "{base}/item/{item_id}.json"
HN_DISCUSSION_URL = "https://news.ycombinator.com/item?id={item_id}"


class HackerNewsAdapter(SourceAdapter):
    """Endpoint is the API base, e.g. https://hacker-news.firebaseio.com/v0.

    Fetches the top story ids and then each item. A single broken item is
    skipped; it never fails the whole source.
    """

    adapter_key = "hackernews"

    def __init__(self, endpoint: str, *, limit: int = 30, **kwargs):
        super().__init__(endpoint.rstrip("/"), **kwargs)
        self.limit = limit

    def fetch(self, client: httpx.Client) -> list[RawArticle]:
        ids_response = self.get(client, f"{self.endpoint}/topstories.json")
        try:
            story_ids = ids_response.json()
        except ValueError as exc:
            raise CollectorError("topstories response was not JSON") from exc
        if not isinstance(story_ids, list):
            raise CollectorError("topstories response had unexpected shape")

        articles: list[RawArticle] = []
        for item_id in story_ids[: self.limit]:
            try:
                item = self.get(client, ITEM_URL.format(base=self.endpoint, item_id=item_id)).json()
            except CollectorError as exc:
                log.warning("hn_item_skipped", extra={"item_id": item_id, "error": str(exc)})
                continue
            article = self._to_article(item)
            if article:
                articles.append(article)
        return articles

    @staticmethod
    def _to_article(item: dict | None) -> RawArticle | None:
        if not item or item.get("type") != "story" or item.get("deleted") or item.get("dead"):
            return None
        title = clean_text(item.get("title"))
        if not title:
            return None
        item_id = item.get("id")
        url = item.get("url") or HN_DISCUSSION_URL.format(item_id=item_id)
        published = (
            datetime.fromtimestamp(item["time"], tz=timezone.utc) if item.get("time") else None
        )
        host = urlsplit(url).hostname or "news.ycombinator.com"
        return RawArticle(
            title=title,
            url=url,
            published_at=published,
            publisher=host.removeprefix("www."),
            external_id=str(item_id),
        )
