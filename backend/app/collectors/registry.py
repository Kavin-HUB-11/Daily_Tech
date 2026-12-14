"""Maps adapter keys to classes and holds the default source configuration.

Adding a source: write an adapter, add it to ADAPTERS, add a row to DEFAULT_SOURCES.
Nothing in the pipeline needs to change.
"""
from __future__ import annotations

from app.collectors.arxiv import ArxivAdapter
from app.collectors.base import SourceAdapter
from app.collectors.google_news import GoogleNewsAdapter
from app.collectors.hackernews import HackerNewsAdapter

ADAPTERS: dict[str, type[SourceAdapter]] = {
    HackerNewsAdapter.adapter_key: HackerNewsAdapter,
    GoogleNewsAdapter.adapter_key: GoogleNewsAdapter,
    ArxivAdapter.adapter_key: ArxivAdapter,
}

DEFAULT_SOURCES: list[dict] = [
    {
        "key": "hackernews-top",
        "name": "Hacker News (top stories)",
        "adapter": "hackernews",
        "endpoint": "https://hacker-news.firebaseio.com/v0",
        "source_type": "community",
        "categories": "Software Development and Programming,Big Tech Companies and Startups",
        "credibility": 0.6,
    },
    {
        "key": "google-news-ai",
        "name": "Google News: Artificial intelligence",
        "adapter": "google_news_rss",
        "endpoint": "https://news.google.com/rss/search?q=artificial+intelligence&hl=en-IN&gl=IN&ceid=IN:en",
        "source_type": "aggregator",
        "categories": "Artificial Intelligence and Generative AI",
        "credibility": 0.7,
    },
    {
        "key": "google-news-cybersecurity",
        "name": "Google News: Cybersecurity vulnerabilities",
        "adapter": "google_news_rss",
        "endpoint": "https://news.google.com/rss/search?q=cybersecurity+vulnerability+OR+CVE&hl=en-IN&gl=IN&ceid=IN:en",
        "source_type": "aggregator",
        "categories": "Cybersecurity",
        "credibility": 0.7,
    },
    {
        "key": "arxiv-ai",
        "name": "arXiv: AI and machine learning",
        "adapter": "arxiv",
        "endpoint": "https://export.arxiv.org/api/query?search_query=cat:cs.AI+OR+cat:cs.LG+OR+cat:cs.CL&sortBy=submittedDate&sortOrder=descending&max_results=25",
        "source_type": "research",
        "categories": "Artificial Intelligence and Generative AI,Scientific Research and Innovation",
        "credibility": 0.9,
    },
]
