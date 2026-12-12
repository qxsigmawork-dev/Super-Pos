import json
import sqlite3
import unittest

from utils.invoice_snapshot import (
    build_invoice_snapshot_payload,
    create_invoice_snapshot,
    ensure_invoice_snapshot_schema,
    get_invoice_snapshot_for_reprint,
)


class InvoiceSnapshotEngineTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.conn.row_factory = sqlite3.Row
        ensure_invoice_snapshot_schema(self.conn)

        self.conn.execute(
            """
            CREATE TABLE sales (
                id INTEGER PRIMARY KEY,
                invoice_no TEXT NOT NULL,
                customer_id INTEGER,
                customer_name TEXT,
                is_khata INTEGER NOT NULL DEFAULT 0,
                billing_mode TEXT NOT NULL,
                gross_total REAL NOT NULL,
                cart_discount REAL NOT NULL,
                net_total REAL NOT NULL,
                paid_amount REAL,
                credit_amount REAL,
                printed_format TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE sale_items (
                id INTEGER PRIMARY KEY,
                sale_id INTEGER NOT NULL,
                product_id INTEGER,
                barcode TEXT,
                item_name TEXT NOT NULL,
                unit_price REAL NOT NULL,
                quantity REAL NOT NULL,
                discount REAL NOT NULL,
                discount_percent REAL NOT NULL,
                total REAL NOT NULL,
                cost_price REAL NOT NULL DEFAULT 0
            )
            """
        )
        self.conn.execute("ALTER TABLE sale_items ADD COLUMN unit TEXT NOT NULL DEFAULT 'pcs'")

    def test_snapshot_payload_is_deterministic_and_hashable(self):
        sale_id = self.conn.execute(
            "INSERT INTO sales(invoice_no, customer_id, customer_name, is_khata, billing_mode, gross_total, cart_discount, net_total, paid_amount, credit_amount, printed_format, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ('SS-000001', 12, 'Ali', 0, 'Retail', 1400.0, 100.0, 1300.0, 1300.0, 0.0, 'A5', '2025-01-01 09:00:00'),
        ).lastrowid
        self.conn.execute(
            "INSERT INTO sale_items(sale_id, product_id, barcode, item_name, unit_price, quantity, discount, discount_percent, total, cost_price) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (sale_id, 77, 'B001', 'Notebook', 200.0, 5, 0.0, 0.0, 1000.0, 120.0),
        )
        self.conn.execute(
            "UPDATE sale_items SET unit = 'meter' WHERE sale_id = ? AND product_id = 77",
            (sale_id,),
        )
        self.conn.execute(
            "INSERT INTO sale_items(sale_id, product_id, barcode, item_name, unit_price, quantity, discount, discount_percent, total, cost_price) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (sale_id, 88, 'B002', 'Pen', 80.0, 5, 0.0, 0.0, 400.0, 50.0),
        )

        payload = build_invoice_snapshot_payload(self.conn, sale_id, shop_info={'business_name': 'Test Shop'})
        self.assertEqual(payload['invoice_no'], 'SS-000001')
        self.assertEqual(len(payload['items']), 2)
        self.assertEqual(payload['items'][0]['unit'], 'meter')
        self.assertIn('snapshot_hash', payload)
        self.assertTrue(payload['snapshot_hash'])

    def test_reprint_uses_original_snapshot_even_after_live_data_changes(self):
        sale_id = self.conn.execute(
            "INSERT INTO sales(invoice_no, customer_id, customer_name, is_khata, billing_mode, gross_total, cart_discount, net_total, paid_amount, credit_amount, printed_format, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ('SS-000010', 2, 'Babar', 0, 'Retail', 500.0, 50.0, 450.0, 450.0, 0.0, 'A5', '2025-01-02 08:30:00'),
        ).lastrowid
        self.conn.execute(
            "INSERT INTO sale_items(sale_id, product_id, barcode, item_name, unit_price, quantity, discount, discount_percent, total, cost_price) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (sale_id, 101, 'C101', 'Marker', 100.0, 3, 0.0, 0.0, 300.0, 60.0),
        )

        snapshot = create_invoice_snapshot(self.conn, sale_id, shop_info={'business_name': 'Test Shop'})
        self.assertIsInstance(snapshot, dict)

        self.conn.execute('UPDATE sales SET net_total = 999.99, gross_total = 999.99 WHERE id = ?', (sale_id,))
        self.conn.execute('UPDATE sale_items SET total = 999.99 WHERE sale_id = ?', (sale_id,))

        reprint = get_invoice_snapshot_for_reprint(self.conn, sale_id)
        self.assertEqual(reprint['invoice_no'], 'SS-000010')
        self.assertEqual(float(reprint['net_total']), 450.0)
        self.assertEqual(len(reprint['items']), 1)
        self.assertEqual(float(reprint['items'][0]['total']), 300.0)


if __name__ == '__main__':
    unittest.main()
