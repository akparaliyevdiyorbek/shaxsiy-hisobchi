"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Config:
    bot_token: str
    mini_app_url: str
    host: str
    port: int
    db_path: Path
    tz: timezone
    dev_mode: bool
    dev_user_id: int
    admin_ids: tuple[int, ...] = ()
    database_url: str = ""

    @property
    def has_https_mini_app(self) -> bool:
        return self.mini_app_url.lower().startswith("https://")


def _parse_admin_ids(raw: str) -> tuple[int, ...]:
    ids: list[int] = []
    for part in raw.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        try:
            ids.append(int(cleaned))
        except ValueError:
            continue
    return tuple(dict.fromkeys(ids))


def _clean_database_url(raw: str) -> str:
    url = raw.strip()
    if url.startswith("DATABASE_URL="):
        url = url[len("DATABASE_URL=") :].strip()
    if url.lower().startswith("psql "):
        url = url[5:].strip()
    if len(url) >= 2 and url[0] == url[-1] and url[0] in ("'", '"'):
        url = url[1:-1].strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    return url


def load_config(env_file: Path | None = None) -> Config:
    """Load settings from `.env` and environment variables."""
    load_dotenv(dotenv_path=env_file or (BASE_DIR / ".env"), override=False)

    raw_db = os.getenv("DB_PATH", "data/hisobchi.db").strip() or "data/hisobchi.db"
    db_path = Path(raw_db)
    if not db_path.is_absolute():
        db_path = BASE_DIR / db_path

    tz_hours = int(os.getenv("TZ_OFFSET_HOURS", "5"))
    dev_mode = os.getenv("DEV_MODE", "false").strip().lower() in {"1", "true", "yes", "on"}

    mini_app_url = os.getenv("MINI_APP_URL", "").strip().rstrip("/")
    if not mini_app_url:
        render_url = os.getenv("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
        railway_domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip().strip("/")
        if render_url:
            mini_app_url = render_url
        elif railway_domain:
            mini_app_url = f"https://{railway_domain}"

    raw_db_url = _clean_database_url(os.getenv("DATABASE_URL", ""))

    return Config(
        bot_token=os.getenv("BOT_TOKEN", "").strip(),
        mini_app_url=mini_app_url,
        host=os.getenv("HOST", "0.0.0.0").strip() or "0.0.0.0",
        port=int(os.getenv("PORT", "8080")),
        db_path=db_path,
        tz=timezone(timedelta(hours=tz_hours)),
        dev_mode=dev_mode,
        dev_user_id=int(os.getenv("DEV_USER_ID", "100001")),
        admin_ids=_parse_admin_ids(os.getenv("ADMIN_IDS", "")),
        database_url=raw_db_url,
    )
