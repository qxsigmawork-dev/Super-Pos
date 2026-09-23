import sqlite3
import unittest

from database.db_manager import DatabaseManager


class AIAggregationRegressionTests(unittest.TestCase):
    def test_get_real_time_demand_snapshot_returns_zero_sales_rows(self):
        conn = sqlite3.connect(':memory:')
        conn.execute(
            """
            CREATE TABLE products (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                stock INTEGER NOT NULL DEFAULT 0,
                stock_quantity INTEGER NOT NULL DEFAULT 0,
                category TEXT
            )
            """
        )
        conn.execute("INSERT INTO products (id, name, stock, stock_quantity, category) VALUES (1, 'Notebook', 40, 40, 'Stationery')")
        conn.execute("INSERT INTO products (id, name, stock, stock_quantity, category) VALUES (2, 'Football', 12, 12, 'Sports')")
        conn.execute(
            """
            CREATE TABLE sale_items (
                id INTEGER PRIMARY KEY,
                product_id INTEGER,
                quantity REAL NOT NULL DEFAULT 0,
                total REAL NOT NULL DEFAULT 0
            )
            """
        )
        manager = DatabaseManager(connection=conn)
        snapshot = manager.get_product_demand_snapshot()

        self.assertIn('high_demand', snapshot)
        self.assertIn('slow_demand', snapshot)
        self.assertEqual(len(snapshot['high_demand']), 2)
        self.assertEqual(len(snapshot['slow_demand']), 2)
        self.assertEqual(snapshot['high_demand'][0]['total_sold'], 0.0)
        self.assertEqual(snapshot['slow_demand'][0]['total_sold'], 0.0)

    def test_get_connection_uses_wal_and_busy_timeout(self):
        manager = DatabaseManager(db_path=':memory:')
        conn = manager.get_connection()
        self.assertEqual(conn.execute('PRAGMA journal_mode').fetchone()[0].upper(), 'WAL')
        self.assertGreaterEqual(int(conn.execute('PRAGMA busy_timeout').fetchone()[0]), 5000)
        conn.close()


if __name__ == '__main__':
    unittest.main()
