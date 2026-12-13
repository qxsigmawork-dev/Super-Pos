from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any


RETENTION_DAYS = 30


def ensure_recycle_bin_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS recycle_bin (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_type TEXT NOT NULL,
            summary TEXT NOT NULL,
            deleted_at TEXT NOT NULL,
            record_json TEXT NOT NULL
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_recycle_bin_deleted_at ON recycle_bin(deleted_at)"
    )
    purge_expired(connection)
    connection.commit()


def purge_expired(
    connection: sqlite3.Connection,
    *,
    now: datetime | None = None,
) -> int:
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=RETENTION_DAYS)
    cursor = connection.execute(
        "DELETE FROM recycle_bin WHERE deleted_at <= ?",
        (cutoff.isoformat(timespec="seconds"),),
    )
    return int(cursor.rowcount)


def soft_delete(
    connection: sqlite3.Connection,
    *,
    entity_type: str,
    table: str,
    record_id: int,
    summary: str,
    child_tables: tuple[tuple[str, str], ...] = (),
    deleted_at: datetime | None = None,
) -> int:
    """Snapshot a record and its direct child rows, then remove them atomically."""
    allowed_tables = {
        "products",
        "customers",
        "customer_ledger",
        "suppliers",
        "supplier_ledger",
        "expenses",
        "held_sales",
        "sales",
        "sale_items",
        "returns",
        "return_items",
        "internal_accounts",
        "internal_account_ledger",
        "users",
    }
    if table not in allowed_tables or any(child not in allowed_tables for child, _ in child_tables):
        raise ValueError("Unsupported recycle-bin table.")

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS recycle_bin (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_type TEXT NOT NULL,
            summary TEXT NOT NULL,
            deleted_at TEXT NOT NULL,
            record_json TEXT NOT NULL
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_recycle_bin_deleted_at ON recycle_bin(deleted_at)"
    )
    id_column = "user_id" if table == "users" else "id"
    parent = connection.execute(
        f"SELECT * FROM {table} WHERE {id_column} = ?", (record_id,)
    ).fetchone()
    if parent is None:
        raise LookupError(f"{entity_type} record {record_id} no longer exists.")
    records: list[dict[str, Any]] = [
        {"table": table, "rows": [dict(parent) if isinstance(parent, sqlite3.Row) else dict(zip(
            [column[1] for column in connection.execute(f"PRAGMA table_info({table})")],
            parent,
        ))]}
    ]
    for child_table, foreign_key in child_tables:
        rows = connection.execute(
            f"SELECT * FROM {child_table} WHERE {foreign_key} = ?", (record_id,)
        ).fetchall()
        child_columns = [
            column[1] for column in connection.execute(f"PRAGMA table_info({child_table})")
        ]
        records.append(
            {
                "table": child_table,
                "rows": [
                    dict(row) if isinstance(row, sqlite3.Row) else dict(zip(child_columns, row))
                    for row in rows
                ],
            }
        )

    timestamp = (deleted_at or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    with connection:
        cursor = connection.execute(
            "INSERT INTO recycle_bin(entity_type, summary, deleted_at, record_json) VALUES (?, ?, ?, ?)",
            (entity_type, summary, timestamp, json.dumps(records, ensure_ascii=False)),
        )
        for child_table, foreign_key in child_tables:
            connection.execute(
                f"DELETE FROM {child_table} WHERE {foreign_key} = ?", (record_id,)
            )
        connection.execute(f"DELETE FROM {table} WHERE {id_column} = ?", (record_id,))
    return int(cursor.lastrowid)


def restore(connection: sqlite3.Connection, recycle_id: int) -> None:
    if purge_expired(connection):
        connection.commit()
    bin_row = connection.execute(
        "SELECT record_json FROM recycle_bin WHERE id = ?", (recycle_id,)
    ).fetchone()
    if bin_row is None:
        raise LookupError("Recycle-bin item no longer exists.")
    records = json.loads(bin_row[0])
    allowed_tables = {
        "products",
        "customers",
        "customer_ledger",
        "suppliers",
        "supplier_ledger",
        "expenses",
        "held_sales",
        "sales",
        "sale_items",
        "returns",
        "return_items",
        "internal_accounts",
        "internal_account_ledger",
        "users",
    }
    with connection:
        for entry in records:
            table = entry.get("table")
            if table not in allowed_tables:
                raise ValueError("Recycle-bin record contains an unsupported table.")
            for row in entry.get("rows", []):
                if not isinstance(row, dict) or not row:
                    continue
                columns = list(row)
                placeholders = ", ".join("?" for _ in columns)
                connection.execute(
                    f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})",
                    tuple(row[column] for column in columns),
                )
                if table == "customer_ledger":
                    customer_columns = {
                        column[1]
                        for column in connection.execute("PRAGMA table_info(customers)")
                    }
                    if "current_balance" in customer_columns:
                        connection.execute(
                            """
                            UPDATE customers
                            SET current_balance = COALESCE(current_balance, 0) + ? - ?
                            WHERE id = ?
                            """,
                            (
                                float(row.get("debit") or 0),
                                float(row.get("credit") or 0),
                                row.get("customer_id"),
                            ),
                        )
        connection.execute("DELETE FROM recycle_bin WHERE id = ?", (recycle_id,))


def list_items(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    purge_expired(connection)
    now = datetime.now(timezone.utc)
    rows = connection.execute(
        "SELECT id, entity_type, summary, deleted_at FROM recycle_bin ORDER BY deleted_at DESC"
    ).fetchall()
    items = []
    for row in rows:
        deleted_at = datetime.fromisoformat(row[3])
        if deleted_at.tzinfo is None:
            deleted_at = deleted_at.replace(tzinfo=timezone.utc)
        elapsed = (now - deleted_at).total_seconds() / 86400
        items.append(
            {
                "id": row[0],
                "entity_type": row[1],
                "summary": row[2],
                "deleted_at": row[3],
                "days_remaining": min(RETENTION_DAYS, max(0, RETENTION_DAYS - int(elapsed))),
            }
        )
    connection.commit()
    return items
