import sqlite3
import unittest

from database.db_manager import DatabaseManager


class InvoiceSequenceTests(unittest.TestCase):
    def test_next_invoice_uses_highest_remaining_suffix(self):
        conn = sqlite3.connect(':memory:')
        conn.execute('CREATE TABLE sales (id INTEGER PRIMARY KEY, invoice_no TEXT)')
        conn.execute("INSERT INTO sales (invoice_no) VALUES ('BS1')")
        conn.execute("INSERT INTO sales (invoice_no) VALUES ('BS2')")
        conn.execute("INSERT INTO sales (invoice_no) VALUES ('BS3')")
        conn.execute("DELETE FROM sales WHERE invoice_no = 'BS3'")
        manager = DatabaseManager(connection=conn)
        self.assertEqual(manager.get_next_invoice_number('BS'), 'BS3')

    def test_next_invoice_uses_highest_suffix_when_a_middle_record_is_missing(self):
        conn = sqlite3.connect(':memory:')
        conn.execute('CREATE TABLE sales (id INTEGER PRIMARY KEY, invoice_no TEXT)')
        conn.execute("INSERT INTO sales (invoice_no) VALUES ('BS1')")
        conn.execute("INSERT INTO sales (invoice_no) VALUES ('BS3')")
        manager = DatabaseManager(connection=conn)
        self.assertEqual(manager.get_next_invoice_number('BS'), 'BS4')


if __name__ == '__main__':
    unittest.main()
