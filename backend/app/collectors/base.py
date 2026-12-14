"""Adapter contract and shared HTTP behaviour for news collectors.

A collector turns one configured endpoint into a list of RawArticle objects.
It knows nothing about the database, scheduling or notifications.
"""
from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime

import httpx

import time as _time

from app.processing.fetch import FetchError, UnsafeURLError, validate_url

log = logging.getLogger(__name__)

RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_FEED_BYTES = 5 * 1024 * 1024


@dataclass(frozen=True)
class RawArticle:
    title: str
    url: str
    published_at: datetime | None = None
    summary: str | None = None
    publisher: str | None = None
    external_id: str | None = None


class CollectorError(Exception):
    """Raised when a source cannot be fetched or parsed at all."""


class SourceAdapter(ABC):
    """Base class for every source adapter.

    Subclasses set `adapter_key` and implement `fetch`. Adding a new source means
    writing one subclass and registering it in collectors/registry.py.
    """

    adapter_key: str = ""

    def __init__(self, endpoint: str, *, retries: int = 2, backoff_seconds: float = 1.0):
        self.endpoint = endpoint
        self.retries = retries
        self.backoff_seconds = backoff_seconds

    @abstractmethod
    def fetch(self, client: httpx.Client) -> list[RawArticle]:
        """Return articles from the source. Raise CollectorError if the source is unusable."""

    def get(self, client: httpx.Client, url: str) -> httpx.Response:
        return http_get(
            client,
            url,
            retries=self.retries,
            backoff_seconds=self.backoff_seconds,
        )


def http_get(
    client: httpx.Client,
    url: str,
    *,
    retries: int = 2,
    backoff_seconds: float = 1.0,
) -> httpx.Response:
    """GET with retries on network errors and transient HTTP statuses.

    Retries use exponential backoff. Non-transient errors (for example 404) fail immediately.
    """
    attempt = 0
    while True:
        attempt += 1
        # Policy refusals are permanent and never retried. DNS failures are transient
        # network problems and follow the same retry schedule as other transport errors.
        try:
            validate_url(url)
        except UnsafeURLError as exc:
            raise CollectorError(f"GET {url} refused by URL policy: {exc}") from exc
        except FetchError as exc:
            if attempt > retries:
                raise CollectorError(f"GET {url} failed: {exc}") from exc
            _time.sleep(backoff_seconds * (2 ** (attempt - 1)))
            continue

        try:
            response = client.get(url)
            if response.status_code in RETRYABLE_STATUS and attempt <= retries:
                raise httpx.HTTPStatusError(
                    f"transient status {response.status_code}",
                    request=response.request,
                    response=response,
                )
            response.raise_for_status()
            if len(response.content) > MAX_FEED_BYTES:
                raise CollectorError(f"GET {url} returned more than {MAX_FEED_BYTES} bytes")
            return response
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            transient = isinstance(exc, httpx.TransportError) or (
                isinstance(exc, httpx.HTTPStatusError)
                and exc.response is not None
                and exc.response.status_code in RETRYABLE_STATUS
            )
            if not transient or attempt > retries:
                raise CollectorError(f"GET {url} failed: {exc}") from exc
            delay = backoff_seconds * (2 ** (attempt - 1))
            log.warning("http_retry", extra={"url": url, "attempt": attempt, "delay_s": delay})
            time.sleep(delay)
