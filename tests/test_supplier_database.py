import sqlite3
import unittest

from database.db_manager import DatabaseManager, ensure_supplier_name_schema


class SupplierDatabaseTests(unittest.TestCase):
    def test_supplier_add_and_update_keep_name_aliases_in_sync(self):
        connection = sqlite3.connect(":memory:")
        connection.execute(
            """
            CREATE TABLE suppliers (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                company_name TEXT,
                supplier_name TEXT,
                contact_person TEXT,
                phone TEXT,
                address TEXT,
                opening_balance REAL DEFAULT 0
            )
            """
        )
        manager = DatabaseManager(connection=connection)

        supplier_id = manager.add_supplier(company_name="Northwind", phone="123")
        manager.update_supplier(supplier_id, supplier_name="Northwind Trading")

        supplier = connection.execute(
            "SELECT name, company_name, supplier_name, phone FROM suppliers WHERE id = ?",
            (supplier_id,),
        ).fetchone()
        self.assertEqual(
            tuple(supplier),
            ("Northwind Trading", "Northwind Trading", "Northwind Trading", "123"),
        )
        connection.close()

    def test_existing_company_name_schema_migrates_and_accepts_supplier(self):
        connection = sqlite3.connect(":memory:")
        connection.execute(
            """
            CREATE TABLE suppliers (
                id INTEGER PRIMARY KEY,
                company_name TEXT NOT NULL,
                phone TEXT,
                address TEXT
            )
            """
        )
        connection.execute(
            "INSERT INTO suppliers (company_name, phone) VALUES (?, ?)",
            ("Legacy Supplier", "456"),
        )

        ensure_supplier_name_schema(connection)
        manager = DatabaseManager(connection=connection)
        supplier_id = manager.add_supplier(company_name="New Supplier")

        migrated_name = connection.execute(
            "SELECT name FROM suppliers WHERE id = 1"
        ).fetchone()[0]
        inserted = connection.execute(
            "SELECT name, company_name FROM suppliers WHERE id = ?",
            (supplier_id,),
        ).fetchone()
        self.assertEqual(migrated_name, "Legacy Supplier")
        self.assertEqual(tuple(inserted), ("New Supplier", "New Supplier"))
        connection.close()


if __name__ == "__main__":
    unittest.main()
