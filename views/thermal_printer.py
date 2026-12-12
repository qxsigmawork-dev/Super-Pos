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
from typing import Any, Optional

from utils.db_path_resolver import get_resource_path
from utils.payment_breakdown import resolve_payment_breakdown
from services.print_service import print_thermal_receipt as _print_html_to_windows_spooler
from database.db_manager import get_shop_metadata
from utils.quantity_units import format_quantity, normalize_unit

from PySide6.QtPrintSupport import QPrinterInfo


def _safe_shop_info(sale_data: dict[str, Any]) -> dict[str, str]:
    """Extract the shop_info block from sale_data with safe empty-string fallbacks.

    This keeps the receipt free of stale hardcoded shop text: every field is
    read from the dynamic shop metadata (System Settings -> Shop Metadata &
    Terms) supplied by the caller, falling back to "" if missing or None.
    """
    shop_info = sale_data.get("shop_info") or {}
    if not isinstance(shop_info, dict):
        shop_info = {}
    metadata = get_shop_metadata()
    return {
        "shop_name": str(shop_info.get("shop_name") or shop_info.get("brand_name") or shop_info.get("business_name") or metadata.get("shop_name") or "Business Name"),
        "branch_location": str(shop_info.get("branch_location") or metadata.get("branch_location") or ""),
        "shop_address": str(shop_info.get("shop_address") or shop_info.get("address") or metadata.get("shop_address") or ""),
        "shop_phone": str(shop_info.get("shop_phone") or shop_info.get("phone") or shop_info.get("contact") or metadata.get("shop_phone") or ""),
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

    legacy_key = f"{printer_type}_printer_name"
    key = f"{printer_type}_printer"
    configured = str(
        settings.get(key)
        or settings.get(legacy_key)
        or fallback
        or defaults.get(key, "")
    ).strip()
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
            "unit": normalize_unit(item.get("unit")),
            "price": effective_price,
            "total": item_total,
            "discount_percent": 0.0,
        }

    discount_percent = _safe_float(item.get("discount_percent", item.get("disc_pct", 0.0)))
    # RATE-DRIVEN MATH: unit_price is already effective, discount_percent is visual-only
    # If total (frozen snapshot) exists, use it; otherwise calculate as unit_price * quantity
    item_total = _safe_float(item.get("total", quantity * retail_price))
    return {
        "name": item.get("name", "Unknown Item"),
        "qty": quantity,
        "unit": normalize_unit(item.get("unit")),
        "price": retail_price,
        "total": item_total,
        "discount_percent": discount_percent,
    }


def generate_thermal_receipt_html(sale_data: dict[str, Any]) -> str:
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
    shop = _safe_shop_info(sale_data)
    shop_name = html.escape(shop["shop_name"] or "Business Name")
    shop_branch = html.escape(shop["branch_location"] or "")
    shop_address = html.escape(shop["shop_address"] or "")
    shop_contact = html.escape(shop["shop_phone"] or "")
    receipt_header = html.escape(shop["receipt_header_notes"] or "")
    receipt_footer = html.escape(shop["receipt_footer_notes"] or "")

    invoice_no = html.escape(str(sale_data.get("invoice_no", "N/A")))
    customer_name = html.escape(
        str(sale_data.get("customer", sale_data.get("customer_name", "Walk-in Customer")) or "Walk-in Customer")
    )
    date_str = str(sale_data.get("date") or datetime.now().strftime("%d-%b-%Y %I:%M %p"))

    items = sale_data.get("items", []) or []
    discount = _safe_float(
        sale_data.get("discount", sale_data.get("cart_discount", sale_data.get("discount_amount", 0.0)))
    )

    # Gross total: trust the value passed in, but recompute from items if
    # it is missing/zero so a receipt never shows Rs 0.00 by mistake.
    gross = _safe_float(sale_data.get("gross_total", 0.0))
    if gross <= 0 and items:
        gross = sum(
            _safe_float(item.get("qty", item.get("quantity", 1)))
            * _safe_float(item.get("price", item.get("unit_price", 0)))
            for item in items
        )
    if gross <= 0:
        gross = _safe_float(sale_data.get("gross", 0.0))

    # Prefer the invoice's persisted totals and legacy net alias before deriving.
    if sale_data.get("net_total") is not None:
        net = _safe_float(sale_data.get("net_total"))
    elif sale_data.get("net") is not None:
        net = _safe_float(sale_data.get("net"))
    elif discount > 0:
        net = max(0.0, gross - discount)
    else:
        net = gross

    payment_summary = resolve_payment_breakdown(
        net,
        sale_data.get("paid_amount"),
        sale_data.get("credit_amount"),
    )
    paid_amount = _safe_float(payment_summary.get("paid_amount", 0.0))
    credit_amount = _safe_float(payment_summary.get("credit_amount", 0.0))
    payment_status = str(payment_summary.get("payment_status", "FULL CASH"))
    today_remaining = max(0.0, gross - paid_amount)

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
            <td style="width:45%; text-align:left; border-right:1px solid #000000; padding:2px 2px; font-weight:600; word-wrap: break-word; overflow-wrap: anywhere; white-space: normal;">{item_name}</td>
            <td style="width:12%; text-align:center; border-right:1px solid #000000; padding:2px 2px; font-weight:600;">{html.escape(format_quantity(qty, normalized_item.get("unit")))}</td>
            <td style="width:21%; text-align:right; border-right:1px solid #000000; padding:2px 3px 2px 2px; font-weight:600;">{price:,.2f}</td>
            <td style="width:22%; text-align:right; padding:2px 3px 2px 2px; font-weight:600;">{item_total:,.2f}</td>
        </tr>
