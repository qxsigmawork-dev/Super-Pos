from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any


TRANSACTION_TYPES = (
    "Money given / advance",
    "Money received / handover",
    "Customer money received",
    "Expense / payment",
    "Salary earned",
    "Salary deduction / settlement",
    "Transfer",
    "Other",
)


def ensure_internal_accounts_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS internal_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            account_type TEXT NOT NULL DEFAULT 'Staff',
            opening_balance REAL NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS internal_account_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL,
            transaction_date TEXT NOT NULL,
            transaction_type TEXT NOT NULL,
            party TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            debit REAL NOT NULL DEFAULT 0,
            credit REAL NOT NULL DEFAULT 0,
            FOREIGN KEY (account_id) REFERENCES internal_accounts(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_internal_account_ledger_account_date
            ON internal_account_ledger(account_id, transaction_date, id);
        """
    )
    connection.commit()


def current_account_balance(
    connection: sqlite3.Connection,
    account_id: int,
) -> float:
    row = connection.execute(
        """
        SELECT COALESCE(a.opening_balance, 0) +
               COALESCE(SUM(l.credit - l.debit), 0)
        FROM internal_accounts a
        LEFT JOIN internal_account_ledger l ON l.account_id = a.id
        WHERE a.id = ?
        GROUP BY a.id
        """,
        (account_id,),
    ).fetchone()
    return float(row[0]) if row else 0.0


def add_account_transaction(
    connection: sqlite3.Connection,
    account_id: int,
    transaction_type: str,
    amount: float,
    *,
    party: str = "",
    notes: str = "",
    transaction_date: str | None = None,
) -> int:
    amount = float(amount)
    if amount <= 0:
        raise ValueError("Transaction amount must be greater than zero.")
    if transaction_type not in TRANSACTION_TYPES:
        raise ValueError("Select a valid account transaction type.")

    debit_types = {
        "Money given / advance",
        "Expense / payment",
        "Salary deduction / settlement",
        "Transfer",
    }
    debit = amount if transaction_type in debit_types else 0.0
    credit = 0.0 if debit else amount
    cursor = connection.execute(
        """
        INSERT INTO internal_account_ledger(
            account_id, transaction_date, transaction_type, party, notes, debit, credit
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            account_id,
            transaction_date or datetime.now().isoformat(timespec="seconds"),
            transaction_type,
            party.strip(),
            notes.strip(),
            debit,
            credit,
        ),
    )
    return int(cursor.lastrowid)


def account_rows(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT a.id, a.name, a.account_type, a.opening_balance,
               COALESCE(a.opening_balance, 0) + COALESCE(SUM(l.credit - l.debit), 0) AS balance
        FROM internal_accounts a
        LEFT JOIN internal_account_ledger l ON l.account_id = a.id
        GROUP BY a.id
        ORDER BY a.name COLLATE NOCASE
        """
    ).fetchall()
    return [dict(row) if isinstance(row, sqlite3.Row) else {
        "id": row[0],
        "name": row[1],
        "account_type": row[2],
        "opening_balance": row[3],
        "balance": row[4],
    } for row in rows]
