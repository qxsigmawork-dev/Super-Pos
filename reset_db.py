#!/usr/bin/env python3
"""Reset SuperPOS SQLite data for a production-release refresh.

This script deletes operational/test rows from the sales and invoice-related
history tables while preserving schemas, user accounts, admin logins,
shop settings, and product categories.
"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

from utils.db_path_resolver import get_db_path


ROOT_DIR = Path(__file__).resolve().parent
DB_PATH = get_db_path()

TABLES_TO_CLEAR = [
    "sales",
    "sale_items",
    "invoices",
    "order_items",
    "customer_logs",
    "transaction_history",
]

SEQUENCE_NAMES = ["sales", "invoices", "sale_items"]


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def cleanup_database(db_path: Path = DB_PATH) -> None:
    """Delete transactional/test data, reset counters, and vacuum the database."""
    if not db_path.exists():
        raise FileNotFoundError(f"Database file not found: {db_path}")

    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")

        try:
            for table_name in TABLES_TO_CLEAR:
                if _table_exists(conn, table_name):
                    conn.execute(f"DELETE FROM {table_name}")

            conn.execute(
                "DELETE FROM sqlite_sequence WHERE name IN ({})".format(
                    ", ".join("?" for _ in SEQUENCE_NAMES)
                ),
                SEQUENCE_NAMES,
            )
            conn.commit()
            conn.execute("VACUUM")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.execute("PRAGMA foreign_keys = ON")


def main() -> None:
    parser = argparse.ArgumentParser(description="Reset SuperPOS SQLite data for production release")
    parser.add_argument("--force", action="store_true", help="Skip the confirmation prompt")
    parser.add_argument("--db", type=Path, default=DB_PATH, help="Path to the SQLite database file")
    args = parser.parse_args()

    db_path = args.db.resolve() if args.db.is_absolute() else (ROOT_DIR / args.db).resolve()

    if not args.force:
        print(f"Target database: {db_path}")
        confirmation = input(
            "WARNING: This will delete sales/invoice/test data from the database. "
            "Type RESET to continue: "
        ).strip()

        if confirmation != "RESET":
            print("Reset cancelled.")
            return

    cleanup_database(db_path)
    print(
        f"Database cleaned successfully: {db_path.name} is ready for production release."
    )


if __name__ == "__main__":
    main()
