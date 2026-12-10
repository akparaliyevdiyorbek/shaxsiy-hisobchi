"""Single entrypoint running the Mini App web server and Telegram bot together."""

from __future__ import annotations

import asyncio
import logging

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

    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
