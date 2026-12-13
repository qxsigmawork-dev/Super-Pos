import sqlite3
import unittest
from datetime import datetime, timedelta, timezone

from database.db_manager import DatabaseManager
from services.internal_accounts import (
    add_account_transaction,
    current_account_balance,
    ensure_internal_accounts_schema,
)
from services.recycle_bin import (
    ensure_recycle_bin_schema,
    list_items,
    purge_expired,
    restore,
    soft_delete,
)


class InternalAccountsTests(unittest.TestCase):
    def test_salary_and_advance_can_leave_negative_balance(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        ensure_internal_accounts_schema(connection)
        account_id = connection.execute(
            "INSERT INTO internal_accounts(name, account_type, opening_balance) VALUES (?, ?, ?)",
            ("Apprentice", "Son / Apprentice", 0),
        ).lastrowid

        add_account_transaction(connection, account_id, "Salary earned", 1000)
        add_account_transaction(connection, account_id, "Money given / advance", 1250)

        self.assertEqual(current_account_balance(connection, account_id), -250)
        connection.close()


class RecycleBinTests(unittest.TestCase):
    def test_restore_returns_record_to_its_original_table(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        connection.execute(
            "CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT NOT NULL, barcode TEXT)"
        )
        ensure_recycle_bin_schema(connection)
        connection.execute(
            "INSERT INTO products(id, name, barcode) VALUES (?, ?, ?)",
            (7, "Garment", "SKU-7"),
        )

        recycle_id = soft_delete(
            connection,
            entity_type="Product",
            table="products",
            record_id=7,
            summary="Garment",
        )
        self.assertIsNone(connection.execute("SELECT id FROM products WHERE id = 7").fetchone())
        self.assertEqual(list_items(connection)[0]["days_remaining"], 30)

        restore(connection, recycle_id)
        row = connection.execute(
            "SELECT id, name, barcode FROM products WHERE id = 7"
        ).fetchone()
        self.assertEqual(tuple(row), (7, "Garment", "SKU-7"))
        self.assertEqual(list_items(connection), [])
        connection.close()

    def test_restoring_customer_ledger_reapplies_cached_balance(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        connection.executescript(
            """
            CREATE TABLE customers (
                id INTEGER PRIMARY KEY, name TEXT, current_balance REAL DEFAULT 0
            );
            CREATE TABLE customer_ledger (
                id INTEGER PRIMARY KEY, customer_id INTEGER, debit REAL DEFAULT 0,
                credit REAL DEFAULT 0, note TEXT
            );
            INSERT INTO customers VALUES (1, 'Customer', 10);
            INSERT INTO customer_ledger VALUES (3, 1, 25, 0, 'Manual');
            """
        )
        ensure_recycle_bin_schema(connection)

        recycle_id = soft_delete(
            connection,
            entity_type="Customer ledger entry",
            table="customer_ledger",
            record_id=3,
            summary="Manual entry",
        )
        connection.execute("UPDATE customers SET current_balance = current_balance - 25 WHERE id = 1")
        restore(connection, recycle_id)

        self.assertEqual(
            connection.execute("SELECT current_balance FROM customers WHERE id = 1").fetchone()[0],
            10,
        )
        connection.close()

    def test_startup_migration_creates_account_and_recycle_tables(self):
        connection = sqlite3.connect(":memory:")
        manager = DatabaseManager(connection=connection)
        manager.initialize_database()

        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        self.assertIn("internal_accounts", tables)
        self.assertIn("internal_account_ledger", tables)
        self.assertIn("recycle_bin", tables)
        connection.close()

    def test_purge_removes_records_past_30_days(self):
        connection = sqlite3.connect(":memory:")
        ensure_recycle_bin_schema(connection)
        now = datetime.now(timezone.utc)
        connection.execute(
            "INSERT INTO recycle_bin(entity_type, summary, deleted_at, record_json) VALUES (?, ?, ?, ?)",
            ("Product", "Expired", (now - timedelta(days=31)).isoformat(), "[]"),
        )

        self.assertEqual(purge_expired(connection, now=now), 1)
        self.assertEqual(list_items(connection), [])
        connection.close()

    def test_expired_item_cannot_be_restored(self):
        connection = sqlite3.connect(":memory:")
        ensure_recycle_bin_schema(connection)
        now = datetime.now(timezone.utc)
        cursor = connection.execute(
            "INSERT INTO recycle_bin(entity_type, summary, deleted_at, record_json) VALUES (?, ?, ?, ?)",
            ("Product", "Expired", (now - timedelta(days=31)).isoformat(), "[]"),
        )

        with self.assertRaises(LookupError):
            restore(connection, int(cursor.lastrowid))
        connection.close()
