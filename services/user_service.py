"""Admin-authorized user management operations backed by SQLite."""

from __future__ import annotations

import hashlib
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from utils.module_permissions import (
    default_permissions_for_role,
    ensure_user_permissions_schema,
    permissions_from_json,
    serialize_permissions,
)
from services.recycle_bin import ensure_recycle_bin_schema, soft_delete
from utils.delete_protection import PIN_ENABLED_SETTING, PIN_HASH_SETTING, verify_pin_hash


VALID_ROLES = frozenset({"Admin", "Cashier", "Salesman"})


class UserService:
    """Centralize user writes and verify the requesting Admin against SQLite."""

    def __init__(self, database_path: str | Path):
        self.database_path = str(database_path)

    @staticmethod
    def _create_users_table(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('Admin', 'Cashier', 'Salesman')),
                phone_number TEXT,
                account_status TEXT NOT NULL DEFAULT 'Active'
                    CHECK(account_status IN ('Active', 'Disabled')),
                allow_discount_override INTEGER DEFAULT 0,
                allow_inventory_deletion INTEGER DEFAULT 0,
                view_profit_reports INTEGER DEFAULT 0
            )
            """
        )

    @staticmethod
    def _configure_connection(connection: sqlite3.Connection) -> None:
        connection.row_factory = sqlite3.Row

    def ensure_schema(self) -> None:
        with sqlite3.connect(self.database_path, timeout=15) as connection:
            self._create_users_table(connection)
            ensure_user_permissions_schema(connection)

    @contextmanager
    def _admin_connection(self, actor_user_id: int | str | None) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.database_path, timeout=15)
        self._configure_connection(connection)
        try:
            self._create_users_table(connection)
            ensure_user_permissions_schema(connection)
            connection.execute("BEGIN IMMEDIATE")
            actor = self._find_admin(connection, actor_user_id)
            if actor is None:
                raise PermissionError("An active Admin account is required.")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _find_admin(
        connection: sqlite3.Connection,
        actor_user_id: int | str | None,
    ) -> sqlite3.Row | None:
        if actor_user_id is None:
            return None
        try:
            actor_id = int(actor_user_id)
        except (TypeError, ValueError):
            return None
        row = connection.execute(
            "SELECT role, account_status FROM users WHERE user_id = ?",
            (actor_id,),
        ).fetchone()
        if row is None or row["role"] != "Admin" or row["account_status"] != "Active":
            return None
        return row

    def require_admin(self, actor_user_id: int | str | None) -> None:
        with self._admin_connection(actor_user_id):
            return

    def is_admin(self, actor_user_id: int | str | None) -> bool:
        try:
            self.require_admin(actor_user_id)
            return True
        except PermissionError:
            return False

    def create_initial_admin(
        self,
        *,
        full_name: str,
        username: str,
        password: str,
        phone_number: str = "",
    ) -> int:
        """Create the first account only; later creation requires an active Admin."""
        self.ensure_schema()
        connection = sqlite3.connect(self.database_path, timeout=15)
        self._configure_connection(connection)
        try:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
                raise PermissionError(
                    "Initial Admin setup is only allowed when no users exist."
                )
            self._validate_identity(full_name, username)
            if not password:
                raise ValueError("Password is required.")
            cursor = connection.execute(
                """
                INSERT INTO users (
                    full_name, username, password_hash, role, phone_number,
                    account_status, allow_discount_override,
                    allow_inventory_deletion, view_profit_reports,
                    permissions_json
                ) VALUES (?, ?, ?, 'Admin', ?, 'Active', 1, 1, 1, ?)
                """,
                (
                    full_name.strip(),
                    username.strip(),
                    self._hash_password(password),
                    phone_number.strip() or None,
                    serialize_permissions(default_permissions_for_role("Admin"), "Admin"),
                ),
            )
            connection.commit()
            return int(cursor.lastrowid)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def list_users(self, actor_user_id: int | str | None) -> list[dict[str, Any]]:
        with self._admin_connection(actor_user_id) as connection:
            rows = connection.execute(
                """
                SELECT user_id, full_name, username, role, phone_number,
                       account_status, allow_discount_override,
                       allow_inventory_deletion, view_profit_reports,
                       permissions_json
                FROM users ORDER BY user_id
                """
            ).fetchall()
            return [self._user_dict(row) for row in rows]

    def get_user(
        self,
        actor_user_id: int | str | None,
        target_user_id: int,
    ) -> dict[str, Any] | None:
        with self._admin_connection(actor_user_id) as connection:
            row = connection.execute(
                """
                SELECT user_id, full_name, username, role, phone_number,
                       account_status, allow_discount_override,
                       allow_inventory_deletion, view_profit_reports,
                       permissions_json
                FROM users WHERE user_id = ?
                """,
                (int(target_user_id),),
            ).fetchone()
            return self._user_dict(row) if row is not None else None

    def create_user(
        self,
        actor_user_id: int | str | None,
        *,
        full_name: str,
        username: str,
        password: str,
        role: str,
        phone_number: str,
        allow_discount_override: bool,
        allow_inventory_deletion: bool,
        view_profit_reports: bool,
        permissions: Any,
    ) -> int:
        with self._admin_connection(actor_user_id) as connection:
            self._validate_identity(full_name, username)
            if not password:
                raise ValueError("Password is required.")
            self._validate_role(role)
            cursor = connection.execute(
                """
                INSERT INTO users (
                    full_name, username, password_hash, role, phone_number,
                    allow_discount_override, allow_inventory_deletion,
                    view_profit_reports, permissions_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    full_name.strip(),
                    username.strip(),
                    self._hash_password(password),
                    role,
                    phone_number.strip() or None,
                    int(allow_discount_override),
                    int(allow_inventory_deletion),
                    int(view_profit_reports),
                    serialize_permissions(permissions, role),
                ),
            )
            return int(cursor.lastrowid)

    def update_user(
        self,
        actor_user_id: int | str | None,
        target_user_id: int,
        *,
        full_name: str,
        username: str,
        role: str,
        phone_number: str,
        allow_discount_override: bool,
        allow_inventory_deletion: bool,
        view_profit_reports: bool,
        permissions: Any,
    ) -> None:
        with self._admin_connection(actor_user_id) as connection:
            self._validate_identity(full_name, username)
            self._validate_role(role)
            target = connection.execute(
                "SELECT username, role, account_status FROM users WHERE user_id = ?",
                (int(target_user_id),),
            ).fetchone()
            if target is None:
                raise ValueError("The selected user no longer exists.")
            if int(actor_user_id) == int(target_user_id) and role != "Admin":
                raise PermissionError("An Admin cannot demote their own account.")
            if (
                target["role"] == "Admin"
                and target["account_status"] == "Active"
                and role != "Admin"
            ):
                self._require_another_active_admin(connection, int(target_user_id))
            connection.execute(
                """
                UPDATE users
                SET full_name = ?, username = ?, role = ?, phone_number = ?,
                    allow_discount_override = ?, allow_inventory_deletion = ?,
                    view_profit_reports = ?, permissions_json = ?
                WHERE user_id = ?
                """,
                (
                    full_name.strip(),
                    username.strip(),
                    role,
                    phone_number.strip() or None,
                    int(allow_discount_override),
                    int(allow_inventory_deletion),
                    int(view_profit_reports),
                    serialize_permissions(permissions, role),
                    int(target_user_id),
                ),
            )

    def change_password(
        self,
        actor_user_id: int | str | None,
        target_user_id: int,
        new_password: str,
    ) -> None:
        with self._admin_connection(actor_user_id) as connection:
            if not new_password:
                raise ValueError("Password is required.")
            cursor = connection.execute(
                "UPDATE users SET password_hash = ? WHERE user_id = ?",
                (self._hash_password(new_password), int(target_user_id)),
            )
            if cursor.rowcount == 0:
                raise ValueError("The selected user no longer exists.")

    def toggle_status(
        self,
        actor_user_id: int | str | None,
        target_user_id: int,
    ) -> str:
        with self._admin_connection(actor_user_id) as connection:
            if int(actor_user_id) == int(target_user_id):
                raise PermissionError("An Admin cannot disable their own account.")
            row = connection.execute(
                "SELECT role, account_status FROM users WHERE user_id = ?",
                (int(target_user_id),),
            ).fetchone()
            if row is None:
                raise ValueError("The selected user no longer exists.")
            if row["role"] == "Admin" and row["account_status"] == "Active":
                self._require_another_active_admin(connection, int(target_user_id))
            new_status = "Disabled" if row["account_status"] == "Active" else "Active"
            connection.execute(
                "UPDATE users SET account_status = ? WHERE user_id = ?",
                (new_status, int(target_user_id)),
            )
            return new_status

    def delete_user(
        self,
        actor_user_id: int | str | None,
        target_user_id: int,
        *,
        delete_pin: str | None = None,
    ) -> str:
        with sqlite3.connect(self.database_path, timeout=15) as schema_connection:
            ensure_recycle_bin_schema(schema_connection)
        with self._admin_connection(actor_user_id) as connection:
            settings_table = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'app_settings'"
            ).fetchone()
            if settings_table:
                enabled = connection.execute(
                    "SELECT value FROM app_settings WHERE key = ?",
                    (PIN_ENABLED_SETTING,),
                ).fetchone()
                if enabled and str(enabled[0] or "").lower() == "true":
                    saved_hash = connection.execute(
                        "SELECT value FROM app_settings WHERE key = ?",
                        (PIN_HASH_SETTING,),
                    ).fetchone()
                    if not delete_pin or not saved_hash or not verify_pin_hash(
                        delete_pin, str(saved_hash[0] or "")
                    ):
                        raise PermissionError("A valid Delete PIN is required.")
            if int(actor_user_id) == int(target_user_id):
                raise PermissionError("An Admin cannot delete their own account.")
            row = connection.execute(
                "SELECT username, role, account_status FROM users WHERE user_id = ?",
                (int(target_user_id),),
            ).fetchone()
            if row is None:
                raise ValueError("The selected user no longer exists.")
            if row["username"].lower() == "admin":
                raise PermissionError("The built-in admin account cannot be deleted.")
            if row["role"] == "Admin" and row["account_status"] == "Active":
                self._require_another_active_admin(connection, int(target_user_id))
            soft_delete(
                connection,
                entity_type="User account",
                table="users",
                record_id=int(target_user_id),
                summary=str(row["username"]),
            )
            return str(row["username"])

    @staticmethod
    def _user_dict(row: sqlite3.Row) -> dict[str, Any]:
        values = dict(row)
        values["permissions"] = sorted(
            permissions_from_json(values.get("permissions_json"), values["role"])
        )
        return values

    @staticmethod
    def _validate_identity(full_name: str, username: str) -> None:
        if not str(full_name or "").strip() or not str(username or "").strip():
            raise ValueError("Full name and username are required.")

    @staticmethod
    def _validate_role(role: str) -> None:
        if role not in VALID_ROLES:
            raise ValueError("The selected role is invalid.")

    @staticmethod
    def _hash_password(password: str) -> str:
        return hashlib.sha256(password.encode("utf-8")).hexdigest()

    @staticmethod
    def _require_another_active_admin(
        connection: sqlite3.Connection,
        user_id: int,
    ) -> None:
        remaining = connection.execute(
            """
            SELECT COUNT(*) FROM users
            WHERE role = 'Admin' AND account_status = 'Active' AND user_id != ?
            """,
            (user_id,),
        ).fetchone()[0]
        if int(remaining) == 0:
            raise PermissionError("At least one active Admin account must remain.")
