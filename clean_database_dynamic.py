#!/usr/bin/env python3
"""
Aggressive dynamic database reset utility for SuperPOS.

This script automatically locates the application database file, discovers all
SQLite tables dynamically, wipes operational data, preserves core user and
settings tables, resets autoincrement sequences, and compacts the database.
"""

import sqlite3
from pathlib import Path
from typing import Iterable

from utils.db_path_resolver import get_resource_path

PRESERVE_TABLES = {
    "users",
    "user",
    "user_credentials",
    "roles",
    "settings",
    "app_config",
    "sqlite_sequence",
}

SEQUENCE_PRESERVE_NAMES = {
    "users",
    "user",
    "settings",
}

DB_SEARCH_EXTENSIONS = {".db", ".sqlite"}


def find_database_file() -> Path:
    project_root = Path(__file__).resolve().parent
    candidate = get_resource_path("super_pos.db")
    if candidate.exists():
        return candidate

    matches = []
    for path in project_root.rglob("*"):
        if path.is_file() and path.suffix.lower() in DB_SEARCH_EXTENSIONS:
            if path.name.startswith("sqlite_sequence"):
                continue
            matches.append(path)

    if not matches:
        raise FileNotFoundError(
            "No .db or .sqlite database file found in the project root."
        )

    if len(matches) == 1:
        return matches[0]

    for match in matches:
        if match.name == "super_pos.db":
            return match

    print("Multiple database files found. Using the first discovered file:")
    for match in matches:
        print(f"  - {match}")
    return matches[0]


def get_table_names(conn: sqlite3.Connection) -> list[str]:
    cursor = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name;"
    )
    return [row[0] for row in cursor.fetchall()]


def wipe_database(conn: sqlite3.Connection, tables: Iterable[str]) -> None:
    cursor = conn.cursor()
    cursor.execute("PRAGMA foreign_keys = OFF;")
    for table_name in tables:
        if table_name in PRESERVE_TABLES:
            print(f"Skipping preserved table: {table_name}")
            continue
        print(f"Wiping table: {table_name}")
        cursor.execute(f"DELETE FROM \"{table_name}\";")
    preserved_list = ", ".join(f"'{name}'" for name in sorted(SEQUENCE_PRESERVE_NAMES))
    cursor.execute(
        f"DELETE FROM sqlite_sequence WHERE name NOT IN ({preserved_list});"
    )
    cursor.execute("PRAGMA foreign_keys = ON;")
    conn.commit()
    cursor.execute("VACUUM;")
    conn.commit()


def main() -> None:
    db_file = find_database_file()
    print(f"Using database file: {db_file}")

    try:
        with sqlite3.connect(str(db_file), timeout=30) as conn:
            conn.row_factory = sqlite3.Row
            tables = get_table_names(conn)
            if not tables:
                raise RuntimeError("No tables found in the selected database.")
            wipe_database(conn, tables)
    except sqlite3.OperationalError as exc:
        raise RuntimeError(
            f"Failed to open or modify the database. Is the app running? {exc}"
        )

    print(
        "Database successfully cleaned! Admin login preserved and ID sequences reset to 1."
    )


if __name__ == "__main__":
    main()
