import sqlite3
import unittest

from database.db_manager import DatabaseManager


class DatabaseManagerBalanceTests(unittest.TestCase):
    def test_customer_real_balance_uses_opening_balance_plus_ledger_delta(self) -> None:
        conn = sqlite3.connect(':memory:')
        conn.row_factory = sqlite3.Row
        conn.execute(
            """
            CREATE TABLE customers (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                phone TEXT,
                opening_balance REAL NOT NULL DEFAULT 0,
                balance REAL NOT NULL DEFAULT 0,
                current_balance REAL NOT NULL DEFAULT 0,
                is_khata INTEGER NOT NULL DEFAULT 1
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE customer_ledger (
                id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL,
                transaction_date TEXT NOT NULL,
                invoice_no TEXT,
                debit REAL NOT NULL DEFAULT 0,
                credit REAL NOT NULL DEFAULT 0,
                note TEXT,
                description TEXT
            )
            """
        )
        conn.execute(
            "INSERT INTO customers(id, name, opening_balance, balance, current_balance, is_khata) VALUES (?, ?, ?, ?, ?, ?)",
            (1, 'Ali', 250.0, 999.0, 999.0, 1),
        )
        conn.execute(
            "INSERT INTO customer_ledger(customer_id, transaction_date, invoice_no, debit, credit, note, description) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (1, '2024-01-01 10:00:00', 'INV-1', 600.0, 200.0, 'Sale', 'Sale'),
        )
        conn.execute(
            "INSERT INTO customer_ledger(customer_id, transaction_date, invoice_no, debit, credit, note, description) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (1, '2024-01-02 10:00:00', 'PAY-1', 0.0, 100.0, 'Cash recovery', 'Cash recovery'),
        )

        manager = DatabaseManager(conn)
        balance = manager.get_customer_real_balance(1)

        self.assertAlmostEqual(balance, 550.0)
        refreshed = conn.execute(
            "SELECT balance, current_balance FROM customers WHERE id = ?",
            (1,),
        ).fetchone()
        self.assertAlmostEqual(float(refreshed['balance']), 550.0)
        self.assertAlmostEqual(float(refreshed['current_balance']), 550.0)


if __name__ == '__main__':
    unittest.main()
