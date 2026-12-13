import sqlite3
from types import SimpleNamespace
import unittest

from views.customer_window import CustomerWindow
from views.sales_window import SalesWindow


class CustomerLedgerEntryTests(unittest.TestCase):
    def test_ledger_entry_records_net_sale_and_cash_received(self):
        debit, credit = SalesWindow.build_customer_ledger_entry(1250.0, 400.0)
        self.assertEqual(debit, 1250.0)
        self.assertEqual(credit, 400.0)

    def test_ledger_entry_uses_net_payable_not_retail_subtotal(self):
        gross_total = 1600.0
        discount_total = 350.0
        net_payable = gross_total - discount_total
        debit, credit = SalesWindow.build_customer_ledger_entry(net_payable, 300.0)
        self.assertEqual(debit, 1250.0)
        self.assertEqual(credit, 300.0)

    def test_ledger_item_details_show_invoice_and_return_quantities(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        connection.executescript(
            """
            CREATE TABLE sales (id INTEGER PRIMARY KEY, invoice_no TEXT);
            CREATE TABLE sale_items (
                id INTEGER PRIMARY KEY, sale_id INTEGER, item_name TEXT,
                quantity REAL, unit TEXT
            );
            CREATE TABLE customer_ledger (
                id INTEGER PRIMARY KEY, invoice_no TEXT, note TEXT, description TEXT
            );
            INSERT INTO sales VALUES (1, 'INV-1');
            INSERT INTO sale_items VALUES (1, 1, 'Cotton', 1.25, 'meter');
            INSERT INTO sale_items VALUES (2, 1, 'Buttons', 4, 'pcs');
            INSERT INTO customer_ledger VALUES (1, 'INV-1', 'Bill', NULL);
            INSERT INTO customer_ledger VALUES (
                2, 'INV-1', 'Item Return', 'Returned: Cotton: 0.25 meter'
            );
            """
        )
        window = SimpleNamespace(connection=connection)

        sale_entry = connection.execute(
            "SELECT * FROM customer_ledger WHERE id = 1"
        ).fetchone()
        return_entry = connection.execute(
            "SELECT * FROM customer_ledger WHERE id = 2"
        ).fetchone()

        self.assertEqual(
            CustomerWindow._ledger_item_details(window, sale_entry),
            "Cotton: 1.25 meter; Buttons: 4 pcs",
        )
        self.assertEqual(
            CustomerWindow._ledger_item_details(window, return_entry),
            "Returned: Cotton: 0.25 meter",
        )
        connection.close()


if __name__ == "__main__":
    unittest.main()
