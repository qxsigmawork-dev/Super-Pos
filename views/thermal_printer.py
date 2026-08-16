"""
Thermal Receipt Printer for 80mm Thermal Paper (SuperPOS).

This module generates and prints thermal receipts formatted for standard 80mm
thermal paper rolls. It handles dynamic calculation of totals, proper margin
configuration, and clean HTML/CSS structure for thermal printing.
"""
import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Optional


DEFAULT_THERMAL_LAYOUT_SETTINGS: dict[str, float] = {
    "thermal_paper_width_mm": 80.0,
    "thermal_content_width_mm": 76.0,
    "thermal_left_margin_mm": 0.0,
    "thermal_right_margin_mm": 0.0,
    "thermal_font_size_pt": 9.0,
    "thermal_line_height": 1.15,
}


def _coerce_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def normalize_thermal_layout_settings(settings: Mapping[str, Any] | None = None) -> dict[str, float]:
    """Return safe physical layout values shared by preview, HTML, and printing.

    Values are millimetres/typographic points, never screen pixels.  In
    particular, the content is deliberately left-aligned: a thermal driver may
    have a printable area smaller than the roll, but the application must not
    introduce a second, accidental centering offset.
    """
    source = dict(settings or {})
    raw_paper_width = source.get("thermal_paper_width_mm")
    if raw_paper_width is None or raw_paper_width == "":
        paper_size = str(source.get("thermal_paper_size") or "80mm").lower()
        paper_width = 58.0 if "58" in paper_size else 80.0
    else:
        paper_width = _coerce_float(raw_paper_width, 80.0)
    if paper_width <= 0:
        paper_width = 80.0
    paper_width = min(max(paper_width, 40.0), 120.0)

    left = min(max(_coerce_float(source.get("thermal_left_margin_mm"), 0.0), 0.0), paper_width)
    right = min(max(_coerce_float(source.get("thermal_right_margin_mm"), 0.0), 0.0), paper_width - left)
    available_width = max(1.0, paper_width - left - right)
    default_content_width = min(76.0, available_width)
    content_width = _coerce_float(source.get("thermal_content_width_mm"), default_content_width)
    content_width = min(max(content_width, 1.0), available_width)

    return {
        "thermal_paper_width_mm": paper_width,
        "thermal_content_width_mm": content_width,
        "thermal_left_margin_mm": left,
        "thermal_right_margin_mm": right,
        "thermal_font_size_pt": min(max(_coerce_float(source.get("thermal_font_size_pt"), 9.0), 5.0), 18.0),
        "thermal_line_height": min(max(_coerce_float(source.get("thermal_line_height"), 1.15), 0.8), 2.0),
    }


def load_thermal_layout_settings() -> dict[str, float]:
    """Load receipt geometry from config.json without failing printing."""
    config_path = Path(get_resource_path("config.json"))
    loaded: dict[str, Any] = {}
    try:
        if config_path.exists():
            with config_path.open("r", encoding="utf-8") as stream:
                value = json.load(stream)
                if isinstance(value, dict):
                    loaded = value
    except (OSError, TypeError, ValueError):
        pass
    return normalize_thermal_layout_settings(loaded)


def save_thermal_layout_settings(settings: Mapping[str, Any]) -> dict[str, float]:
    """Persist validated receipt geometry while preserving other config keys."""
    config_path = Path(get_resource_path("config.json"))
    normalized = normalize_thermal_layout_settings(settings)
    loaded: dict[str, Any] = {}
    try:
        if config_path.exists():
            with config_path.open("r", encoding="utf-8") as stream:
                value = json.load(stream)
                if isinstance(value, dict):
                    loaded = value
    except (OSError, TypeError, ValueError):
        loaded = {}

    loaded.update(normalized)
    loaded["thermal_paper_size"] = "58mm" if normalized["thermal_paper_width_mm"] < 69 else "80mm"
    try:
        config_path.write_text(json.dumps(loaded, indent=4), encoding="utf-8")
    except OSError:
        # Printing should still work if a packaged/read-only config is used.
        pass
    return normalized


