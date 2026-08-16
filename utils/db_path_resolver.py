
import os
import shutil
import sqlite3
import sys
from pathlib import Path

SAFE_DB_DIR = Path(r"C:\SuperPOS_Data")
SAFE_DB_PATH = SAFE_DB_DIR / "super_pos.db"
DB_PATH = str(SAFE_DB_PATH)


def _legacy_database_candidates() -> list[Path]:
    """Return likely legacy database locations that may contain app data."""
    candidates = []
    project_root = Path(__file__).resolve().parent.parent
    for candidate in [
        project_root / "super_pos.db",
        Path.cwd() / "super_pos.db",
    ]:
        if candidate not in candidates:
            candidates.append(candidate)
    return candidates


def migrate_legacy_database_if_needed() -> Path:
    """Copy a legacy app-root database into the safe C Drive location if needed."""
    SAFE_DB_DIR.mkdir(parents=True, exist_ok=True)
    if SAFE_DB_PATH.exists():
        return SAFE_DB_PATH

    for legacy_db in _legacy_database_candidates():
        if legacy_db.exists():
            shutil.copy2(legacy_db, SAFE_DB_PATH)
            print(f"[DB MIGRATION] Migrated database from {legacy_db} to {SAFE_DB_PATH}")
            return SAFE_DB_PATH

    return SAFE_DB_PATH


def get_db_path() -> Path:
    """Always resolve the SQLite database to the safe C Drive storage location."""
    os.makedirs(r"C:\SuperPOS_Data", exist_ok=True)
    return migrate_legacy_database_if_needed()


def get_db_connection(timeout: int = 30) -> sqlite3.Connection:
    """Return a centralized SQLite connection against the C Drive database."""
    db_path = get_db_path()
    connection = sqlite3.connect(str(db_path), timeout=timeout)
    connection.execute("PRAGMA busy_timeout = 3000")
    return connection


def get_connection(timeout: int = 30) -> sqlite3.Connection:
    """Backward-compatible alias for the app-wide database connection helper."""
    return get_db_connection(timeout=timeout)


def get_resource_path(resource_name: str) -> Path:
    """
    Resolve the absolute path for a resource file (like a database or config file)
    to ensure compatibility with both development and PyInstaller-bundled executables.

    Special-case the main SQLite database so all app reads/writes go to
    C:\SuperPOS_Data\super_pos.db even when the executable starts elsewhere.
    """
    if resource_name == "super_pos.db" or Path(resource_name).name == "super_pos.db":
        return get_db_path()

    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        base_path = Path(sys._MEIPASS)
    else:
        base_path = Path(__file__).resolve().parent.parent

    return base_path / resource_name
