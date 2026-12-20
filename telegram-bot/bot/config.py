"""Configuration loaded strictly from .env / environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BOT_DIR = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class BotConfig:
    telegram_bot_token: str
    authorized_chat_ids: frozenset[int]
    backend_url: str
    bot_service_api_key: str
    alert_poll_interval_seconds: float = 3.0


def parse_chat_ids(raw: str) -> frozenset[int]:
    ids: set[int] = set()
    for token in (raw or "").split(","):
        cleaned = token.strip()
        if not cleaned:
            continue
        try:
            ids.add(int(cleaned))
        except ValueError:
            continue
    return frozenset(ids)


def load_bot_config(env_file: Path | None = None) -> BotConfig:
    target = env_file or (BOT_DIR / ".env")
    if target.exists():
        load_dotenv(dotenv_path=target, override=False)

    return BotConfig(
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
        authorized_chat_ids=parse_chat_ids(os.getenv("AUTHORIZED_TELEGRAM_CHAT_IDS", "")),
        backend_url=os.getenv("BACKEND_URL", "http://127.0.0.1:8000").strip().rstrip("/"),
        bot_service_api_key=os.getenv("BOT_SERVICE_API_KEY", "").strip(),
        alert_poll_interval_seconds=max(
            1.0, float(os.getenv("ALERT_POLL_INTERVAL_SECONDS", "3"))
        ),
    )