from utils.db_path_resolver import get_resource_path
from utils.payment_breakdown import resolve_payment_breakdown

try:
    from PySide6.QtPrintSupport import QPrinter, QPrinterInfo
    from PySide6.QtGui import QTextDocument, QPageSize, QPageLayout
    from PySide6.QtCore import QSizeF, QMarginsF
except ImportError:
    from PyQt6.QtPrintSupport import QPrinter, QPrinterInfo
    from PyQt6.QtGui import QTextDocument, QPageSize, QPageLayout
    from PyQt6.QtCore import QSizeF, QMarginsF


def _safe_shop_info(sale_data: dict[str, Any]) -> dict[str, str]:
    """Extract the shop_info block from sale_data with safe empty-string fallbacks.

    This keeps the receipt free of stale hardcoded shop text: every field is
    read from the dynamic shop metadata (System Settings -> Shop Metadata &
    Terms) supplied by the caller, falling back to "" if missing or None.
    """
    shop_info = sale_data.get("shop_info") or {}
    if not isinstance(shop_info, dict):
        shop_info = {}
    return {
        "business_name": str(shop_info.get("business_name") or ""),
        "branch_location": str(shop_info.get("branch_location") or ""),
        "shop_address": str(shop_info.get("shop_address") or ""),
        "contact": str(shop_info.get("contact") or ""),
        "receipt_header_notes": str(shop_info.get("receipt_header_notes") or ""),
        "receipt_footer_notes": str(shop_info.get("receipt_footer_notes") or ""),
    }



def _safe_float(value: Any, default: float = 0.0) -> float:
    """Convert a value to float, tolerating None/blank/garbage input."""
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _get_active_printer_names() -> list[str]:
    """Return printer names that are currently available and not marked offline."""
    names: list[str] = []
    try:
        for printer_info in QPrinterInfo.availablePrinters():
            name = (printer_info.printerName() or "").strip()
            if not name:
                continue
            state_value = getattr(printer_info, "state", None)
            if callable(state_value):
                state = state_value()
            else:
                state = state_value
            if state is not None:
                normalized = str(state).lower()
                if "offline" in normalized or "error" in normalized or "not available" in normalized:
                    continue
            names.append(name)
    except Exception:
        names = [name for name in QPrinterInfo.availablePrinterNames() if name]
    return names


def _resolve_printer_name(printer_type: str, fallback: str = "") -> str:
    """Return the configured printer name for thermal or A5 output.

    The actual UI stores these names in config.json, and the print code must use
    that configured value rather than a hard-coded name that can point at the
    wrong printer (for example, sending thermal documents to the default A5
    printer when the selected thermal printer is offline or absent).
    """
    config_path = Path(get_resource_path("config.json"))
    defaults = {
        "thermal_printer": "A6S",
        "a5_printer": "HP LaserJet 1018",
    }

    settings: dict[str, Any] = {}
    try:
        if config_path.exists():
            with config_path.open("r", encoding="utf-8") as stream:
                loaded = json.load(stream)
                if isinstance(loaded, dict):
                    settings = loaded
    except (OSError, TypeError, ValueError):
        settings = {}

    merged = {**defaults, **settings}
    legacy_key = f"{printer_type}_printer_name"
    key = f"{printer_type}_printer"
    configured = str(merged.get(key) or merged.get(legacy_key) or fallback or defaults.get(key, "")).strip()
    if configured:
        return configured
    return fallback or defaults.get(key, "")


