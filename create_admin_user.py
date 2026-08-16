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
import hashlib
import sqlite3
from pathlib import Path
import sys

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

    # 1) App runtime DB
    try:
        candidate = get_resource_path("super_pos.db")
    except Exception:
        candidate = Path("super_pos.db")

    if Path(candidate).exists():
        return Path(candidate)

    # 2) Fallback: pos_database.db in project root
    pos_db = Path("pos_database.db")
    if pos_db.exists():
        return pos_db.resolve()

    # 3) Last resort: return the first candidate (may be created)
    return Path(candidate).resolve()


def hash_password_sha256(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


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

        cur = conn.cursor()
        cur.execute("SELECT user_id FROM users WHERE LOWER(username)=LOWER(?)", ("admin",))
        if cur.fetchone():
            print("Admin user already exists. No action taken.")
            return 0

        # Hash password according to app's login check (sha256 hex digest)
        password_plain = args.password
        password_hash = hash_password_sha256(password_plain)

        cur.execute(
            "INSERT INTO users (full_name, username, password_hash, role, account_status, allow_discount_override, allow_inventory_deletion, view_profit_reports)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("Administrator", "admin", password_hash, "Admin", "Active", 1, 1, 1),
        )
        conn.commit()

        print("Default Admin user created successfully! Username: admin, Password: {}".format(password_plain))
        return 0
    except sqlite3.Error as e:
        print(f"Database error: {e}")
        return 2
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
