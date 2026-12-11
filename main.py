"""Single entrypoint running the Mini App web server and Telegram bot together."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os

import aiohttp
from aiogram import Bot
from aiohttp import web

from bot import build_dispatcher, configure_bot_ui
from config import load_config
from db import init_db
from server import create_web_app


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


async def _keep_alive_loop(health_url: str, interval_seconds: int = 600) -> None:
    """Periodically ping the public health endpoint when running in the cloud."""
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        while True:
            await asyncio.sleep(interval_seconds)
            try:
                async with session.get(health_url) as resp:
                    logger.debug("Keep-alive ping %s -> %s", health_url, resp.status)
            except Exception as exc:
                logger.debug("Keep-alive ping failed: %s", exc)


async def run() -> None:
    config = load_config()
    init_db(config.db_path, database_url=config.database_url)
    logger.info(
        "Database backend: %s",
        "PostgreSQL (DATABASE_URL)" if config.database_url else f"SQLite ({config.db_path})",
    )

    bot: Bot | None = Bot(token=config.bot_token) if config.bot_token else None
    app = create_web_app(config, bot=bot)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host=config.host, port=config.port)
    await site.start()
    logger.info("Mini App server running on http://%s:%s", config.host, config.port)

    if bot is None:
        logger.warning("BOT_TOKEN topilmadi. Faqat Mini App server ishlayapti.")
        try:
            await asyncio.Event().wait()
        finally:
            await runner.cleanup()
        return

    dp = build_dispatcher(config)
    await configure_bot_ui(bot, config)
    logger.info("Telegram bot polling boshlandi...")

    keep_alive_task: asyncio.Task[None] | None = None
    if os.getenv("RENDER_EXTERNAL_URL") and config.has_https_mini_app:
        keep_alive_task = asyncio.create_task(
            _keep_alive_loop(f"{config.mini_app_url}/api/health")
        )

    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        if keep_alive_task is not None:
            keep_alive_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await keep_alive_task
        await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