def _resolve_receipt_item(item: dict[str, Any]) -> dict[str, Any]:
    """Normalize receipt line-item pricing for category-specific rules."""
    category = str(item.get("category") or "").strip().lower()
    quantity = _safe_float(item.get("qty", item.get("quantity", 1)), 1.0)
    retail_price = _safe_float(item.get("price", item.get("unit_price", 0.0)))
    wholesale_price = _safe_float(item.get("wholesale_price", item.get("wholesale", 0.0)))

    if category == "stationery":
        effective_price = wholesale_price if wholesale_price > 0 else retail_price
        item_total = quantity * effective_price
        return {
            "name": item.get("name", "Unknown Item"),
            "qty": quantity,
            "price": effective_price,
            "total": item_total,
            "discount_percent": 0.0,
        }

    discount_percent = _safe_float(item.get("discount_percent", item.get("disc_pct", 0.0)))
    item_total = _safe_float(item.get("total", quantity * retail_price * (1 - discount_percent / 100)))
    return {
        "name": item.get("name", "Unknown Item"),
        "qty": quantity,
        "price": retail_price,
        "total": item_total,
        "discount_percent": discount_percent,
    }


def generate_thermal_receipt_html(
    sale_data: dict[str, Any],
    layout_settings: Mapping[str, Any] | None = None,
) -> str:
    """
    Generate a clean, 80mm-width thermal receipt HTML document.

    Args:
        sale_data: Dictionary containing sale details:
            - invoice_no: Invoice number
            - customer / customer_name: Customer name
            - date: Pre-formatted date/time string (optional)
            - items: List of item dicts, each with 'name', 'qty' (or
              'quantity'), 'price' and 'total'
            - gross: Total before discount (falls back to gross_total)
            - discount: Discount amount
            - net: Final total after discount (falls back to net_total)

    Returns:
        Formatted HTML string ready for thermal printing.
    """

    # ========== 1. EXTRACT SHOP INFO AND CALCULATE TOTALS ==========
    layout = normalize_thermal_layout_settings(layout_settings or load_thermal_layout_settings())
    paper_width_mm = layout["thermal_paper_width_mm"]
    content_width_mm = layout["thermal_content_width_mm"]
    left_margin_mm = layout["thermal_left_margin_mm"]
    right_margin_mm = layout["thermal_right_margin_mm"]
    font_size_pt = layout["thermal_font_size_pt"]
    line_height = layout["thermal_line_height"]

    shop = _safe_shop_info(sale_data)
    shop_name = html.escape(shop["business_name"] or "")
    shop_branch = html.escape(shop["branch_location"] or "")
    shop_address = html.escape(shop["shop_address"] or "")
    shop_contact = html.escape(shop["contact"] or "")
    receipt_header = html.escape(shop["receipt_header_notes"] or "")
    receipt_footer = html.escape(shop["receipt_footer_notes"] or "")

    invoice_no = html.escape(str(sale_data.get("invoice_no", "N/A")))
    customer_name = html.escape(
        str(sale_data.get("customer", sale_data.get("customer_name", "Walk-in Customer")) or "Walk-in Customer")
    )
    date_str = str(sale_data.get("date") or datetime.now().strftime("%d-%b-%Y %I:%M %p"))

    items = sale_data.get("items", []) or []
    discount = _safe_float(sale_data.get("discount", 0.0))

    # Gross total: trust the value passed in, but recompute from items if
    # it is missing/zero so a receipt never shows Rs 0.00 by mistake.
    gross = _safe_float(sale_data.get("gross", sale_data.get("gross_total", 0.0)))
    if gross <= 0 and items:
        gross = sum(
            _safe_float(item.get("qty", item.get("quantity", 1))) * _safe_float(item.get("price", 0))
            for item in items
        )

    net = _safe_float(sale_data.get("net", sale_data.get("net_total", 0.0)))
    if net <= 0:
        net = gross - discount

    payment_summary = resolve_payment_breakdown(
        net,
        sale_data.get("paid_amount"),
        sale_data.get("credit_amount"),
    )
    paid_amount = _safe_float(payment_summary.get("paid_amount", 0.0))
    credit_amount = _safe_float(payment_summary.get("credit_amount", 0.0))
    payment_status = str(payment_summary.get("payment_status", "FULL CASH"))

    # ========== 2. BUILD ITEMS TABLE HTML ==========
    items_html = ""
    if items:
        for item in items:
            normalized_item = _resolve_receipt_item(item)
            item_name = html.escape(str(normalized_item.get("name", "Unknown Item"))).upper()
            qty = _safe_float(normalized_item.get("qty", 1), 1)
            price = _safe_float(normalized_item.get("price", 0.0))
            item_total = _safe_float(normalized_item.get("total", qty * price))

            items_html += f"""        <tr>
            <td style="width:38%; text-align:left; border-right:1px solid #000; padding:3px 2px; font-weight:bold; word-break: break-all; overflow-wrap: anywhere; white-space: normal;">{item_name}</td>
            <td style="width:14%; text-align:center; border-right:1px solid #000; padding:3px 2px; font-weight:bold;">{qty:g}</td>
            <td style="width:24%; text-align:right; border-right:1px solid #000; padding:3px 2px; font-weight:bold;">{price:,.2f}</td>
            <td style="width:24%; text-align:right; padding:3px 2px; font-weight:bold;">{item_total:,.2f}</td>
        </tr>
"""
    else:
        items_html = """        <tr>
            <td colspan="4" style="text-align:center; padding:6px; color:#555; font-weight:bold;">NO ITEMS</td>
        </tr>
"""

    # ========== 3. BUILD COMPLETE THERMAL RECEIPT HTML ==========
    footer_text = receipt_footer or "THANK YOU FOR SHOPPING WITH US"
    tendered_value = max(paid_amount, 0.0)
    balance_value = max((net - tendered_value), 0.0)
    receipt_header_html = html.escape(receipt_header).replace("\n", "<br>")
    footer_html = html.escape(footer_text).replace("\n", "<br>")

    html_content = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <style>
        @page {{
            size: {paper_width_mm:g}mm auto;
            margin: 0;
        }}
        html, body {{
            margin: 0;
            padding: 0;
            width: {paper_width_mm:g}mm;
            box-sizing: border-box;
            background: #fff;
            color: #000;
            font-family: 'Courier New', monospace;
            font-weight: bold;
            letter-spacing: 0.01em;
        }}
        body {{
            line-height: {line_height:g};
            font-size: {font_size_pt:g}pt;
        }}
        /* Physical calibration: the default 76mm content is left aligned.
           The old centered `margin: 0 auto` and `padding: 0 1mm` layout is intentionally gone. */
        .receipt-content {{
            width: {content_width_mm:g}mm;
            margin-left: {left_margin_mm:g}mm;
            margin-right: {right_margin_mm:g}mm;
            box-sizing: border-box;
            overflow: hidden;
        }}
        table {{
            width: 100%;
            border-collapse: collapse;
            table-layout: fixed;
        }}
        th, td {{
            font-family: 'Courier New', monospace;
            font-weight: bold;
            color: #000;
            padding: 1px 0;
            vertical-align: top;
            font-size: {font_size_pt:g}pt;
        }}
        .header-block {{
            text-align: center;
            width: 100%;
            margin: 0 0 2px 0;
        }}
        .shop-name {{
            font-size: {font_size_pt + 3:g}pt;
            font-weight: bold;
            text-transform: uppercase;
            letter-spacing: 0.04em;
        }}
        .meta-line {{
            font-size: {max(font_size_pt - 1, 6):g}pt;
            font-weight: bold;
        }}
        .items-box {{
            border: 1.2px solid #000;
            border-collapse: collapse;
            width: 100%;
            table-layout: fixed;
            margin-top: 3px;
        }}
        .items-box th {{
            background: #000;
            color: #fff;
            font-size: {font_size_pt:g}pt;
            font-family: 'Courier New', monospace;
            font-weight: bold;
            text-transform: uppercase;
            border-right: 1px solid #000;
            border-bottom: 1.2px solid #000;
            padding: 2px 1px;
            text-align: center;
            white-space: nowrap;
        }}
        .items-box td {{
            font-size: {font_size_pt:g}pt;
            font-family: 'Courier New', monospace;
            font-weight: bold;
            border-right: 1px solid #000;
            border-bottom: 1px solid #000;
            padding: 2px 1px;
            white-space: nowrap;
        }}
        .label {{
            font-size: {font_size_pt:g}pt;
            font-weight: bold;
        }}
        .value {{
            font-size: {font_size_pt:g}pt;
            text-align: right;
            font-weight: bold;
        }}
        .totals {{
            width: 100%;
            font-size: {font_size_pt:g}pt;
            margin-top: 3px;
            font-weight: bold;
        }}
        .totals td {{
            padding: 1px 0;
            text-align: right;
            white-space: nowrap;
        }}
        .totals td:first-child {{
            text-align: left;
        }}
        .grand {{
            border-top: 2px solid #000;
            border-bottom: 2px solid #000;
            font-size: {font_size_pt:g}pt;
            text-transform: uppercase;
            padding-top: 2px;
            padding-bottom: 2px;
            font-weight: bold;
        }}
        .footer-message {{
            text-align: center;
            margin-top: 3px;
            font-size: {font_size_pt:g}pt;
            text-transform: uppercase;
            font-weight: bold;
        }}
    </style>