"""
    else:
        items_html = """        <tr>
            <td colspan="4" style="text-align:center; padding:6px; color:#555; font-weight:bold;">NO ITEMS</td>
        </tr>
"""

    # ========== 3. BUILD COMPLETE THERMAL RECEIPT HTML ==========
    header_line = "\n".join(
        part for part in [
            shop_name,
            shop_branch,
            shop_address,
            shop_contact,
            receipt_header,
        ] if part
    )

    footer_text = receipt_footer or "THANK YOU FOR SHOPPING WITH US"
    
    # Calculate total items count and total quantity
    total_items = len(items) if items else 0
    quantity_totals: dict[str, float] = {}
    for item in items:
        unit = normalize_unit(item.get("unit"))
        quantity_totals[unit] = quantity_totals.get(unit, 0.0) + _safe_float(
            item.get("qty", item.get("quantity", 1))
        )
    quantity_summary = ", ".join(
        format_quantity(quantity, unit) for unit, quantity in sorted(quantity_totals.items())
    ) or "0 pcs"
    
    # Build conditional discount row
    discount_row = ""
    if discount > 0.01:
        discount_row = f'        <tr class="summary-row" style="font-size:11px; font-weight:bold;"><td style="text-align:left;">DISCOUNT</td><td style="text-align:right;">Rs. {discount:,.2f}</td></tr>\n'
    
    paid_row = f'''        <tr style="font-size:11px; font-weight:bold;">
            <td style="text-align:left;">PAID AMOUNT</td>
            <td style="text-align:right;">Rs. {paid_amount:,.2f}</td>
        </tr>
'''

    # Build conditional khata rows (only for credit customers)
    khata_rows = ""
    if credit_amount > 0.01:
        previous_khata = _safe_float(
            sale_data.get("prev_khata", sale_data.get("previous_khata", sale_data.get("previous_khata_balance", 0.0)))
        )
        total_khata_due = previous_khata + today_remaining
        khata_rows = f"""        <tr style="font-size:11px; font-weight:bold; border-top:1px solid #000000;">
            <td style="text-align:left;">PREV KHATA</td>
            <td style="text-align:right;">Rs. {previous_khata:,.2f}</td>
        </tr>
        <tr style="font-size:14px; border-bottom:1px solid #000000; font-weight:900;">
            <td style="text-align:left;">TOTAL KHATA DUE</td>
            <td style="text-align:right;">Rs. {total_khata_due:,.2f}</td>
        </tr>
