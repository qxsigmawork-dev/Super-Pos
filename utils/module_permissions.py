"""Canonical dashboard permission keys and backward-compatible user migration."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any


DASHBOARD_MODULES = (
    ("sales_counter", "Sales Counter / POS"),
    ("stock_manager", "Stock / Inventory Manager"),
    ("returns_history", "Returns & History"),
    ("ledger", "Ledger"),
    ("customer_ledger", "Customer Ledger"),
    ("supplier_khata", "Supplier Khata"),
    ("product_master", "Product Master"),
    ("barcode_generator", "Printing / Barcode Generator"),
    ("expense_tracker", "Expense Tracker"),
    ("cash_flow", "Internal Accounts / Cash & Staff Ledger"),
    ("performance_reports", "Performance Reports"),
    ("messaging", "Messaging / WhatsApp"),
    ("ai_assistant", "AI Assistant"),
    ("cctv_cameras", "CCTV Cameras"),
    ("system_settings", "System Settings"),
    ("user_management", "User Management"),
    ("database", "Database Hub"),
    ("db_config", "Database Configuration"),
    ("backup", "Data Backup"),
    ("close_session", "Close Session"),
)

MODULE_PERMISSION_KEYS = tuple(key for key, _label in DASHBOARD_MODULES)
MODULE_PERMISSION_KEY_SET = frozenset(MODULE_PERMISSION_KEYS)

DASHBOARD_LABEL_PERMISSIONS = {
    "SALES COUNTER": "sales_counter",
    "STOCK MANAGER": "stock_manager",
    "RETURNS & HISTORY": "returns_history",
    "LEDGER": "ledger",
    "CUSTOMER LEDGER": "customer_ledger",
    "SUPPLIER KHATA": "supplier_khata",
    "PRODUCT MASTER": "product_master",
    "BARCODE GEN": "barcode_generator",
    "EXPENSE TRACKER": "expense_tracker",
    "INTERNAL ACCOUNTS": "cash_flow",
    "CASH FLOW": "cash_flow",
    "PERFORMANCE REPORTS": "performance_reports",
    "PERFORMANCE\nREPORTS": "performance_reports",
    "MESSAGING": "messaging",
    "AI ASSISTANT": "ai_assistant",
    "CCTV CAMERAS": "cctv_cameras",
    "SYSTEM SETTINGS": "system_settings",
    "USER MANAGEMENT": "user_management",
    "DATABASE": "database",
    "DB CONFIG": "db_config",
    "DATA BACKUP": "backup",
    "CLOSE SESSION": "close_session",
}

LAUNCH_KEY_PERMISSIONS = {
    "sales_counter": "sales_counter",
    "stock_manager": "stock_manager",
    "returns_history": "returns_history",
    "ledger": "ledger",
    "customer_ledger": "customer_ledger",
    "supplier": "supplier_khata",
    "product_master": "product_master",
    "barcode_generator": "barcode_generator",
    "expense_tracker": "expense_tracker",
    "cash_flow": "cash_flow",
    "internal_accounts": "cash_flow",
    "reports": "performance_reports",
    "messaging": "messaging",
    "ai_assistant": "ai_assistant",
    "dahua_camera": "cctv_cameras",
    "settings": "system_settings",
    "user_management": "user_management",
    "database_hub": "database",
    "db_config": "db_config",
    "backup": "backup",
}

_CASHIER_DEFAULTS = frozenset(
    {"sales_counter", "stock_manager", "ledger", "close_session"}
)
_SALESMAN_DEFAULTS = MODULE_PERMISSION_KEY_SET - frozenset(
    {"user_management", "system_settings", "database", "db_config", "backup"}
)


def default_permissions_for_role(role: str) -> frozenset[str]:
    if role == "Admin":
        return MODULE_PERMISSION_KEY_SET
    if role == "Cashier":
        return _CASHIER_DEFAULTS
    if role == "Salesman":
        return _SALESMAN_DEFAULTS
    return frozenset()


def normalize_permissions(values: Any, role: str) -> frozenset[str]:
    """Keep known keys and make User Management exclusive to Admin accounts."""
    if not isinstance(values, (list, tuple, set, frozenset)):
        return default_permissions_for_role(role)
    normalized = {str(value) for value in values}
    normalized.intersection_update(MODULE_PERMISSION_KEY_SET)
    if role == "Admin":
        normalized.add("user_management")
    else:
        normalized.discard("user_management")
    return frozenset(normalized)


def permissions_from_json(value: Any, role: str) -> frozenset[str]:
    if not value:
        return default_permissions_for_role(role)
    try:
        decoded = json.loads(str(value))
    except (TypeError, ValueError):
        return default_permissions_for_role(role)
    if not isinstance(decoded, list):
        return default_permissions_for_role(role)
    return normalize_permissions(decoded, role)


def serialize_permissions(values: Any, role: str) -> str:
    return json.dumps(sorted(normalize_permissions(values, role)))


def ensure_user_permissions_schema(connection: sqlite3.Connection) -> None:
    """Add and backfill the permissions JSON column without replacing user data."""
    columns = {
        row[1] for row in connection.execute("PRAGMA table_info(users)").fetchall()
    }
    if not columns:
        return
    if "permissions_json" not in columns:
        connection.execute("ALTER TABLE users ADD COLUMN permissions_json TEXT")

    users = connection.execute(
        "SELECT user_id, role, permissions_json FROM users"
    ).fetchall()
    for user_id, role, current_value in users:
        role = str(role or "")
        permissions = permissions_from_json(current_value, role)
        serialized = json.dumps(sorted(permissions))
        if current_value != serialized:
            connection.execute(
                "UPDATE users SET permissions_json = ? WHERE user_id = ?",
                (serialized, user_id),
            )
    connection.commit()


def get_user_permissions(
    connection: sqlite3.Connection,
    user_id: int | str | None,
) -> frozenset[str]:
    if user_id is None:
        return frozenset()
    try:
        normalized_id = int(user_id)
    except (TypeError, ValueError):
        return frozenset()

    row = connection.execute(
        """
        SELECT role, account_status, permissions_json
        FROM users WHERE user_id = ?
        """,
        (normalized_id,),
    ).fetchone()
    if row is None or str(row[1] or "") != "Active":
        return frozenset()
    return permissions_from_json(row[2], str(row[0] or ""))


def has_module_permission(
    connection: sqlite3.Connection,
    user_id: int | str | None,
    module_key: str,
) -> bool:
    return module_key in get_user_permissions(connection, user_id)


def has_module_permission_in_database(
    database_path: str | Path,
    user_id: int | str | None,
    module_key: str,
) -> bool:
    if user_id is None:
        return False
    with sqlite3.connect(str(database_path)) as connection:
        return has_module_permission(connection, user_id, module_key)
