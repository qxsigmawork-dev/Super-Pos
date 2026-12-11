"""SQLite schema and formatting helpers for automated Khata reminders."""

import sqlite3
from datetime import datetime, timedelta
from typing import Any


DEFAULT_KHATA_REMINDER_TEMPLATE = (
    "Assalam-o-Alaikum {customer_name}, aap ka {balance} Rs khata balance "
    "baqi hai. Baraye meharbani jald adaigi kar dein. Shukriya - {shop_name}"
)

DEFAULT_KHATA_REMINDER_SETTINGS = {
    "auto_khata_reminder_enabled": "false",
    "default_khata_reminder_days": "7",
    "khata_reminder_template": DEFAULT_KHATA_REMINDER_TEMPLATE,
}


def ensure_khata_reminder_schema(connection: sqlite3.Connection) -> None:
    """Idempotently add reminder settings and customer preferences."""
    connection.execute(
        "CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT)"
    )

    customer_columns = {
        row[1] for row in connection.execute("PRAGMA table_info(customers)")
    }
    if customer_columns:
        reminder_columns = {
            "auto_reminder_enabled": "INTEGER NOT NULL DEFAULT 0",
            "reminder_interval_days": "INTEGER",
            "last_reminder_sent_at": "TEXT",
        }
        for column, definition in reminder_columns.items():
            if column not in customer_columns:
                connection.execute(
                    f"ALTER TABLE customers ADD COLUMN {column} {definition}"
                )

    connection.executemany(
        "INSERT OR IGNORE INTO app_settings(key, value) VALUES(?, ?)",
        DEFAULT_KHATA_REMINDER_SETTINGS.items(),
    )
    connection.commit()


def setting_is_enabled(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def reminder_is_due(
    last_reminder_sent_at: str | None,
    now: datetime,
    interval_days: int,
) -> bool:
    """Return whether a customer has never been reminded or is due again."""
    if not last_reminder_sent_at:
        return True

    try:
        last_sent = datetime.fromisoformat(str(last_reminder_sent_at))
    except ValueError:
        return True

    if last_sent.tzinfo is None:
        last_sent = last_sent.astimezone()
    if now.tzinfo is None:
        now = now.astimezone()

    return now - last_sent >= timedelta(days=interval_days)
