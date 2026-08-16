from __future__ import annotations

import sqlite3

try:
    from google import genai
except Exception:  # pragma: no cover - dependency may be absent
    genai = None


def get_gemini_model_candidates() -> list[str]:
    """Return stable Gemini models ordered by current compatibility preference."""
    return [
        "gemini-1.5-flash",
        "gemini-1.5-flash-latest",
        "gemini-1.5-pro",
        "gemini-1.5-flash-8b",
    ]


def get_active_gemini_model(db_manager=None) -> str:
    """Get the configured Gemini model or the first stable fallback candidate."""
    candidates = get_gemini_model_candidates()
    if db_manager is not None:
        getter = getattr(db_manager, "get_setting", None)
        if callable(getter):
            model_name = str(getter("gemini_active_model", "")).strip()
            if model_name:
                return model_name
    try:
        from utils.db_path_resolver import get_db_connection
        conn = get_db_connection()
        conn = attach_db_settings(conn)
        model_name = str(conn.get_setting("gemini_active_model", "")).strip()
        conn.close()
        if model_name:
            return model_name
    except Exception:
        pass
    return candidates[0]


def ensure_settings_table(connection: sqlite3.Connection) -> sqlite3.Connection:
    """Ensure the app_settings table exists and return the same connection."""
    if connection is None or not hasattr(connection, "execute"):
        raise TypeError("A valid SQLite connection is required for AI settings persistence.")
    connection.execute(
        "CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT)"
    )
    connection.commit()
    return connection


def attach_db_settings(connection: sqlite3.Connection) -> sqlite3.Connection:
    """Attach get_setting/set_setting behavior to the SQLite connection instance."""
    if connection is None:
        return connection
    ensure_settings_table(connection)

    def get_setting(key: str, default: str = "") -> str:
        row = connection.execute(
            "SELECT value FROM app_settings WHERE key = ?",
            (str(key),),
        ).fetchone()
        if row is None or row[0] is None:
            return default
        return str(row[0])

    def set_setting(key: str, value: str) -> str:
        if value is None:
            value = ""
        connection.execute(
            "INSERT INTO app_settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(key), str(value)),
        )
        connection.commit()
        return str(value)

    connection.get_setting = get_setting
    connection.set_setting = set_setting
    return connection


def configure_gemini(db_manager):
    """Centralized Gemini initialization logic used across AI features."""
    if genai is None:
        raise RuntimeError("google-genai is not installed in this environment.")

    api_key = ""
    if db_manager is not None:
        key_getter = getattr(db_manager, "get_setting", None)
        if callable(key_getter):
            api_key = str(key_getter("gemini_api_key", "")).strip()

    if not api_key:
        try:
            from utils.db_path_resolver import get_db_connection
            from services.ai_base_service import attach_db_settings
            conn = get_db_connection()
            conn = attach_db_settings(conn)
            api_key = str(conn.get_setting("gemini_api_key", "")).strip()
            conn.close()
        except Exception:
            pass

    if not api_key:
        raise ValueError(
            "Gemini API Key set nahi hai. Pehle Settings mein ja kar Key add karein."
        )
    return genai.Client(api_key=api_key)
