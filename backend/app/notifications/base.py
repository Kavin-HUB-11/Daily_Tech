"""Notification seam. The pipeline only knows this interface.

Telegram (or anything else) implements Notifier later. Until then NullNotifier
is used, so the backend has no notification dependency.
"""
from __future__ import annotations

from typing import Protocol

from sqlalchemy.orm import Session


class Notifier(Protocol):
    def on_new_articles(self, session: Session, article_ids: list[int]) -> None: ...


class NullNotifier:
    def on_new_articles(self, session: Session, article_ids: list[int]) -> None:
        return None
