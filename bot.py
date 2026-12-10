"""Telegram bot (@shaxsiyhisobchi31_bot) with 2-button Kirim/Chiqim flow."""

from __future__ import annotations

import html
import logging
import re
from datetime import datetime
from typing import Any

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    MenuButtonWebApp,
    Message,
    ReplyKeyboardMarkup,
    WebAppInfo,
)

from config import Config
from db import add_transaction, get_admin_stats, list_transactions, upsert_user
from excel_export import build_excel_bytes


logger = logging.getLogger(__name__)

BTN_KIRIM = "📥 Kirim"
BTN_CHIQIM = "📤 Chiqim"
KIRIM_TRIGGERS = {BTN_KIRIM, "Kirim", "kirim"}
CHIQIM_TRIGGERS = {BTN_CHIQIM, "Chiqim", "chiqim"}


class EntryStates(StatesGroup):
    waiting_reason = State()
    waiting_amount = State()


def main_keyboard() -> ReplyKeyboardMarkup:
    """Two-button persistent reply keyboard: Kirim and Chiqim."""
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=BTN_KIRIM), KeyboardButton(text=BTN_CHIQIM)]],
        resize_keyboard=True,
        is_persistent=True,
    )


def mini_app_inline_keyboard(config: Config) -> InlineKeyboardMarkup | None:
    """Return an inline Mini App button if MINI_APP_URL is HTTPS."""
    if not config.has_https_mini_app:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📊 Mini Appni ochish",
                    web_app=WebAppInfo(url=config.mini_app_url),
                )
            ]
        ]
    )


def format_sum(value: float) -> str:
    rounded = int(round(value)) if float(value).is_integer() else round(value, 2)
    if isinstance(rounded, int):
        return f"{rounded:,}".replace(",", " ") + " so'm"
    return f"{rounded:,.2f}".replace(",", " ") + " so'm"


def parse_amount(raw: str) -> float | None:
    """Parse user-entered amount like '25000', '25 000', '25,000', or '25000 so'm'."""
    cleaned = raw.strip().lower()
    for suffix in ("so'm", "so‘m", "som", "uzs", "sum"):
        cleaned = cleaned.replace(suffix, "")
    cleaned = cleaned.replace(" ", "").replace("\u00a0", "").replace("_", "")
    if not cleaned:
        return None

    # Handle comma: thousands separator (12,000 or 1,250,000) vs decimal comma (12,5)
    if "," in cleaned and "." not in cleaned:
        if re.fullmatch(r"\d{1,3}(,\d{3})+", cleaned):
            cleaned = cleaned.replace(",", "")
        elif cleaned.count(",") == 1:
            cleaned = cleaned.replace(",", ".")
        else:
            return None
    elif "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(",", "")

    if not re.fullmatch(r"\d+(\.\d{1,2})?", cleaned):
        return None

    value = float(cleaned)
    return value if value > 0 else None


def _display_name(message: Message) -> str:
    user = message.from_user
    if not user:
        return "Foydalanuvchi"
    parts = [p for p in (user.first_name, user.last_name) if p]
    return " ".join(parts) or (user.username or str(user.id))


