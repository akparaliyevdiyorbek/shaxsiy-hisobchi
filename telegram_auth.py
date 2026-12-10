"""Telegram Mini App initData verification."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl


@dataclass(frozen=True)
class TelegramUser:
    id: int
    name: str


class InitDataError(ValueError):
    """Raised when Telegram WebApp initData is missing or invalid."""


def verify_init_data(
    init_data: str,
    bot_token: str,
    *,
    max_age_seconds: int = 86400,
    now_ts: int | None = None,
) -> TelegramUser:
    """Verify Telegram WebApp initData signature and extract user info."""
    if not init_data or not bot_token:
        raise InitDataError("Missing initData or bot token")

    pairs = parse_qsl(init_data, keep_blank_values=True)
    data = dict(pairs)
    received_hash = data.pop("hash", None)
    if not received_hash:
        raise InitDataError("Missing hash in initData")

    if max_age_seconds > 0 and "auth_date" in data:
        try:
            auth_date = int(data["auth_date"])
        except ValueError as exc:
            raise InitDataError("Invalid auth_date") from exc
        current = int(time.time()) if now_ts is None else now_ts
        if current - auth_date > max_age_seconds:
            raise InitDataError("initData expired")

    check_string = "\n".join(f"{k}={v}" for k, v in sorted(data.items(), key=lambda item: item[0]))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    expected_hash = hmac.new(
        secret_key, check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(expected_hash, received_hash):
        raise InitDataError("Invalid initData signature")

    raw_user = data.get("user")
    if not raw_user:
        raise InitDataError("Missing user payload in initData")

    try:
        user_obj = json.loads(raw_user)
    except json.JSONDecodeError as exc:
        raise InitDataError("Malformed user JSON") from exc

    if "id" not in user_obj:
        raise InitDataError("Missing user id")

    first = str(user_obj.get("first_name", "")).strip()
    last = str(user_obj.get("last_name", "")).strip()
    username = str(user_obj.get("username", "")).strip()
    display_name = " ".join(p for p in (first, last) if p) or username or str(user_obj["id"])
    return TelegramUser(id=int(user_obj["id"]), name=display_name)
