import sqlite3

import pytest

from services.user_service import UserService
from utils.module_permissions import (
    DASHBOARD_LABEL_PERMISSIONS,
    LAUNCH_KEY_PERMISSIONS,
    ensure_user_permissions_schema,
    get_user_permissions,
    has_module_permission,
)


def test_permissions_migration_preserves_users_and_is_idempotent(tmp_path):
    database_path = tmp_path / "super_pos.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE users (
                user_id INTEGER PRIMARY KEY,
                full_name TEXT NOT NULL,
                username TEXT NOT NULL,
                role TEXT NOT NULL,
                account_status TEXT NOT NULL
            )
            """
        )
        connection.execute(
            "INSERT INTO users VALUES (1, 'Existing Admin', 'owner', 'Admin', 'Active')"
        )
        connection.execute(
            "INSERT INTO users VALUES (2, 'Existing Cashier', 'cashier', 'Cashier', 'Active')"
        )

        ensure_user_permissions_schema(connection)
        first_state = connection.execute(
            "SELECT user_id, full_name, username, role, account_status, permissions_json "
            "FROM users ORDER BY user_id"
        ).fetchall()
        ensure_user_permissions_schema(connection)
        second_state = connection.execute(
            "SELECT user_id, full_name, username, role, account_status, permissions_json "
            "FROM users ORDER BY user_id"
        ).fetchall()

    assert first_state == second_state
    assert [row[:5] for row in first_state] == [
        (1, "Existing Admin", "owner", "Admin", "Active"),
        (2, "Existing Cashier", "cashier", "Cashier", "Active"),
    ]
    assert "sales_counter" in get_user_permissions_for_database(database_path, 2)


def get_user_permissions_for_database(database_path, user_id):
    with sqlite3.connect(database_path) as connection:
        return get_user_permissions(connection, user_id)


def test_user_service_requires_active_admin_and_persists_permissions(tmp_path):
    database_path = tmp_path / "users.db"
    service = UserService(database_path)
    admin_id = service.create_initial_admin(
        full_name="Owner",
        username="owner",
        password="secret",
    )
    cashier_id = service.create_user(
        admin_id,
        full_name="Cashier",
        username="cashier",
        password="secret",
        role="Cashier",
        phone_number="",
        allow_discount_override=False,
        allow_inventory_deletion=False,
        view_profit_reports=False,
        permissions=["sales_counter", "messaging", "user_management"],
    )

    with pytest.raises(PermissionError):
        service.create_user(
            cashier_id,
            full_name="Intruder",
            username="intruder",
            password="secret",
            role="Admin",
            phone_number="",
            allow_discount_override=False,
            allow_inventory_deletion=False,
            view_profit_reports=False,
            permissions=[],
        )
    with pytest.raises(PermissionError):
        service.list_users(cashier_id)

    with sqlite3.connect(database_path) as connection:
        assert has_module_permission(connection, cashier_id, "sales_counter")
        assert has_module_permission(connection, cashier_id, "messaging")
        assert not has_module_permission(connection, cashier_id, "user_management")

    service.update_user(
        admin_id,
        cashier_id,
        full_name="Cashier",
        username="cashier",
        role="Cashier",
        phone_number="",
        allow_discount_override=False,
        allow_inventory_deletion=False,
        view_profit_reports=False,
        permissions=["stock_manager"],
    )
    with sqlite3.connect(database_path) as connection:
        assert has_module_permission(connection, cashier_id, "stock_manager")
        assert not has_module_permission(connection, cashier_id, "sales_counter")


def test_admin_module_selection_still_reserves_user_management(tmp_path):
    database_path = tmp_path / "admin-permissions.db"
    service = UserService(database_path)
    admin_id = service.create_initial_admin(
        full_name="Owner",
        username="owner",
        password="secret",
    )
    service.update_user(
        admin_id,
        admin_id,
        full_name="Owner",
        username="owner",
        role="Admin",
        phone_number="",
        allow_discount_override=True,
        allow_inventory_deletion=True,
        view_profit_reports=True,
        permissions=["stock_manager"],
    )

    with sqlite3.connect(database_path) as connection:
        permissions = get_user_permissions(connection, admin_id)

    assert permissions == {"stock_manager", "user_management"}


def test_dashboard_route_keys_are_mapped_to_permissions():
    assert {
        "sales_counter",
        "stock_manager",
        "returns_history",
        "ledger",
        "barcode_generator",
        "expense_tracker",
        "cash_flow",
        "reports",
        "messaging",
        "ai_assistant",
        "settings",
        "dahua_camera",
        "user_management",
        "database_hub",
        "db_config",
        "backup",
        "supplier",
    }.issubset(LAUNCH_KEY_PERMISSIONS)
    assert "CLOSE SESSION" in DASHBOARD_LABEL_PERMISSIONS