</head>
<body>
<div class="receipt-content">
    <div class="header-block">
        <div class="shop-name">{shop_name}</div>
        {f'<div class="meta-line">{shop_branch}</div>' if shop_branch else ''}
        {f'<div class="meta-line">{shop_address}</div>' if shop_address else ''}
        {f'<div class="meta-line">TEL: {shop_contact}</div>' if shop_contact else ''}
        <div class="meta-line">INVOICE #: {invoice_no}</div>
        <div class="meta-line">CUSTOMER: {customer_name}</div>
        <div class="meta-line">DATE: {html.escape(date_str)}</div>
        {f'<div class="meta-line">{receipt_header_html}</div>' if receipt_header_html else ''}
    </div>

    <table class="items-box" cellspacing="0" cellpadding="0">
        <thead>
            <tr>
                <th style="width: 38%; text-align:left;">ITEM</th>
                <th style="width: 14%; text-align:center;">QTY</th>
                <th style="width: 24%; text-align:right;">PRICE</th>
                <th style="width: 24%; text-align:right;">PKR</th>
            </tr>
        </thead>
        <tbody>
            {items_html if items_html else '<tr><td colspan="4" style="text-align:center; padding:4px 0; font-weight:bold;">NO ITEMS</td></tr>'}
        </tbody>
    </table>

    <table class="totals" cellspacing="0" cellpadding="0">
        <tr>
            <td style="text-align:left;">TENDERED</td>
            <td style="text-align:right;">Rs. {tendered_value:,.2f}</td>
        </tr>
        <tr>
            <td style="text-align:left;">BALANCE</td>
            <td style="text-align:right;">Rs. {balance_value:,.2f}</td>
        </tr>
        <tr class="grand">
            <td style="text-align:left;">BILL TOTAL</td>
            <td style="text-align:right;">Rs. {net:,.2f}</td>
        </tr>
    </table>

    <div class="footer-message">{footer_html.upper()}</div>
