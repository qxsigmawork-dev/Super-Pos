from views.sales_window import build_invoice_whatsapp_message
from PySide6.QtCore import QCoreApplication
from services.whatsapp_service import MessageQueueManager


def test_build_invoice_whatsapp_message_includes_summary_details():
    message = build_invoice_whatsapp_message(
        customer_name="Ali Khan",
        invoice_no="SS-000001",
        date_time="2026-08-17 10:30:00",
        shop_name="Mock Shop Name",
        total_bill=1250.0,
        paid_amount=1000.0,
        new_khata_balance=250.0,
    )

    assert "Mock Shop Name" in message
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


def test_message_queue_manager_stores_message_and_uses_fifteen_second_interval():
    app = QCoreApplication.instance() or QCoreApplication([])
    manager = MessageQueueManager()
    try:
        assert manager.timer.interval() == 15_000
        assert manager.enqueue("03001234567", "Invoice summary", "C:/invoices/bill.pdf")
        assert manager.queue == [{
            "number": "923001234567",
            "text": "Invoice summary",
            "pdf_path": "C:/invoices/bill.pdf",
        }]
    finally:
        manager.timer.stop()
        manager.deleteLater()
        app.processEvents()


def test_message_queue_manager_dispatches_one_item_per_tick(monkeypatch):
    import services.whatsapp_service as whatsapp_service

    app = QCoreApplication.instance() or QCoreApplication([])
    dispatched = []

    class FakeSignal:
        def connect(self, callback):
            pass

    class FakeWorker:
        def __init__(self, payload, parent):
            self.payload = payload
            self.result = FakeSignal()
            self.finished = FakeSignal()

        def start(self):
            dispatched.append(self.payload)

        def deleteLater(self):
            pass

    monkeypatch.setattr(whatsapp_service, "_QueuedMessageWorker", FakeWorker)
    manager = MessageQueueManager()
    try:
        manager.enqueue("03001234567", "First")
        manager.enqueue("03007654321", "Second")

        manager._send_next()
        assert [item["text"] for item in dispatched] == ["First"]
        assert [item["text"] for item in manager.queue] == ["Second"]

        manager._send_next()
        manager._send_next()
        assert [item["text"] for item in dispatched] == ["First", "Second"]
        assert manager.queue == []
    finally:
        manager.timer.stop()
        manager.deleteLater()
        app.processEvents()
