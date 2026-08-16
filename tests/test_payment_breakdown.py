from utils.payment_breakdown import resolve_payment_breakdown


def test_partial_payment_breakdown_uses_credit_amount_and_status() -> None:
    summary = resolve_payment_breakdown(1000.0, 400.0, None)

    assert summary["grand_total"] == 1000.0
    assert summary["paid_amount"] == 400.0
    assert summary["credit_amount"] == 600.0
    assert summary["payment_status"] == "PARTIAL PAYMENT"


def test_full_cash_and_khata_breakdowns_are_distinguished() -> None:
    cash_summary = resolve_payment_breakdown(500.0, 500.0, 0.0)
    khata_summary = resolve_payment_breakdown(500.0, 0.0, 500.0)

    assert cash_summary["payment_status"] == "FULL CASH"
    assert khata_summary["payment_status"] == "KHATA"
    assert khata_summary["credit_amount"] == 500.0