"""

    html_content = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <style>
        @page {{
            size: 80mm auto;
            margin: 0;
        }}
        html, body {{
            margin: 0;
            padding: 0;
            width: 90%;
            box-sizing: border-box;
            background: #fff;
            color: #000000;
            font-family: 'Consolas', 'Courier New', 'Arial', sans-serif;
            font-weight: 900;
            letter-spacing: 0.02em;
        }}
        body {{
            margin-left: 0;
            margin-right: 0;
            line-height: 1.3;
            font-size: 11px;
            padding: 0;
            padding-right: 10px;
            padding-left: 0;
        }}
        .receipt-container {{
            display: block;
            width: 100%;
            min-width: 100%;
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }}
        table {{
            width: 100%;
            max-width: 100%;
            border-collapse: collapse;
            table-layout: fixed;
            border: 1.5px solid #000000;
        }}
        th, td {{
            font-family: 'Consolas', 'Courier New', 'Arial', sans-serif;
            font-weight: 900;
            color: #000000;
            padding: 1px 0;
            vertical-align: top;
            box-sizing: border-box;
        }}
        .header-block {{
            text-align: center;
            margin: 0 0 2px 0;
            width: 100%;
            max-width: 100%;
        }}
        .shop-name {{
            font-size: 20px;
            font-weight: bold;
            text-align: center;
            word-wrap: break-word;
            overflow-wrap: anywhere;
            white-space: normal;
            line-height: 1.2;
            text-transform: uppercase;
        }}
        .meta-line {{
            font-size: 11px;
            font-weight: bold;
            word-wrap: break-word;
            white-space: normal;
        }}
        .items-box {{
            border: 1.5px solid #000000;
            border-collapse: collapse;
            width: 100%;
            max-width: 100%;
            table-layout: fixed;
            margin-top: 4px;
            -webkit-print-color-adjust: exact;
            print-color-adjust: exact;
        }}
        .items-box th {{
            background: #000000 !important;
            background-color: #000000 !important;
            color: #FFFFFF !important;
            font-size: 11.5px;
            font-family: 'Consolas', 'Courier New', 'Arial', sans-serif;
            font-weight: 600;
            text-transform: uppercase;
            border-right: 1px solid #000000;
            border-bottom: 2px solid #000000;
            padding: 3px 2px;
            text-align: center;
            white-space: nowrap;
        }}
        .items-box td {{
            font-size: 11.5px;
            font-family: 'Consolas', 'Courier New', 'Arial', sans-serif;
            font-weight: 600;
            border-right: 1px solid #000000;
            border-bottom: 1px solid #000000;
            padding: 2px 2px;
            white-space: normal;
        }}
        .label {{
            font-size: 11px;
            font-weight: bold;
        }}
        .value {{
            font-size: 11px;
            text-align: right;
            font-weight: bold;
        }}
        .totals {{
            width: 100%;
            max-width: 100%;
            table-layout: fixed;
            border-collapse: collapse;
            margin-top: 2px;
            font-weight: 900;
        }}
        .totals td {{
            padding: 1px 2px;
            white-space: nowrap;
            font-size: 11px;
            font-weight: bold;
        }}
        .totals td:first-child {{
            text-align: left;
            width: 58%;
        }}
        .totals td:last-child {{
            text-align: right;
            width: 42%;
        }}
        .summary-row {{
            font-size: 11px;
        }}
        .net-total {{
            border-top: 2px solid #000000;
            border-bottom: 2px solid #000000;
            font-size: 14px;
            text-transform: uppercase;
            padding: 3px 0;
            font-weight: 900;
        }}
        .footer-message {{
            text-align: center;
            margin-top: 3px;
            font-size: 11px;
            text-transform: uppercase;
            font-weight: bold;
        }}
    </style>
</head>
<body>
    <div class="receipt-container">
    <div class="header-block">
        <div class="shop-name">{shop_name}</div>
        {f'<div class="meta-line">{shop_branch}</div>' if shop_branch else ''}
        {f'<div class="meta-line">{shop_address}</div>' if shop_address else ''}
        {f'<div class="meta-line">TEL: {shop_contact}</div>' if shop_contact else ''}
        <div class="meta-line">INVOICE #: {invoice_no}</div>
        <div class="meta-line"><span style="border:1px solid #000000;">CUSTOMER: {customer_name}</span></div>
        <div class="meta-line">DATE: {html.escape(date_str)}</div>
    </div>

    <table class="items-box" cellspacing="0" cellpadding="0">
        <thead>
            <tr>
                <th style="width: 45%; text-align:left;">ITEM</th>
                <th style="width: 12%; text-align:center;">QTY / UNIT</th>
                <th style="width: 21%; text-align:right;">RATE</th>
                <th style="width: 22%; text-align:right;">TOTAL</th>
            </tr>
        </thead>
        <tbody>
            {items_html if items_html else '<tr><td colspan="4" style="text-align:center; padding:4px 0; font-weight:bold;">NO ITEMS</td></tr>'}
        </tbody>
    </table>

    <table class="totals" cellspacing="0" cellpadding="0">
        <tr class="summary-row">
            <td colspan="2" style="text-align:left;">TOTAL ITEMS: {total_items} | QTY: {html.escape(quantity_summary)}</td>
        </tr>
        <tr class="summary-row">
            <td style="text-align:left;">GROSS TOTAL</td>
            <td style="text-align:right;">Rs. {gross:,.2f}</td>
        </tr>
{paid_row}        <tr class="net-total">
            <td style="text-align:left;">TODAY'S REMAINING</td>
            <td style="text-align:right;">Rs. {today_remaining:,.2f}</td>
        </tr>
{khata_rows}{discount_row}    </table>

    <div class="footer-message">{footer_text.upper()}</div>
    <div style="text-align: center; font-size: 11px; font-weight: bold; margin-top: 10px; border-top: 1px dashed black; padding-top: 5px;">POWERED BY ITALO DIGITAL</div>
    </div>
</body>
</html>
"""

    return html_content


def print_thermal_receipt(
    sale_data: dict[str, Any],
    printer_name: str = "POSBANK",
    show_dialog: bool = False
) -> tuple[bool, str]:
    """
    Print a thermal receipt to the specified thermal printer.

    Thermal printers operate at standard 203 DPI screen resolution, not high-resolution
    print drivers. This function uses QPainter to render the document directly to the
    printer, with proper error handling for Windows spooler issues.

    Args:
        sale_data: Dictionary containing sale details
        printer_name: Name of the thermal printer (default: "POSBANK")
        show_dialog: Show printer selection dialog (default: False)

    Returns:
        Tuple of (success: bool, message: str)
    """
    selected_printer_name = (printer_name or "").strip()
    html_content = generate_thermal_receipt_html(sale_data)
    return _print_html_to_windows_spooler(html_content, selected_printer_name)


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
