"""Automated tests for database, Excel export, Telegram initData auth, bot flow, and web API."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import json
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock
from urllib.parse import urlencode
from xml.etree import ElementTree as ET

import pytest
from aiogram import Bot
from aiogram.types import Chat, Message, Update, User
from aiohttp.test_utils import TestClient, TestServer

from bot import BTN_CHIQIM, BTN_KIRIM, build_dispatcher, parse_amount
from config import Config, load_config
from db import (
    add_transaction,
    compute_summary,
    delete_transaction,
    get_admin_stats,
    init_db,
    list_transactions,
    upsert_user,
)
from excel_export import build_excel_bytes
from server import create_web_app
from telegram_auth import InitDataError, verify_init_data


TEST_TOKEN = "123456789:TEST_BOT_TOKEN_SECRET"
UZ_TZ = timezone(timedelta(hours=5))


def make_config(tmp_path: Path, *, dev_mode: bool = False, admin_ids: tuple[int, ...] = ()) -> Config:
    return Config(
        bot_token=TEST_TOKEN,
        mini_app_url="https://example.com/app",
        host="127.0.0.1",
        port=0,
        db_path=tmp_path / "test.db",
        tz=UZ_TZ,
        dev_mode=dev_mode,
        dev_user_id=999,
        admin_ids=admin_ids,
    )


def sign_init_data(user_id: int, first_name: str, *, bot_token: str = TEST_TOKEN, auth_date: int | None = None) -> str:
    payload = {
        "auth_date": str(auth_date if auth_date is not None else int(time.time())),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps({"id": user_id, "first_name": first_name}, separators=(",", ":")),
    }
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(payload.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    payload["hash"] = hmac.new(secret_key, check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    return urlencode(payload)


def test_db_crud_and_summary(tmp_path: Path) -> None:
    db_path = tmp_path / "hisob.db"
    init_db(db_path)

    tx1 = add_transaction(
        db_path,
        user_id=10,
        user_name="Ali",
        entry_type="k",
        reason="Maosh",
        amount=5_000_000,
        tz=UZ_TZ,
        date_str="2026-12-01",
    )
    tx2 = add_transaction(
        db_path,
        user_id=10,
        user_name="Ali",
        entry_type="c",
        reason="Non",
        amount=12_000,
        tz=UZ_TZ,
        date_str="2026-12-02",
    )
    add_transaction(
        db_path,
        user_id=20,
        user_name="Vali",
        entry_type="c",
        reason="Taksi",
        amount=30_000,
        tz=UZ_TZ,
        date_str="2026-12-02",
    )

    ali_rows = list_transactions(db_path, user_id=10)
    assert [r["id"] for r in ali_rows] == [tx2["id"], tx1["id"]]

    summary = compute_summary(ali_rows)
    assert summary["kirim"] == 5_000_000
    assert summary["chiqim"] == 12_000
    assert summary["qoldiq"] == 4_988_000

    assert delete_transaction(db_path, user_id=20, tx_id=tx2["id"]) is False
    assert delete_transaction(db_path, user_id=10, tx_id=tx2["id"]) is True
    assert len(list_transactions(db_path, user_id=10)) == 1


def test_excel_export_valid_xlsx(tmp_path: Path) -> None:
    db_path = tmp_path / "excel.db"
    init_db(db_path)
    add_transaction(
        db_path,
        user_id=1,
        user_name="Ali",
        entry_type="c",
        reason="Non & choy <test>",
        amount=15000,
        tz=UZ_TZ,
        date_str="2026-12-09",
    )
    add_transaction(
        db_path,
        user_id=1,
        user_name="Ali",
        entry_type="k",
        reason="Avans",
        amount=250000,
        tz=UZ_TZ,
        date_str="2026-12-09",
    )
    rows = list_transactions(db_path, user_id=1)
    xlsx_bytes = build_excel_bytes(rows, period_label="2026-12")

    with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as zf:
        names = set(zf.namelist())
        assert {
            "[Content_Types].xml",
            "_rels/.rels",
            "xl/workbook.xml",
            "xl/_rels/workbook.xml.rels",
            "xl/styles.xml",
            "xl/worksheets/sheet1.xml",
        }.issubset(names)

        for name in names:
            if name.endswith(".xml") or name.endswith(".rels"):
                ET.fromstring(zf.read(name))

        sheet_text = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        assert "Non &amp; choy &lt;test&gt;" in sheet_text
        assert "Jami kirim" in sheet_text
        assert "250000" in sheet_text


def test_telegram_init_data_verification() -> None:
    signed = sign_init_data(777, "Sardor")
    user = verify_init_data(signed, TEST_TOKEN)
    assert user.id == 777
    assert user.name == "Sardor"

    with pytest.raises(InitDataError):
        verify_init_data(signed + "tamper", TEST_TOKEN)

    expired = sign_init_data(777, "Sardor", auth_date=int(time.time()) - 100_000)
    with pytest.raises(InitDataError):
        verify_init_data(expired, TEST_TOKEN, max_age_seconds=3600)


def test_parse_amount() -> None:
    assert parse_amount("25000") == 25000.0
    assert parse_amount("25 000 so'm") == 25000.0
    assert parse_amount("1,250,000") == 1250000.0
    assert parse_amount("12,5") == 12.5
    assert parse_amount("0") is None
    assert parse_amount("-500") is None
    assert parse_amount("salom") is None


def test_bot_kirim_chiqim_flow(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = make_config(tmp_path)
        init_db(cfg.db_path)
        dp = build_dispatcher(cfg)

        sent_messages: list[dict] = []
        bot = MagicMock(spec=Bot)
        bot.id = 123456789

        async def fake_call(method, request_timeout=None):
            sent_messages.append({"text": getattr(method, "text", ""), "reply_markup": getattr(method, "reply_markup", None)})
            return MagicMock(spec=Message)

        bot.side_effect = fake_call

        async def send_text(msg_id: int, text: str) -> None:
            update = Update(
                update_id=msg_id,
                message=Message(
                    message_id=msg_id,
                    date=datetime.now(timezone.utc),
                    chat=Chat(id=555, type="private"),
                    from_user=User(id=555, is_bot=False, first_name="Dilshod"),
                    text=text,
                ),
            )
            await dp.feed_update(bot, update)

        await send_text(1, "/start")
        assert "xush kelibsiz" in sent_messages[-1]["text"].lower() or "mini app" in sent_messages[-1]["text"].lower()

        await send_text(2, BTN_CHIQIM)
        assert "nima uchun" in sent_messages[-1]["text"].lower()

        await send_text(3, "Non & choy")
        assert "qancha summa" in sent_messages[-1]["text"].lower()

        await send_text(4, "15 000")
        assert "saqlandi" in sent_messages[-1]["text"].lower()

        await send_text(5, BTN_KIRIM)
        await send_text(6, "Maosh")
        await send_text(7, "4500000")
        assert "saqlandi" in sent_messages[-1]["text"].lower()

        rows = list_transactions(cfg.db_path, user_id=555)
        assert len(rows) == 2
        summary = compute_summary(rows)
        assert summary["kirim"] == 4500000
        assert summary["chiqim"] == 15000
        assert summary["qoldiq"] == 4485000

    asyncio.run(_run())


def test_web_api_endpoints(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = make_config(tmp_path)
        init_db(cfg.db_path)
        app = create_web_app(cfg)

        async with TestClient(TestServer(app)) as client:
            # Unauthenticated API call is rejected
            unauth = await client.get("/api/transactions")
            assert unauth.status == 401

            headers = {"X-Telegram-Init-Data": sign_init_data(888, "Madina")}
            created = await client.post(
                "/api/transactions",
                headers=headers,
                json={"type": "k", "reason": "Savdo", "amount": 320000, "date": "2026-12-09"},
            )
            assert created.status == 201
            tx_id = (await created.json())["item"]["id"]

            listed = await client.get("/api/transactions", headers=headers)
            assert listed.status == 200
            body = await listed.json()
            assert body["user"]["name"] == "Madina"
            assert body["summary"]["kirim"] == 320000
            assert len(body["items"]) == 1

            xl = await client.get("/api/export.xlsx", headers=headers)
            assert xl.status == 200
            assert "spreadsheetml" in xl.headers["Content-Type"]
            xl_bytes = await xl.read()
            assert xl_bytes[:2] == b"PK"

            deleted = await client.delete(f"/api/transactions/{tx_id}", headers=headers)
            assert deleted.status == 200
            listed_after = await (await client.get("/api/transactions", headers=headers)).json()
            assert len(listed_after["items"]) == 0

    asyncio.run(_run())


def test_config_cloud_url_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty_env = tmp_path / ".env"
    empty_env.write_text("BOT_TOKEN=abc\n", encoding="utf-8")
    monkeypatch.delenv("MINI_APP_URL", raising=False)
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    monkeypatch.setenv("RAILWAY_PUBLIC_DOMAIN", "hisobchi-prod.up.railway.app")

    cfg = load_config(env_file=empty_env)
    assert cfg.mini_app_url == "https://hisobchi-prod.up.railway.app"
    assert cfg.has_https_mini_app is True

    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://hisobchi.onrender.com/")
    monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@db.neon.tech/neondb?sslmode=require")
    cfg_render = load_config(env_file=empty_env)
    assert cfg_render.mini_app_url == "https://hisobchi.onrender.com"
    assert cfg_render.database_url == "postgresql://user:pass@db.neon.tech/neondb?sslmode=require"

    monkeypatch.setenv("DATABASE_URL", "psql 'postgresql://user:pass@db.neon.tech/neondb?sslmode=require'")
    cfg_psql = load_config(env_file=empty_env)
    assert cfg_psql.database_url == "postgresql://user:pass@db.neon.tech/neondb?sslmode=require"


def test_admin_stats_and_commands(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = make_config(tmp_path, admin_ids=(111,))
        init_db(cfg.db_path)
        upsert_user(cfg.db_path, user_id=222, username="ali_uz", full_name="Ali", tz=UZ_TZ)
        add_transaction(
            cfg.db_path,
            user_id=222,
            user_name="Ali",
            entry_type="c",
            reason="Non",
            amount=5000,
            tz=UZ_TZ,
        )

        dp = build_dispatcher(cfg)
        sent_messages: list[str] = []
        bot = MagicMock(spec=Bot)
        bot.id = 123456789

        async def fake_call(method, request_timeout=None):
            sent_messages.append(getattr(method, "text", ""))
            return MagicMock(spec=Message)

        bot.side_effect = fake_call

        async def send_as(msg_id: int, uid: int, first_name: str, text: str) -> None:
            update = Update(
                update_id=msg_id,
                message=Message(
                    message_id=msg_id,
                    date=datetime.now(timezone.utc),
                    chat=Chat(id=uid, type="private"),
                    from_user=User(id=uid, is_bot=False, first_name=first_name),
                    text=text,
                ),
            )
            await dp.feed_update(bot, update)

        await send_as(1, 222, "Ali", "/myid")
        assert "222" in sent_messages[-1]

        await send_as(2, 222, "Ali", "/admin")
        assert "faqat admin" in sent_messages[-1].lower()

        await send_as(3, 111, "Admin", "/admin")
        admin_reply = sent_messages[-1]
        assert "Jami foydalanuvchilar: <b>2</b>" in admin_reply
        assert "Jami yozuvlar: <b>1</b>" in admin_reply
        assert "@ali_uz" in admin_reply

        stats = get_admin_stats(cfg.db_path, tz=UZ_TZ)
        assert stats["total_users"] == 2
        assert stats["active_today"] == 2
        assert stats["total_transactions"] == 1

    asyncio.run(_run())
