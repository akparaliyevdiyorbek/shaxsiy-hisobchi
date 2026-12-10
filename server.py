"""aiohttp web server serving the Telegram Mini App and JSON/Excel API."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from aiogram import Bot
from aiogram.types import BufferedInputFile
from aiohttp import web

from config import Config
from db import add_transaction, compute_summary, delete_transaction, list_transactions, upsert_user
from excel_export import build_excel_bytes
from telegram_auth import InitDataError, TelegramUser, verify_init_data


BASE_DIR = Path(__file__).resolve().parent
MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _resolve_user(request: web.Request, config: Config) -> TelegramUser:
    init_data = (
        request.headers.get("X-Telegram-Init-Data")
        or request.query.get("initData")
        or ""
    ).strip()

    if init_data and config.bot_token:
        user = verify_init_data(init_data, config.bot_token)
        upsert_user(
            config.db_path,
            user_id=user.id,
            full_name=user.name,
            tz=config.tz,
            database_url=config.database_url,
        )
        return user

    if config.dev_mode:
        return TelegramUser(id=config.dev_user_id, name="Test foydalanuvchi")

    raise InitDataError("Telegram orqali kiring (initData topilmadi).")


def _parse_filters(request: web.Request) -> tuple[str | None, str | None]:
    raw_month = (request.query.get("month") or "").strip()
    month = raw_month if MONTH_RE.fullmatch(raw_month) else None
    raw_type = (request.query.get("type") or "").strip()
    entry_type = raw_type if raw_type in ("k", "c") else None
    return month, entry_type


def create_web_app(config: Config, bot: Bot | None = None) -> web.Application:
    app = web.Application()
    index_path = BASE_DIR / "index.html"

    async def handle_index(_request: web.Request) -> web.Response:
        return web.FileResponse(index_path)

    async def handle_health(_request: web.Request) -> web.Response:
        return web.json_response({"ok": True})

    async def handle_list(request: web.Request) -> web.Response:
        try:
            user = _resolve_user(request, config)
        except InitDataError as exc:
            return web.json_response({"error": str(exc)}, status=401)

        month, entry_type = _parse_filters(request)
        # Summary is computed over all entries of the selected month (not filtered by type tab)
        month_rows = list_transactions(
            config.db_path,
            user_id=user.id,
            month=month,
            database_url=config.database_url,
        )
        items = (
            [r for r in month_rows if r["type"] == entry_type]
            if entry_type in ("k", "c")
            else month_rows
        )
        return web.json_response(
            {
                "user": {"id": user.id, "name": user.name},
                "items": items,
                "summary": compute_summary(month_rows),
            }
        )

    async def handle_create(request: web.Request) -> web.Response:
        try:
            user = _resolve_user(request, config)
        except InitDataError as exc:
            return web.json_response({"error": str(exc)}, status=401)

        try:
            body: dict[str, Any] = await request.json()
        except Exception:
            return web.json_response({"error": "Noto'g'ri JSON so'rov."}, status=400)

        entry_type = str(body.get("type", "")).strip()
        reason = str(body.get("reason", "")).strip()
        date_str = str(body.get("date", "")).strip()
        try:
            amount = float(body.get("amount", 0))
        except (TypeError, ValueError):
            amount = 0.0

        if entry_type not in ("k", "c"):
            return web.json_response({"error": "Turi 'k' yoki 'c' bo'lishi kerak."}, status=400)
        if not reason:
            return web.json_response({"error": "Nima uchun ekanini yozing."}, status=400)
        if not (amount > 0):
            return web.json_response({"error": "Summa 0 dan katta bo'lishi kerak."}, status=400)
        if date_str and not DATE_RE.fullmatch(date_str):
            return web.json_response({"error": "Sana YYYY-MM-DD formatida bo'lsin."}, status=400)

        item = add_transaction(
            config.db_path,
            user_id=user.id,
            user_name=user.name,
            entry_type=entry_type,
            reason=reason,
            amount=amount,
            tz=config.tz,
            date_str=date_str or None,
            database_url=config.database_url,
        )
        return web.json_response({"item": item}, status=201)

    async def handle_delete(request: web.Request) -> web.Response:
        try:
            user = _resolve_user(request, config)
        except InitDataError as exc:
            return web.json_response({"error": str(exc)}, status=401)

        try:
            tx_id = int(request.match_info["id"])
        except ValueError:
            return web.json_response({"error": "Noto'g'ri ID."}, status=400)

        deleted = delete_transaction(
            config.db_path,
            user_id=user.id,
            tx_id=tx_id,
            database_url=config.database_url,
        )
        if not deleted:
            return web.json_response({"error": "Yozuv topilmadi."}, status=404)
        return web.json_response({"ok": True})

    async def handle_export_xlsx(request: web.Request) -> web.Response:
        try:
            user = _resolve_user(request, config)
        except InitDataError as exc:
            return web.json_response({"error": str(exc)}, status=401)

        month, entry_type = _parse_filters(request)
        rows = list_transactions(
            config.db_path,
            user_id=user.id,
            month=month,
            entry_type=entry_type,
            database_url=config.database_url,
        )
        period_label = month or "Barcha vaqt"
        xlsx_bytes = build_excel_bytes(rows, period_label=period_label)
        filename = f"hisobot-{month}.xlsx" if month else "hisobot.xlsx"
        return web.Response(
            body=xlsx_bytes,
            headers={
                "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
            },
        )

    async def handle_send_excel(request: web.Request) -> web.Response:
        try:
            user = _resolve_user(request, config)
        except InitDataError as exc:
            return web.json_response({"error": str(exc)}, status=401)

        if bot is None:
            return web.json_response({"error": "Bot ulanmagan."}, status=503)

        try:
            body: dict[str, Any] = await request.json()
        except Exception:
            body = {}

        raw_month = str(body.get("month", "")).strip()
        month = raw_month if MONTH_RE.fullmatch(raw_month) else None
        raw_type = str(body.get("type", "")).strip()
        entry_type = raw_type if raw_type in ("k", "c") else None

        rows = list_transactions(
            config.db_path,
            user_id=user.id,
            month=month,
            entry_type=entry_type,
            database_url=config.database_url,
        )
        if not rows:
            return web.json_response({"error": "Yuborish uchun yozuv yo'q."}, status=400)

        period_label = month or "Barcha vaqt"
        xlsx_bytes = build_excel_bytes(rows, period_label=period_label)
        filename = f"hisobot-{month}.xlsx" if month else "hisobot.xlsx"
        await bot.send_document(
            chat_id=user.id,
            document=BufferedInputFile(xlsx_bytes, filename=filename),
            caption=f"📊 Excel hisobot ({period_label}) — {len(rows)} ta yozuv.",
        )
        return web.json_response({"ok": True})

    app.router.add_get("/", handle_index)
    app.router.add_get("/api/health", handle_health)
    app.router.add_get("/api/transactions", handle_list)
    app.router.add_post("/api/transactions", handle_create)
    app.router.add_delete("/api/transactions/{id}", handle_delete)
    app.router.add_get("/api/export.xlsx", handle_export_xlsx)
    app.router.add_post("/api/send-excel", handle_send_excel)
    return app
