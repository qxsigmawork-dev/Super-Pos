from views.sales_window import build_invoice_whatsapp_message


def test_build_invoice_whatsapp_message_includes_summary_details():
    message = build_invoice_whatsapp_message(
        customer_name="Ali Khan",
        invoice_no="SS-000001",
        date_time="2026-08-17 10:30:00",
        shop_name="Super Stationers & Sports",
        total_bill=1250.0,
        paid_amount=1000.0,
        new_khata_balance=250.0,
    )

    assert "Super Stationers & Sports" in message
    assert "SS-000001" in message
    assert "2026-08-17 10:30:00" in message
    assert "Rs. 1,250.00" in message
    assert "Rs. 1,000.00" in message
    assert "Rs. 250.00" in message


def test_build_invoice_whatsapp_message_handles_missing_customer():
    message = build_invoice_whatsapp_message(
        customer_name="",
        invoice_no="SS-000002",
        date_time="2026-08-17 10:35:00",
        shop_name="Shop",
        total_bill=500.0,
        paid_amount=500.0,
        new_khata_balance=0.0,
    )

    assert "Customer" in message
