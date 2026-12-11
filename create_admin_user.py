#!/usr/bin/env python3
"""
Seed script: create a default Admin user in the SuperPOS SQLite database.

Usage:
  python create_admin_user.py [--db PATH] [--password PASSWORD]

By default the script will try to use the application's runtime database:
1) `get_resource_path('super_pos.db')` (recommended)
2) fallback to `pos_database.db` in the project root if present

The script hashes the password using SHA-256 to match the application's
login verification logic (which accepts a SHA-256 hex digest or plain text
for legacy records). It will not overwrite an existing `admin` user.
"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path
import sys

from services.user_service import UserService
from utils.module_permissions import ensure_user_permissions_schema

try:
    from utils.db_path_resolver import get_resource_path
except Exception:
    # Fallback if executed outside the project layout
    def get_resource_path(name: str) -> Path:
        return Path(name).resolve()


def resolve_db_path(preferred: str | None = None) -> Path:
    # If caller provided a path, prefer that
    if preferred:
        return Path(preferred).resolve()

    # Always resolve to the centralized ProgramData database location.
    candidate = get_resource_path("super_pos.db")
    return Path(candidate).resolve()


def ensure_users_table(conn: sqlite3.Connection) -> None:
    """Create a basic `users` table if it does not exist.
    This matches the schema used in the app's `UserManagementWindow`.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL,
            phone_number TEXT,
            account_status TEXT NOT NULL DEFAULT 'Active',
            allow_discount_override INTEGER DEFAULT 0,
            allow_inventory_deletion INTEGER DEFAULT 0,
            view_profit_reports INTEGER DEFAULT 0
        );
        """
    )
    ensure_user_permissions_schema(conn)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create default admin user in SuperPOS DB")
    parser.add_argument("--db", help="Path to SQLite database (overrides auto-detection)")
    parser.add_argument("--password", default="admin", help="Admin password (default: 'admin')")
    args = parser.parse_args(argv)

    db_path = resolve_db_path(args.db)
    print(f"Using database: {db_path}")

    # Connect and ensure users table exists
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ensure_users_table(conn)

        conn.commit()
        user_id = UserService(db_path).create_initial_admin(
            full_name="Administrator",
            username="admin",
            password=args.password,
        )
        print(f"Initial Admin user created successfully. User ID: {user_id}")
        return 0
    except PermissionError as error:
        print(f"Admin user was not created: {error}")
        return 1
    except sqlite3.Error as e:
        print(f"Database error: {e}")
        return 2
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