</div>
</body>
</html>
"""

    return html_content


def _printer_page_size_points(printer: QPrinter, fallback_width_mm: float, fallback_height_mm: float) -> QSizeF:
    """Return the printer's full-page geometry in the same units QTextDocument uses.

    QPainter/QTextDocument coordinates are points, not thermal-printer dots. Using
    a fixed value such as 270 here makes an 80mm roll render as a narrow column on
    drivers whose device resolution is higher than the screen resolution.
    """
    fallback = QSizeF(
        fallback_width_mm * 72.0 / 25.4,
        fallback_height_mm * 72.0 / 25.4,
    )
    try:
        page_rect = printer.pageRect(QPrinter.Unit.Point)
        width = float(page_rect.width())
        height = float(page_rect.height())
        # A valid 80mm page is roughly 227 points wide. Reject a mock/invalid
        # driver geometry rather than accidentally setting a one-point document.
        if width >= 200.0 and height > 0.0:
            return QSizeF(width, height)
    except (AttributeError, TypeError, ValueError):
        pass
    return fallback


def print_thermal_receipt(
    sale_data: dict[str, Any],
    printer_name: str = "",
    show_dialog: bool = False
) -> tuple[bool, str]:
    """
    Print a thermal receipt to the specified thermal printer.

    Args:
        sale_data: Dictionary containing sale details
        printer_name: Name of the thermal printer. If blank, use the configured thermal printer.
        show_dialog: Show printer selection dialog (default: False)

    Returns:
        Tuple of (success: bool, message: str)
    """
    try:
        saved_printer_name = ((printer_name or "").strip() or _resolve_printer_name("thermal")).strip()
        selected_thermal_printer_name = saved_printer_name

        target_printer_info = None
        for p_info in QPrinterInfo.availablePrinters():
            candidate_name = (p_info.printerName() or "").strip()
            if candidate_name and candidate_name.lower() == saved_printer_name.lower():
                target_printer_info = p_info
                selected_thermal_printer_name = candidate_name
                break

        if target_printer_info is None:
            active_printer_names = {name.strip().lower() for name in _get_active_printer_names()}
            if saved_printer_name.lower() not in active_printer_names:
                alternate_name = next(
                    (name for name in _get_active_printer_names() if name.lower() == saved_printer_name.lower()),
                    "",
                )
                if alternate_name:
                    selected_thermal_printer_name = alternate_name

        # Generate HTML using the exact same physical settings as the preview.
        layout = load_thermal_layout_settings()
        html_content = generate_thermal_receipt_html(sale_data, layout)

        # Route the document to the thermal printer at its native resolution.
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)

        # Route explicitly to the configured thermal printer hardware when available.
        if selected_thermal_printer_name:
            printer.setPrinterName(selected_thermal_printer_name)

        # Keep the page/document width in physical millimetres converted to
        # typographic points. Do not use a driver-reported pixel width here: on
        # some thermal drivers that width is only the inset printable rectangle,
        # which was the source of the large left offset and narrow output.
        page_width_mm = layout["thermal_paper_width_mm"]
        page_height_mm = 1000.0

        page_size = QPageSize(QSizeF(page_width_mm, page_height_mm), QPageSize.Unit.Millimeter)
        page_layout = QPageLayout(
            page_size,
            QPageLayout.Orientation.Portrait,
            QMarginsF(0, 0, 0, 0),
            QPageLayout.Unit.Millimeter,
        )
        printer.setPageLayout(page_layout)
        printer.setFullPage(True)
        printer.setPageMargins(QMarginsF(0, 0, 0, 0))
        printer.setOutputFormat(QPrinter.OutputFormat.NativeFormat)

        document = QTextDocument()
        document.setDocumentMargin(0)
        document.setHtml(html_content)
        page_size_points = QSizeF(
            page_width_mm * 72.0 / 25.4,
            page_height_mm * 72.0 / 25.4,
        )
        document.setPageSize(page_size_points)
        document.setTextWidth(page_size_points.width())
        document.print_(printer)

        return True, f"Thermal receipt printed successfully to {selected_thermal_printer_name}"

    except Exception as e:
        error_msg = f"Thermal receipt print error: {str(e)}"
        return False, error_msg


if __name__ == "__main__":
    # Test data for standalone execution
    test_sale_data = {
        "invoice_no": "SS-000123",
        "customer": "Test Customer",
        "date": "01-Aug-2026 12:00 PM",
        "items": [
            {"name": "Notebook A4 (100 Pages)", "qty": 2, "price": 150.0, "total": 300.0},
            {"name": "Ballpoint Pen (Blue) - Pack of 10", "qty": 1, "price": 75.0, "total": 75.0},
            {"name": "Ruler 12 inch Transparent", "qty": 3, "price": 25.0, "total": 75.0},
        ],
        "gross": 450.0,
        "discount": 25.0,
        "net": 425.0,
    }

    # Generate and print HTML
    generated_html = generate_thermal_receipt_html(test_sale_data)
    print("Generated HTML Preview:")
    print("=" * 80)
    print(generated_html)
    print("=" * 80)

    # Attempt to print (will fail if printer not available)
    success, message = print_thermal_receipt(test_sale_data, printer_name="POSBANK")
    print(f"\nPrint Result: {message}")
