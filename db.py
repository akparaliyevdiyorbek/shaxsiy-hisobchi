"""SQLite storage layer for personal income/expense transactions."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


VALID_TYPES = ("k", "c")


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path) -> None:
    """Create database directory, tables, and indexes if missing."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                user_name TEXT NOT NULL DEFAULT '',
                type TEXT NOT NULL CHECK(type IN ('k', 'c')),
                reason TEXT NOT NULL,
                amount REAL NOT NULL CHECK(amount > 0),
                date TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tx_user_date ON transactions (user_id, date DESC, id DESC)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT NOT NULL DEFAULT '',
                full_name TEXT NOT NULL DEFAULT '',
                first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL
            )
            """
        )
        conn.commit()


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "user_id": int(row["user_id"]),
        "user_name": row["user_name"],
        "type": row["type"],
        "reason": row["reason"],
        "amount": float(row["amount"]),
        "date": row["date"],
        "created_at": row["created_at"],
    }


def add_transaction(
    db_path: Path,
    *,
    user_id: int,
    user_name: str,
    entry_type: str,
    reason: str,
    amount: float,
    tz: timezone,
    date_str: str | None = None,
) -> dict[str, Any]:
    """Insert a new income ('k') or expense ('c') record and return it."""
    if entry_type not in VALID_TYPES:
        raise ValueError(f"Invalid entry_type: {entry_type!r}")
    clean_reason = " ".join(reason.split()).strip()
    if not clean_reason:
        raise ValueError("Reason cannot be empty")
    if amount <= 0:
        raise ValueError("Amount must be positive")

    now = datetime.now(tz)
    tx_date = (date_str or "").strip() or now.strftime("%Y-%m-%d")
    created_at = now.strftime("%Y-%m-%d %H:%M:%S")

    with _connect(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO transactions (user_id, user_name, type, reason, amount, date, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (user_id, user_name, entry_type, clean_reason, float(amount), tx_date, created_at),
        )
        conn.commit()
        tx_id = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
    assert row is not None
    return _row_to_dict(row)


def list_transactions(
    db_path: Path,
    *,
    user_id: int,
    month: str | None = None,
    entry_type: str | None = None,
) -> list[dict[str, Any]]:
    """Return transactions for a user, optionally filtered by YYYY-MM month and type."""
    clauses = ["user_id = ?"]
    params: list[Any] = [user_id]

    if month:
        clauses.append("date LIKE ?")
        params.append(f"{month}%")
    if entry_type in VALID_TYPES:
        clauses.append("type = ?")
        params.append(entry_type)

    sql = f"SELECT * FROM transactions WHERE {' AND '.join(clauses)} ORDER BY date DESC, id DESC"
    with _connect(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_dict(r) for r in rows]


def delete_transaction(db_path: Path, *, user_id: int, tx_id: int) -> bool:
    """Delete a user's transaction by id. Returns True if a row was removed."""
    with _connect(db_path) as conn:
        cur = conn.execute(
            "DELETE FROM transactions WHERE id = ? AND user_id = ?",
            (tx_id, user_id),
        )
        conn.commit()
        return cur.rowcount > 0


def compute_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute totals and grouped breakdown by reason from transaction dicts."""
    kirim = 0.0
    chiqim = 0.0
    kirim_count = 0
    chiqim_count = 0
    kirim_groups: dict[str, float] = defaultdict(float)
    chiqim_groups: dict[str, float] = defaultdict(float)

    for item in rows:
        amt = float(item["amount"])
        reason = str(item["reason"])
        if item["type"] == "k":
            kirim += amt
            kirim_count += 1
            kirim_groups[reason] += amt
        else:
            chiqim += amt
            chiqim_count += 1
            chiqim_groups[reason] += amt

    def _top_list(groups: dict[str, float], total: float) -> list[dict[str, Any]]:
        sorted_items = sorted(groups.items(), key=lambda kv: (-kv[1], kv[0].lower()))
        return [
            {
                "reason": name,
                "amount": val,
                "percent": round((val / total) * 100) if total > 0 else 0,
            }
            for name, val in sorted_items
        ]

    return {
        "kirim": kirim,
        "chiqim": chiqim,
        "qoldiq": kirim - chiqim,
        "count": len(rows),
        "kirim_count": kirim_count,
        "chiqim_count": chiqim_count,
        "chiqim_by_reason": _top_list(chiqim_groups, chiqim),
        "kirim_by_reason": _top_list(kirim_groups, kirim),
    }


def upsert_user(
    db_path: Path,
    *,
    user_id: int,
    username: str = "",
    full_name: str = "",
    tz: timezone,
) -> None:
    """Record or update a Telegram user's activity timestamp."""
    now_str = datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S")
    clean_username = username.strip().lstrip("@")
    clean_name = " ".join(full_name.split()).strip()
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO users (user_id, username, full_name, first_seen, last_seen)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = CASE WHEN excluded.username != '' THEN excluded.username ELSE users.username END,
                full_name = CASE WHEN excluded.full_name != '' THEN excluded.full_name ELSE users.full_name END,
                last_seen = excluded.last_seen
            """,
            (user_id, clean_username, clean_name, now_str, now_str),
        )
        conn.commit()


def get_admin_stats(
    db_path: Path,
    *,
    tz: timezone,
    limit: int = 15,
) -> dict[str, Any]:
    """Return global usage statistics for administrators."""
    now = datetime.now(tz)
    today_prefix = now.strftime("%Y-%m-%d") + " %"
    week_cutoff = (now - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")

    with _connect(db_path) as conn:
        total_users = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
        active_today = int(
            conn.execute("SELECT COUNT(*) FROM users WHERE last_seen LIKE ?", (today_prefix,)).fetchone()[0]
        )
        active_7d = int(
            conn.execute("SELECT COUNT(*) FROM users WHERE last_seen >= ?", (week_cutoff,)).fetchone()[0]
        )
        tx_row = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                COALESCE(SUM(CASE WHEN type = 'k' THEN 1 ELSE 0 END), 0) AS k_cnt,
                COALESCE(SUM(CASE WHEN type = 'c' THEN 1 ELSE 0 END), 0) AS c_cnt
            FROM transactions
            """
        ).fetchone()
        recent_rows = conn.execute(
            """
            SELECT
                u.user_id,
                u.username,
                u.full_name,
                u.first_seen,
                u.last_seen,
                COUNT(t.id) AS tx_count
            FROM users u
            LEFT JOIN transactions t ON t.user_id = u.user_id
            GROUP BY u.user_id
            ORDER BY u.last_seen DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return {
        "total_users": total_users,
        "active_today": active_today,
        "active_7d": active_7d,
        "total_transactions": int(tx_row["total"]),
        "kirim_count": int(tx_row["k_cnt"]),
        "chiqim_count": int(tx_row["c_cnt"]),
        "recent_users": [
            {
                "user_id": int(r["user_id"]),
                "username": r["username"],
                "full_name": r["full_name"],
                "first_seen": r["first_seen"],
                "last_seen": r["last_seen"],
                "tx_count": int(r["tx_count"]),
            }
            for r in recent_rows
        ],
    }
