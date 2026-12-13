import unittest
import sqlite3

from services.recycle_bin import restore
from services.user_service import UserService
from utils.delete_protection import hash_delete_pin, verify_pin_hash


class DeleteProtectionTests(unittest.TestCase):
    def test_pin_hash_verifies_only_matching_pin(self):
        stored_hash = hash_delete_pin("1234")

        self.assertTrue(verify_pin_hash("1234", stored_hash))
        self.assertFalse(verify_pin_hash("4321", stored_hash))

    def test_pin_requires_four_to_twelve_digits(self):
        for invalid_pin in ("", "123", "12a4", "1234567890123"):
            with self.subTest(pin=invalid_pin):
                with self.assertRaises(ValueError):
                    hash_delete_pin(invalid_pin)

def test_user_delete_requires_pin_and_can_be_restored(tmp_path):
    database_path = tmp_path / "users.db"
    service = UserService(database_path)
    admin_id = service.create_initial_admin(
        full_name="Owner",
        username="owner",
        password="secret",
    )
    staff_id = service.create_user(
        admin_id,
        full_name="Staff",
        username="staff",
        password="secret",
        role="Cashier",
        phone_number="",
        allow_discount_override=False,
        allow_inventory_deletion=False,
        view_profit_reports=False,
        permissions=[],
    )
    pin_hash = hash_delete_pin("1234")
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "CREATE TABLE app_settings (key TEXT PRIMARY KEY, value TEXT)"
        )
        connection.executemany(
            "INSERT INTO app_settings(key, value) VALUES (?, ?)",
            [
                ("delete_pin_enabled", "true"),
                ("delete_pin_hash", pin_hash),
            ],
        )

    import pytest

    with pytest.raises(PermissionError):
        service.delete_user(admin_id, staff_id, delete_pin="0000")
    assert service.delete_user(admin_id, staff_id, delete_pin="1234") == "staff"

    with sqlite3.connect(database_path) as connection:
        assert connection.execute(
            "SELECT user_id FROM users WHERE user_id = ?", (staff_id,)
        ).fetchone() is None
        recycle_id = connection.execute(
            "SELECT id FROM recycle_bin WHERE entity_type = 'User account'"
        ).fetchone()[0]
        restore(connection, recycle_id)
        assert connection.execute(
            "SELECT username FROM users WHERE user_id = ?", (staff_id,)
        ).fetchone()[0] == "staff"
