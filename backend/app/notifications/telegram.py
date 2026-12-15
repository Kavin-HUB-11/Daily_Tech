"""Telegram delivery over the Bot API (plain text, no parse_mode, so no markup errors)."""
from __future__ import annotations

import logging

import httpx

log = logging.getLogger(__name__)
API_BASE = "https://api.telegram.org"
MAX_MESSAGE_CHARS = 4000  # Telegram limit is 4096


class DeliveryError(Exception):
    pass


class TelegramSender:
    def __init__(self, bot_token: str, chat_id: str, client: httpx.Client | None = None) -> None:
        self._token = bot_token
        self.chat_id = chat_id
        self._client = client or httpx.Client(timeout=15.0)

    def send(self, text: str) -> None:
        """Send text, split into chunks that fit. Raises DeliveryError on any failure.
        The bot token is never written to logs."""
        for chunk in split_message(text):
            try:
                response = self._client.post(
                    f"{API_BASE}/bot{self._token}/sendMessage",
                    json={"chat_id": self.chat_id, "text": chunk, "disable_web_page_preview": True},
                )
            except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
                # httpx.InvalidURL (a malformed token) is not a ValueError, so it is listed explicitly.
                # Report it cleanly, without echoing the token, instead of crashing the whole cycle.
                raise DeliveryError(f"Telegram request failed: {type(exc).__name__}") from exc
            if response.status_code != 200 or not response.json().get("ok"):
                description = response.json().get("description", "") if response.headers.get(
                    "content-type", "").startswith("application/json") else ""
                raise DeliveryError(f"Telegram rejected message: HTTP {response.status_code} {description}")

    def get_me(self) -> str:
        """Used by the setup check. Returns the bot username."""
        try:
            response = self._client.get(f"{API_BASE}/bot{self._token}/getMe")
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
            raise DeliveryError(f"Telegram request failed: {type(exc).__name__}") from exc
        data = response.json()
        if response.status_code != 200 or not data.get("ok"):
            raise DeliveryError(f"Bot token rejected: HTTP {response.status_code}")
        return data["result"]["username"]


def split_message(text: str, limit: int = MAX_MESSAGE_CHARS) -> list[str]:
    """Split on line boundaries so no line is cut in half."""
    chunks, current = [], ""
    for line in text.splitlines(keepends=True):
        if len(line) > limit:
            line = line[: limit - 1] + "\n"
        if len(current) + len(line) > limit:
            chunks.append(current.rstrip("\n"))
            current = ""
        current += line
    if current.strip():
        chunks.append(current.rstrip("\n"))
    return chunks or [""]
