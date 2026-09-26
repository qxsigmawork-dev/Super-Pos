from unittest.mock import patch

from views.a5_invoice_printer import _receipt_item_price_and_discount
from views.thermal_printer import _get_active_printer_names, _resolve_printer_name, generate_thermal_receipt_html, print_thermal_receipt


def test_stationery_uses_wholesale_and_zero_discount() -> None:
    item = {
        "name": "Notebook",
        "category": "Stationery",
        "price": 120.0,
        "quantity": 2,
        "discount_percent": 12.5,
        "wholesale_price": 90.0,
        "total": 240.0,
    }

    normalized = _receipt_item_price_and_discount(item)

    assert normalized["price"] == 90.0
    assert normalized["discount_percent"] == 0.0
    assert normalized["disc_amount"] == 0.0
    assert normalized["total"] == 180.0


def test_non_stationery_items_keep_retail_discount_logic() -> None:
    item = {
        "name": "Novel",
        "category": "Books",
        "price": 120.0,
        "quantity": 2,
        "discount_percent": 12.5,
        "wholesale_price": 90.0,
        "total": 240.0,
    }

    normalized = _receipt_item_price_and_discount(item)

    assert normalized["price"] == 120.0
    assert normalized["discount_percent"] == 12.5
    assert normalized["total"] == 240.0


def test_thermal_receipt_totals_use_invoice_fields_and_paid_amount() -> None:
    receipt_html = generate_thermal_receipt_html({
        "gross_total": 4233.0,
        "net_total": 4133.0,
        "gross": 9999.0,
        "net": 9999.0,
        "discount": 100.0,
        "paid_amount": 200.0,
        "credit_amount": 3933.0,
        "previous_khata": 40618.68,
        "total_khata_due": 44551.68,
        "items": [],
    })

    assert "GROSS TOTAL</td>\n            <td style=\"text-align:right;\">Rs. 4,233.00" in receipt_html
    assert "PAID AMOUNT</td>\n            <td style=\"text-align:right;\">Rs. 200.00" in receipt_html
    assert "TODAY'S REMAINING</td>\n            <td style=\"text-align:right;\">Rs. 4,033.00" in receipt_html
    assert "TODAY CREDIT" not in receipt_html
    assert "PREV KHATA</td>\n            <td style=\"text-align:right;\">Rs. 40,618.68" in receipt_html
    assert "TOTAL KHATA DUE</td>\n            <td style=\"text-align:right;\">Rs. 44,651.68" in receipt_html
    ordered_rows = [
        receipt_html.index("GROSS TOTAL"),
        receipt_html.index("PAID AMOUNT"),
        receipt_html.index("TODAY'S REMAINING"),
        receipt_html.index("PREV KHATA"),
        receipt_html.index("TOTAL KHATA DUE"),
    ]
    assert ordered_rows == sorted(ordered_rows)


def test_thermal_receipt_gross_uses_raw_item_rates_for_legacy_payload() -> None:
    receipt_html = generate_thermal_receipt_html({
        "gross": 4133.0,
        "net": 4133.0,
        "paid_amount": 200.0,
        "items": [{"qty": 1, "price": 4233.0, "total": 4133.0}],
    })

    assert "GROSS TOTAL</td>\n            <td style=\"text-align:right;\">Rs. 4,233.00" in receipt_html
    assert "TODAY'S REMAINING</td>\n            <td style=\"text-align:right;\">Rs. 4,033.00" in receipt_html


def test_resolve_printer_name_uses_configured_thermal_printer() -> None:
    configured = _resolve_printer_name("thermal")
    assert configured == "A6S"

    configured_a5 = _resolve_printer_name("a5")
    assert configured_a5 == "HP LaserJet 1018"


def test_get_active_printer_names_filters_offline_printers() -> None:
    class DummyPrinterInfo:
        def __init__(self, name: str, state: str):
            self._name = name
            self._state = state

        def printerName(self) -> str:
            return self._name

        def state(self):
            return self._state

    with patch("views.thermal_printer.QPrinterInfo.availablePrinters", return_value=[
        DummyPrinterInfo("Ready Printer", "idle"),
        DummyPrinterInfo("Offline Printer", "error"),
        DummyPrinterInfo("Second Ready Printer", "active"),
    ]):
        assert _get_active_printer_names() == ["Ready Printer", "Second Ready Printer"]


