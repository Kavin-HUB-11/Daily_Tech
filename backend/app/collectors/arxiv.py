"""arXiv API (Atom feed). Endpoint is a full query URL, e.g.
https://export.arxiv.org/api/query?search_query=cat:cs.AI&sortBy=submittedDate&sortOrder=descending&max_results=25

arXiv asks clients to make no more than one request every three seconds; the
scheduler runs each arXiv source once per interval, which respects that.
"""
from __future__ import annotations

import feedparser
import httpx

from app.collectors.base import CollectorError, RawArticle, SourceAdapter
from app.core.time import parse_struct_time
from app.processing.normalize import clean_text, truncate

SUMMARY_LIMIT = 1500


class ArxivAdapter(SourceAdapter):
    adapter_key = "arxiv"

    def fetch(self, client: httpx.Client) -> list[RawArticle]:
        response = self.get(client, self.endpoint)
        feed = feedparser.parse(response.content)
        if feed.bozo and not feed.entries:
            raise CollectorError(f"unparseable arXiv feed: {feed.bozo_exception}")

        articles: list[RawArticle] = []
        for entry in feed.entries:
            title = clean_text(entry.get("title"))
            link = entry.get("link") or entry.get("id")
            if not title or not link:
                continue
            articles.append(
                RawArticle(
                    title=title,
                    url=link,
                    published_at=parse_struct_time(entry.get("published_parsed")),
                    summary=truncate(clean_text(entry.get("summary")), SUMMARY_LIMIT),
                    publisher="arXiv",
                    external_id=entry.get("id"),
                )
            )
        return articles
