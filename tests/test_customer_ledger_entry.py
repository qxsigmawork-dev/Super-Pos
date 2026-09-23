import unittest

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


if __name__ == "__main__":
    unittest.main()