def create_router(config: Config) -> Router:
    router = Router()

    def _track_user(message: Message) -> None:
        user = message.from_user
        if not user:
            return
        upsert_user(
            config.db_path,
            user_id=user.id,
            username=user.username or "",
            full_name=_display_name(message),
            tz=config.tz,
            database_url=config.database_url,
        )

    async def _start_entry(message: Message, state: FSMContext, entry_type: str) -> None:
        _track_user(message)
        await state.clear()
        await state.set_state(EntryStates.waiting_reason)
        await state.update_data(entry_type=entry_type)
        prompt = (
            "📥 <b>Kirim</b> — nima uchun?\n<i>Masalan: Maosh, Savdo, Sovg'a...</i>"
            if entry_type == "k"
            else "📤 <b>Chiqim</b> — nima uchun?\n<i>Masalan: Non, Taksi, Kommunal...</i>"
        )
        await message.answer(prompt, parse_mode="HTML", reply_markup=main_keyboard())

    @router.message(CommandStart())
    async def cmd_start(message: Message, state: FSMContext) -> None:
        _track_user(message)
        await state.clear()
        text = (
            "Assalomu alaykum! <b>Shaxsiy hisobchi</b> botiga xush kelibsiz.\n\n"
            "Pastdagi tugmalardan birini bosing:\n"
            "• <b>📥 Kirim</b> — tushgan pulni yozish\n"
            "• <b>📤 Chiqim</b> — sarflangan pulni yozish\n\n"
            "Umumiy natija, jadval va Excel uchun Mini Appga kiring."
        )
        await message.answer(text, parse_mode="HTML", reply_markup=main_keyboard())
        inline = mini_app_inline_keyboard(config)
        if inline:
            await message.answer(
                "📊 Umumiy hisobot va Excel uchun Mini App:",
                reply_markup=inline,
            )

    @router.message(Command("cancel"))
    async def cmd_cancel(message: Message, state: FSMContext) -> None:
        await state.clear()
        await message.answer(
            "Bekor qilindi. <b>📥 Kirim</b> yoki <b>📤 Chiqim</b> tugmasini bosing.",
            parse_mode="HTML",
            reply_markup=main_keyboard(),
        )

    @router.message(Command("myid"))
    async def cmd_myid(message: Message) -> None:
        _track_user(message)
        if not message.from_user:
            return
        await message.answer(
            f"Sizning Telegram ID raqamingiz: <code>{message.from_user.id}</code>",
            parse_mode="HTML",
        )

    @router.message(Command("admin", "stats"))
    async def cmd_admin(message: Message) -> None:
        _track_user(message)
        user = message.from_user
        if not user or user.id not in config.admin_ids:
            await message.answer("⛔ Bu buyruq faqat admin uchun.")
            return

        stats = get_admin_stats(
            config.db_path,
            tz=config.tz,
            database_url=config.database_url,
        )
        lines = [
            "👑 <b>Admin panel — Statistika</b>",
            "",
            f"👥 Jami foydalanuvchilar: <b>{stats['total_users']}</b>",
            f"🟢 Bugun faol: <b>{stats['active_today']}</b>",
            f"📅 Oxirgi 7 kun faol: <b>{stats['active_7d']}</b>",
            f"🧾 Jami yozuvlar: <b>{stats['total_transactions']}</b> "
            f"(📥 {stats['kirim_count']} / 📤 {stats['chiqim_count']})",
        ]
        if stats["recent_users"]:
            lines.append("")
            lines.append("<b>Oxirgi faol foydalanuvchilar:</b>")
            for idx, u in enumerate(stats["recent_users"], start=1):
                uname = f"@{html.escape(u['username'])}" if u["username"] else f"ID:{u['user_id']}"
                name = html.escape(u["full_name"] or "Nomsiz")
                lines.append(
                    f"{idx}. {name} ({uname}) — <b>{u['tx_count']}</b> ta yozuv · {u['last_seen'][:16]}"
                )
        await message.answer("\n".join(lines), parse_mode="HTML")

    @router.message(Command("excel"))
    async def cmd_excel(message: Message) -> None:
        _track_user(message)
        if not message.from_user:
            return
        rows = list_transactions(
            config.db_path,
            user_id=message.from_user.id,
            database_url=config.database_url,
        )
        if not rows:
            await message.answer(
                "Hali yozuv yo'q. Avval <b>📥 Kirim</b> yoki <b>📤 Chiqim</b> qo'shing.",
                parse_mode="HTML",
                reply_markup=main_keyboard(),
            )
            return
        xlsx_bytes = build_excel_bytes(rows, period_label="Barcha vaqt")
        filename = f"hisobot-{datetime.now(config.tz).strftime('%Y-%m-%d')}.xlsx"
        await message.answer_document(
            BufferedInputFile(xlsx_bytes, filename=filename),
            caption=f"📊 Jami {len(rows)} ta yozuv bo'yicha Excel hisobot.",
        )

    @router.message(StateFilter("*"), F.text.in_(KIRIM_TRIGGERS))
    async def on_kirim_button(message: Message, state: FSMContext) -> None:
        await _start_entry(message, state, "k")

    @router.message(StateFilter("*"), F.text.in_(CHIQIM_TRIGGERS))
    async def on_chiqim_button(message: Message, state: FSMContext) -> None:
        await _start_entry(message, state, "c")

    @router.message(EntryStates.waiting_reason)
    async def on_reason(message: Message, state: FSMContext) -> None:
        reason = " ".join((message.text or "").split()).strip()
        if not reason:
            await message.answer("Iltimos, nima uchun ekanini matn ko'rinishida yozib yuboring.")
            return
        await state.update_data(reason=reason)
        await state.set_state(EntryStates.waiting_amount)
        await message.answer(
            "💰 <b>Qancha summa?</b>\n<i>Faqat raqamda yozing, masalan: 25000</i>",
            parse_mode="HTML",
            reply_markup=main_keyboard(),
        )

    @router.message(EntryStates.waiting_amount)
    async def on_amount(message: Message, state: FSMContext) -> None:
        amount = parse_amount(message.text or "")
        if amount is None:
            await message.answer(
                "Summani to'g'ri raqamda kiriting (masalan: <code>25000</code>).",
                parse_mode="HTML",
            )
            return

        data: dict[str, Any] = await state.get_data()
        entry_type = data.get("entry_type", "c")
        reason = data.get("reason", "Boshqa")
        user_id = message.from_user.id if message.from_user else 0

        saved = add_transaction(
            config.db_path,
            user_id=user_id,
            user_name=_display_name(message),
            entry_type=entry_type,
            reason=reason,
            amount=amount,
            tz=config.tz,
            database_url=config.database_url,
        )
        await state.clear()

        label = "📥 Kirim" if saved["type"] == "k" else "📤 Chiqim"
        confirm_text = (
            "✅ <b>Saqlandi!</b>\n\n"
            f"{label}: <b>{html.escape(saved['reason'])}</b>\n"
            f"💰 Summa: <b>{format_sum(saved['amount'])}</b>\n"
            f"📅 Sana: {saved['created_at'][:16]}"
        )
        await message.answer(
            confirm_text,
            parse_mode="HTML",
            reply_markup=mini_app_inline_keyboard(config) or main_keyboard(),
        )

    @router.message()
    async def on_fallback(message: Message) -> None:
        _track_user(message)
        await message.answer(
            "Yozuv qo'shish uchun <b>📥 Kirim</b> yoki <b>📤 Chiqim</b> tugmasini bosing.",
            parse_mode="HTML",
            reply_markup=main_keyboard(),
        )

    return router


async def configure_bot_ui(bot: Bot, config: Config) -> None:
    """Configure Telegram chat menu button for the Mini App when HTTPS URL is set."""
    if config.has_https_mini_app:
        try:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="📊 Mini App",
                    web_app=WebAppInfo(url=config.mini_app_url),
                )
            )
        except Exception as exc:  # pragma: no cover - network call
            logger.warning("Could not set chat menu button: %s", exc)


def build_dispatcher(config: Config) -> Dispatcher:
    dp = Dispatcher()
    dp.include_router(create_router(config))
    return dp
