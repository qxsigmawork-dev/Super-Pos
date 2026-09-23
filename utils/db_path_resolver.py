
import os
import shutil
import sqlite3
import sys
from pathlib import Path

from db_helper import DB_PATH

PROGRAMDATA_DIR = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
SAFE_DB_DIR = Path(os.path.join(PROGRAMDATA_DIR, "SuperPOS Data"))
SAFE_DB_DIR.mkdir(parents=True, exist_ok=True)
SAFE_DB_PATH = Path(DB_PATH)
SAFE_DB_DIR = SAFE_DB_PATH.parent
SAFE_DB_DIR.mkdir(parents=True, exist_ok=True)


def _legacy_database_candidates() -> list[Path]:
    """Legacy project-root database locations are intentionally ignored."""
    project_root = Path(__file__).resolve().parent.parent
    return [
        project_root / "super_pos.db",
        Path.cwd() / "super_pos.db",
    ]


def migrate_legacy_database_if_needed() -> Path:
    """Ensure the canonical ProgramData database exists without copying stale local test data."""
    SAFE_DB_DIR.mkdir(parents=True, exist_ok=True)
    if not SAFE_DB_PATH.exists():
        SAFE_DB_PATH.touch()
    return SAFE_DB_PATH


def get_db_path() -> Path:
    """Always resolve the SQLite database to the safe ProgramData storage location."""
    SAFE_DB_DIR.mkdir(parents=True, exist_ok=True)
    return Path(DB_PATH)


def get_db_connection(timeout: int = 30) -> sqlite3.Connection:
    """Return a centralized SQLite connection against the C Drive database."""
    connection = sqlite3.connect(DB_PATH, timeout=timeout)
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
    C:\\ProgramData\\SuperPOS Data\\super_pos.db even when the executable starts elsewhere.
    """
    if resource_name == "super_pos.db" or Path(resource_name).name == "super_pos.db":
        return get_db_path()

    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        base_path = Path(sys._MEIPASS)
    else:
        base_path = Path(__file__).resolve().parent.parent

    return base_path / resource_name