def test_print_thermal_receipt_uses_exact_available_printer_match() -> None:
    class DummyPrinterInfo:
        def __init__(self, name: str):
            self._name = name

        def printerName(self) -> str:
            return self._name

    with patch("views.thermal_printer.QPrinterInfo.availablePrinters", return_value=[
        DummyPrinterInfo("HP LaserJet 1018"),
        DummyPrinterInfo(" A6S "),
    ]), patch("views.thermal_printer._resolve_printer_name", return_value=" a6s "), patch("views.thermal_printer.QPrinter") as mock_printer, patch("views.thermal_printer.QTextDocument") as mock_document:
        mock_printer.Unit.Point = 2
        mock_printer.Unit.DevicePixel = 1
        success, message = print_thermal_receipt({"invoice_no": "INV-1", "items": []}, printer_name="")

    assert success is True
    assert "Thermal receipt printed successfully" in message
    mock_printer.return_value.setPrinterName.assert_called_once_with("A6S")
    mock_document.return_value.print_.assert_called_once()


def test_print_thermal_receipt_reports_missing_windows_printer() -> None:
    class DummyPrinterInfo:
        def __init__(self, name: str):
            self._name = name

        def printerName(self) -> str:
            return self._name

    with patch("views.thermal_printer.QPrinterInfo.availablePrinters", return_value=[
        DummyPrinterInfo("HP LaserJet 1018"),
    ]), patch("views.thermal_printer.QPrinter") as mock_printer, patch("views.thermal_printer.QTextDocument") as mock_document:
        success, message = print_thermal_receipt({"invoice_no": "INV-1", "items": []}, printer_name="Missing Thermal Printer")

    assert success is False
    assert "Printer Missing Thermal Printer not found in Windows." in message
    mock_printer.assert_not_called()
    mock_document.assert_not_called()


def test_print_thermal_receipt_uses_point_based_document_width() -> None:
    from PySide6.QtCore import QSizeF
    from PySide6.QtPrintSupport import QPrinter

    class DummyPrinterInfo:
        def __init__(self, name: str):
            self._name = name

        def printerName(self) -> str:
            return self._name

    class DummyRect:
        def __init__(self, width: float, height: float):
            self._width = width
            self._height = height

        def width(self):
            return self._width

        def size(self):
            return QSizeF(self._width, self._height)

    def fake_page_rect(unit):
        if unit == 2:
            return DummyRect(226.77, 850.39)
        return DummyRect(340, 850.39)

    with patch("views.thermal_printer.QPrinterInfo.availablePrinters", return_value=[
        DummyPrinterInfo("A6S"),
    ]), patch("views.thermal_printer.QPrinter") as mock_printer, patch("views.thermal_printer.QTextDocument") as mock_document:
        mock_printer.Unit.Point = 2
        mock_printer.Unit.DevicePixel = 1
        mock_printer.return_value.pageRect.side_effect = fake_page_rect
        success, message = print_thermal_receipt({"invoice_no": "INV-1", "items": []}, printer_name="A6S")

    assert success is True
    assert mock_document.return_value.setTextWidth.call_args[0][0] == 226.77
    assert mock_document.return_value.setTextWidth.call_args[0][0] != 340


def test_generate_thermal_receipt_matches_classical_80mm_spec() -> None:
    receipt_html = generate_thermal_receipt_html({
        "invoice_no": "INV-001",
        "customer": "Walk-in",
        "date": "01-AUG-2026 09:00 AM",
        "shop_info": {
            "business_name": "Test Business",
            "branch_location": "LALAMUSA BRANCH",
            "shop_address": "MAIN BAZAR",
            "contact": "0300-1234567",
            "receipt_footer_notes": "THANK YOU FOR SHOPPING WITH US",
        },
        "items": [
            {"name": "Premium Notebook", "qty": 2, "price": 150.0, "total": 300.0},
            {"name": "Marker Pen", "qty": 1, "price": 120.0, "total": 120.0},
        ],
        "gross": 420.0,
        "discount": 0.0,
        "net": 420.0,
        "paid_amount": 500.0,
        "cash_paid": 500.0,
        "change_due": 80.0,
        "credit_amount": 0.0,
    })

    assert "Courier New" in receipt_html
    assert "font-weight: bold" in receipt_html
    assert "@page" in receipt_html and "margin: 0;" in receipt_html
    assert "BILL TOTAL" in receipt_html.upper()
    assert "TENDERED" in receipt_html.upper()
    assert "BALANCE" in receipt_html.upper()
    assert "THANK YOU FOR SHOPPING WITH US" in receipt_html.upper()
    assert "ITEM" in receipt_html.upper()
    assert "QTY" in receipt_html.upper()
    assert "PRICE" in receipt_html.upper()
    assert "PKR" in receipt_html.upper()
    assert "sub-total" not in receipt_html.lower()
    assert "discount" not in receipt_html.lower()
    assert "vat" not in receipt_html.lower()
