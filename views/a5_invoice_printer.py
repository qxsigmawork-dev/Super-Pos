from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any
from utils.quantity_units import (
    format_quantity,
    format_quantity_totals,
    normalize_unit,
)

from utils.db_path_resolver import get_resource_path
from utils.payment_breakdown import resolve_payment_breakdown
from database.db_manager import get_shop_metadata

try:
    from PySide6.QtCore import QMarginsF, QSizeF, Qt
    from PySide6.QtGui import QTextDocument, QPageSize, QPageLayout
    from PySide6.QtPrintSupport import QPrinter, QPrinterInfo
except ImportError:
    try:
        from PyQt6.QtCore import QMarginsF, QSizeF, Qt
        from PyQt6.QtGui import QTextDocument, QPageSize, QPageLayout
        from PyQt6.QtPrintSupport import QPrinter, QPrinterInfo
    except ImportError:  # pragma: no cover - environment-dependent
        QMarginsF = None
        QSizeF = None
        Qt = None
        QTextDocument = None
        QPageSize = None
        QPageLayout = None
        QPrinter = None
        QPrinterInfo = None

# Dark charcoal accent used throughout the executive invoice template.
ACCENT_COLOR = "#2d3138"
BORDER = f"1px solid {ACCENT_COLOR}"

# Minimum number of body rows the products grid should visually span on the
# A5 page. If fewer real items are supplied, blank filler rows (with full
# grid borders) are appended so the table still fills the page. Filler rows
# are only added for short carts; once the cart already has enough items to
# fill (or exceed) a page, QTextDocument's automatic pagination takes over
# and additional pages are produced cleanly (see DYNAMIC SCALING below).
MIN_GRID_ROWS = 8


def _safe_shop_info_a5(invoice_data: dict[str, Any]) -> dict[str, str]:
    """Extract shop_info from invoice_data with safe empty-string fallbacks."""
    shop_info = invoice_data.get("shop_info") or {}
    if not isinstance(shop_info, dict):
        shop_info = {}
    metadata = get_shop_metadata()
    return {
        "shop_name": str(shop_info.get("shop_name") or shop_info.get("brand_name") or shop_info.get("business_name") or metadata.get("shop_name") or "Business Name"),
        "branch_location": str(shop_info.get("branch_location") or metadata.get("branch_location") or ""),
        "shop_address": str(shop_info.get("shop_address") or shop_info.get("address") or metadata.get("shop_address") or ""),
        "shop_phone": str(shop_info.get("shop_phone") or shop_info.get("phone") or shop_info.get("contact") or metadata.get("shop_phone") or ""),
        "email": str(shop_info.get("email") or shop_info.get("business_email") or ""),
        "bank_name": str(shop_info.get("bank_name") or ""),
        "account_title": str(shop_info.get("account_title") or ""),
        "account_number": str(shop_info.get("account_number") or shop_info.get("account_no") or ""),
        "receipt_header_notes": str(shop_info.get("receipt_header_notes") or ""),
        "receipt_footer_notes": str(shop_info.get("receipt_footer_notes") or ""),
    }


def _item_discount_amount(item: dict[str, Any]) -> float:
    """Resolve the per-item discount/savings amount from whichever key the
    caller populated (``disc_amount``, ``wholesale_savings`` or the raw
    ``discount``), returning 0.0 when the item carries no discount."""
    raw_value = item.get("disc_amount")
    if raw_value is None:
        raw_value = item.get("wholesale_savings")
    if raw_value is None:
        raw_value = item.get("discount")

    try:
        return float(raw_value) if raw_value is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _item_category_name(item: dict[str, Any]) -> str:
    """Return the item's category and normalize to a string for comparisons."""
    category = item.get("category")
    if category is None:
        category = item.get("item_category")
    return str(category or "").strip()


def _item_quantity(item: dict[str, Any]) -> float:
    """Resolve the item quantity, defaulting to 1 when missing or invalid."""
    for key in ("quantity", "qty"):
        value = item.get(key)
        if value is not None:
            try:
                qty = float(value)
                if qty > 0:
                    return qty
            except (TypeError, ValueError):
                continue
    return 1.0


def _receipt_item_price_and_discount(item: dict[str, Any]) -> dict[str, Any]:
    """Normalize the item price/discount values for receipt presentation.

    The displayed price is always the cart's retail baseline; the percentage and
    frozen line total are rendered exactly as stored on the invoice.
    """
    category = _item_category_name(item)
    quantity = _item_quantity(item)
    retail_price = 0.0
    try:
        retail_price = float(item.get("price", item.get("unit_price", 0.0)) or 0.0)
    except (TypeError, ValueError):
        retail_price = 0.0

    discount_percent = _item_discount_percent(item)
    raw_total = item.get("total")
    try:
        normalized_total = float(raw_total) if raw_total is not None else round(
            quantity * retail_price * (1.0 - (discount_percent / 100.0)), 2
        )
    except (TypeError, ValueError):
        normalized_total = round(quantity * retail_price * (1.0 - (discount_percent / 100.0)), 2)

    return {
        "quantity": quantity,
        "unit": normalize_unit(item.get("unit")),
        "price": retail_price,
        "discount_percent": discount_percent,
        "disc_amount": _item_discount_amount(item),
        "total": normalized_total,
    }


def _item_discount_percent(item: dict[str, Any]) -> float:
    """Resolve the per-item discount as a PERCENTAGE.

    Stationery items always show 0% discount. Otherwise, prefer an explicit
    percentage field (``discount_percent`` or ``disc_pct``) and fall back to
    amount-based calculation.
    """
    for key in ("discount_percent", "disc_pct"):
        raw_value = item.get(key)
        if raw_value is not None:
            try:
                return float(raw_value)
            except (TypeError, ValueError):
                continue

    item_discount = _item_discount_amount(item)
    if item_discount <= 0:
        return 0.0

    try:
        original_unit_price = float(item.get("price", item.get("unit_price", 0.0)) or 0.0)
    except (TypeError, ValueError):
        original_unit_price = 0.0

    if original_unit_price > 0:
        return (item_discount / original_unit_price) * 100
    return 0.0


def _item_discount_display(item: dict[str, Any]) -> str:
    """Render the per-item discount as a percentage (e.g. '10%' or
    '12.5%'), or '-' when the item carries no discount."""
    disc_pct = _item_discount_percent(item)
    if disc_pct <= 0:
        return "-"
    if disc_pct == int(disc_pct):
        return f"{disc_pct:.0f}%"
    return f"{disc_pct:.1f}%"


def _resolve_configured_printer_name(printer_type: str, fallback: str = "") -> str:
    """Return the configured printer name stored in config.json."""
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

    key = f"{printer_type}_printer"
    configured = str(settings.get(key, defaults.get(key, fallback or ""))).strip()
    if configured:
        return configured
    return fallback or defaults.get(key, "")


def print_a5_invoice(invoice_data: dict[str, Any], printer_name: str = "") -> tuple[bool, str]:
    """Render an executive-style A5 invoice (dark charcoal corporate template)
    and send it to the configured printer."""
    if QTextDocument is None or QPrinter is None or QPrinterInfo is None:
        return False, "Qt print support is not available in this environment."

    if not isinstance(invoice_data, dict):
        return False, "Invoice data must be a dictionary."

    items = invoice_data.get("items") or []
    if not isinstance(items, list):
        items = []

    # DYNAMIC WHOLESALE DISCOUNT COLUMN: the "Disc / Savings" column is rendered
    # when the sale is a wholesale transaction, any item carries a discount, or
    # a stationery item is present so it can explicitly show 0%.
    sale_type = str(invoice_data.get("sale_type") or "").strip().lower()
    has_item_discount = sale_type == "wholesale" or any(
        _item_discount_percent(item) > 0 or _item_discount_amount(item) > 0
        for item in items
    )
    grid_columns = 6 if has_item_discount else 5

    # Use dynamic shop metadata from sale_data['shop_info'] (populated by
    # SalesWindow._load_shop_info()) with safe empty-string fallbacks.
    _shop = _safe_shop_info_a5(invoice_data)
    shop_name = _shop["shop_name"] or str(invoice_data.get("shop_name") or "Business Name")
    tagline = _shop["branch_location"] or str(invoice_data.get("tagline") or "")
    shop_address = _shop["shop_address"]
    shop_contact = _shop["shop_phone"]
    shop_email = _shop["email"]
    bank_name = _shop["bank_name"]
    account_title = _shop["account_title"]
    account_number = _shop["account_number"]
    receipt_footer_notes = _shop["receipt_footer_notes"]

    invoice_no = str(invoice_data.get("invoice_no") or "N/A")
    customer_name = str(invoice_data.get("customer_name") or "Walk-in Customer")
    customer_phone = str(invoice_data.get("customer_phone") or "")
    customer_address = str(invoice_data.get("customer_address") or "")
    invoice_date = str(invoice_data.get("invoice_date") or datetime.now().strftime("%d-%b-%Y"))
    invoice_time = str(invoice_data.get("invoice_time") or datetime.now().strftime("%I:%M %p"))

    line_total_sum = sum(
        float(item.get("total", item.get("price", 0) * item.get("qty", 1)) or 0.0)
        for item in items
    )
    order_discount_amount = float(invoice_data.get("order_discount_amount", 0.0) or 0.0)
    gross_total = line_total_sum
    cart_discount = order_discount_amount
    net_total = gross_total - order_discount_amount

    payment_summary = resolve_payment_breakdown(
        net_total,
        invoice_data.get("paid_amount"),
        invoice_data.get("credit_amount"),
    )
    paid_amount = float(payment_summary.get("paid_amount") or 0.0)
    credit_amount = float(payment_summary.get("credit_amount") or 0.0)
    payment_status = str(payment_summary.get("payment_status") or "FULL CASH")

    def format_money(value: Any) -> str:
        try:
            return f"Rs. {float(value):.2f}"
        except (TypeError, ValueError):
            return "Rs. 0.00"

    # ------------------------------------------------------------------
    # Products grid header (conditional on has_item_discount)
    #
    # Wholesale / discounted sale (6 columns):
    #   No (6%) / Item Description (40%) / Qty (9%) / Price (15%) /
    #   Disc / Savings (13%) / Total (17%)
    # Plain retail sale, no discounts (5 columns):
    #   No (7%) / Item Description (50%) / Qty (10%) / Price (16.5%) /
    #   Total (16.5%)
    # ------------------------------------------------------------------
    if has_item_discount:
        header_cells = (
            f'<td width="6%" style="border:{BORDER}; padding:6px; text-align:center;">No</td>'
            f'<td width="40%" style="border:{BORDER}; padding:6px; text-align:left;">Item Description</td>'
            f'<td width="9%" style="border:{BORDER}; padding:6px; text-align:center;">Qty / Unit</td>'
            f'<td width="15%" style="border:{BORDER}; padding:6px; text-align:right;">Unit Rate</td>'
            f'<td width="13%" style="border:{BORDER}; padding:6px; text-align:right;">Disc (%)</td>'
            f'<td width="17%" style="border:{BORDER}; padding:6px; text-align:right;">Total</td>'
        )
    else:
        header_cells = (
            f'<td width="7%" style="border:{BORDER}; padding:6px; text-align:center;">No</td>'
            f'<td width="50%" style="border:{BORDER}; padding:6px; text-align:left;">Item Description</td>'
            f'<td width="10%" style="border:{BORDER}; padding:6px; text-align:center;">Qty / Unit</td>'
            f'<td width="16.5%" style="border:{BORDER}; padding:6px; text-align:right;">Unit Rate</td>'
            f'<td width="16.5%" style="border:{BORDER}; padding:6px; text-align:right;">Total</td>'
        )

    cell_style = f"border:{BORDER}; padding:6px; font-size:11px;"
    empty_row_html = (
        "<tr>"
        + f'<td style="{cell_style}">&nbsp;</td>' * grid_columns
        + "</tr>"
    )

    rows_html = ""
    for index, item in enumerate(items, start=1):
        normalized_item = _receipt_item_price_and_discount(item)
        name = str(item.get("name") or item.get("item_name") or "Item")
        qty = normalized_item["quantity"] if isinstance(normalized_item.get("quantity"), (int, float)) else _item_quantity(item)
        price = float(normalized_item["price"])
        total = float(normalized_item["total"])

        discount_cell = ""
        if has_item_discount:
            discount_percent = float(normalized_item["discount_percent"])
            if discount_percent <= 0:
                discount_display = "0%"
            elif discount_percent == int(discount_percent):
                discount_display = f"{discount_percent:.0f}%"
            else:
                discount_display = f"{discount_percent:.1f}%"
            discount_cell = f"<td style=\"{cell_style} text-align:right;\">{html.escape(discount_display)}</td>"

        rows_html += (
            "<tr>"
            f"<td style=\"{cell_style} text-align:center;\">{html.escape(str(index))}</td>"
            f"<td style=\"{cell_style} text-align:left;\">{html.escape(name)}</td>"
            f"<td style=\"{cell_style} text-align:center;\">{html.escape(format_quantity(qty, normalized_item.get('unit')))}</td>"
            f"<td style=\"{cell_style} text-align:right;\">{format_money(price)}</td>"
            f"{discount_cell}"
            f"<td style=\"{cell_style} text-align:right;\">{format_money(total)}</td>"
            "</tr>"
        )

    filler_needed = max(0, MIN_GRID_ROWS - len(items))
    rows_html += empty_row_html * filler_needed

    if not items:
        rows_html = (
            f"<tr><td colspan=\"{grid_columns}\" style=\"{cell_style} text-align:center;\">No items</td></tr>"
            + empty_row_html * max(0, filler_needed - 1)
        )

    # ------------------------------------------------------------------
    # Footer: payment info / contact details (left) built only from
    # whatever shop_info actually supplies.
    # ------------------------------------------------------------------
    payment_lines = []
    if bank_name or account_title or account_number:
        payment_lines.append('<div style="font-weight:bold; font-size:11px; color:#111; margin-bottom:2px;">Payment Info</div>')
        if bank_name:
            payment_lines.append(f'<div style="font-size:10px; color:#333;">Bank: {html.escape(bank_name)}</div>')
        if account_title:
            payment_lines.append(f'<div style="font-size:10px; color:#333;">Account Title: {html.escape(account_title)}</div>')
        if account_number:
            payment_lines.append(f'<div style="font-size:10px; color:#333;">Account #: {html.escape(account_number)}</div>')
    payment_info_html = "".join(payment_lines)

    contact_lines = []
    if shop_contact:
        contact_lines.append(f'<div style="font-size:10px; color:#333;">Phone: {html.escape(shop_contact)}</div>')
    if shop_address:
        contact_lines.append(f'<div style="font-size:10px; color:#333;">Address: {html.escape(shop_address)}</div>')
    if shop_email:
        contact_lines.append(f'<div style="font-size:10px; color:#333;">Email: {html.escape(shop_email)}</div>')
    contact_details_html = "".join(contact_lines)

    customer_meta_lines = []
    if customer_address:
        customer_meta_lines.append(f'<div style="font-size:10px; color:#333;">{html.escape(customer_address)}</div>')
    if customer_phone:
        customer_meta_lines.append(f'<div style="font-size:10px; color:#333;">Phone: {html.escape(customer_phone)}</div>')
    customer_meta_html = "".join(customer_meta_lines)

    sale_type_display = str(invoice_data.get("sale_type") or "Retail").strip()
    sale_type_label = f'<div style="font-size:10px; color:#333; font-weight:bold; margin-top:4px;">Sale Type: {html.escape(sale_type_display)}</div>' if sale_type_display else ""

    totals_rows_html = ""
    if grid_columns == 6:
        blank_colspan = 4
    else:
        blank_colspan = 3

    label_cell_style = f"background-color:{ACCENT_COLOR}; color:#ffffff; font-weight:bold; padding:6px; border:{BORDER}; text-align:right;"
    amount_cell_style = f"padding:6px; border:{BORDER}; text-align:right; font-weight:bold;"
    spacer_cell_style = "border:none !important; background:transparent;"
    quantity_summary_row = (
        f'<tr><td colspan="{grid_columns}" style="{cell_style} font-weight:bold;">'
        f'TOTAL QUANTITIES: {html.escape(format_quantity_totals(items))}</td></tr>'
    )
    totals_rows_html = (
        f'<tr><td colspan="{blank_colspan}" style="{spacer_cell_style}"></td>'
        f'<td style="{label_cell_style}">TOTAL</td>'
        f'<td style="{amount_cell_style}">{format_money(net_total)}</td></tr>'
    )

    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8" />
        <style>
            html {{ width: 100%; margin: 0; padding: 0; }}
            body {{
                width: 100%;
                margin: 0;
                padding: 0;
                font-family: Arial, sans-serif;
                font-size: 11px;
                color: #111;
                background: #fff;
                line-height: 1.3;
            }}
            table {{
                border-collapse: collapse;
                width: 100%;
            }}
            tr {{
                page-break-inside: avoid;
            }}
            .invoice-footer {{
                page-break-inside: avoid;
            }}
        </style>
    </head>
    <body style="margin:0px; padding:0px; width:100%; box-sizing:border-box;">

        <!-- Header: business name/tagline (left) + INVOICE banner (right) -->
        <table width="100%" border="0" cellspacing="0" cellpadding="0" style="width:100%; border-collapse:collapse;">
            <tr>
                <td style="width:60%; vertical-align:middle;" valign="middle">
                    <div style="font-size:20px; font-weight:bold; color:#111;">{html.escape(shop_name)}</div>
                    {f'<div style="font-size:10px; color:#777;">{html.escape(tagline)}</div>' if tagline else ''}                    {f'<div style="font-size:9px; color:#666; margin-top:6px; font-weight:bold;">(REPRINT)</div>' if invoice_data.get("is_reprint") else ''}                </td>
                <td style="width:40%; text-align:right; vertical-align:top;" valign="top" align="right">
                    <div style="background-color:{ACCENT_COLOR}; color:#ffffff; font-size:22px; font-weight:bold; letter-spacing:2px; padding:8px 30px; border-bottom-left-radius:15px; display:inline-block; text-align:right;">INVOICE</div>
                </td>
            </tr>
        </table>

        <!-- Meta info: Invoice to (left) + Invoice #/Date (right) -->
        <table width="100%" border="0" cellspacing="0" cellpadding="0" style="width:100%; border-collapse:collapse; margin-top:14px;">
            <tr>
                <td style="width:50%; text-align:left; vertical-align:top;" valign="top">
                    <span style="color:#555; font-size:11px; font-weight:bold;">Invoice to:</span>
                    <div style="font-size:13px; font-weight:bold;">{html.escape(customer_name)}</div>
                    {customer_meta_html}
                    {sale_type_label}
                </td>
                <td style="width:50%; text-align:right; vertical-align:top; font-size:11px;" valign="top" align="right">
                    <b>Invoice #:</b> {html.escape(invoice_no)}<br/>
                    <b>Date:</b> {html.escape(invoice_date)} {html.escape(invoice_time)}
                </td>
            </tr>
        </table>

        <!-- Main products grid -->
        <table width="100%" border="0" cellspacing="0" cellpadding="0" style="width:100%; max-width:100%; border-collapse:collapse; margin-top:15px; border:{BORDER};">
            <thead>
                <tr style="background-color:{ACCENT_COLOR}; color:#ffffff; font-weight:bold; font-size:11px;">
                    {header_cells}
                </tr>
            </thead>
            <tbody>
                {rows_html}
                {quantity_summary_row}
                {totals_rows_html}
            </tbody>
        </table>

        <!-- Footer: payment/contact (left) + signature (right) -->
        <table width="100%" border="0" cellspacing="0" cellpadding="0" class="invoice-footer" style="width:100%; border-collapse:collapse; margin-top:26px;">
            <tr>
                <td style="width:60%; vertical-align:top; font-size:10px;" valign="top">
                    {payment_info_html}
                    {contact_details_html}
                    {f'<div style="font-size:10px; color:#333; font-style:italic; margin-top:4px;">{html.escape(receipt_footer_notes)}</div>' if receipt_footer_notes else ''}
                </td>
                <td style="width:40%; text-align:center; vertical-align:top;" valign="top" align="center">
                    <div style="text-align:center; width:180px; margin-top:40px;">
                        <hr style="border:0; border-top:1px solid #444; margin-bottom:5px;"/>
                        <b>Authorised Sign</b>
                    </div>
                </td>
            </tr>
        </table>

        <div style="width:30px; height:12px; background:{ACCENT_COLOR}; margin-top:10px;"></div>
        <div style="text-align: center; font-size: 12px; color: #555; margin-top: 20px; padding-top: 10px; border-top: 1px solid #ddd; font-weight: bold; letter-spacing: 1px;">POWERED BY ITALO DIGITAL</div>
    </body>
    </html>
    """

    resolved_printer_name = (printer_name or "").strip() or _resolve_configured_printer_name("a5")
    available_printers = [name for name in QPrinterInfo.availablePrinterNames() if name]
    selected_printer = next(
        (name for name in available_printers if name.casefold() == resolved_printer_name.casefold()),
        None,
    )
    if not selected_printer:
        return False, f"Configured A5 printer '{resolved_printer_name or 'not set'}' is not available."

    thermal_printer_name = _resolve_configured_printer_name("thermal")
    if thermal_printer_name and selected_printer.casefold() == thermal_printer_name.casefold():
        return False, "A5 invoice printing is blocked because the configured A5 printer matches the thermal printer."

    printer = QPrinter(QPrinter.PrinterMode.ScreenResolution)
    printer.setPrinterName(selected_printer)

    printer.setOutputFormat(QPrinter.NativeFormat)
    printer.setPageSize(QPageSize(QPageSize.PageSizeId.A5))
    printer.setPageOrientation(QPageLayout.Orientation.Portrait)
    printer.setPageMargins(QMarginsF(5, 5, 5, 5))

    document = QTextDocument()
    document.setDefaultStyleSheet("body { margin: 0px; padding: 0px; width: 100%; }")
    document.setHtml(html_content)
    document.setDocumentMargin(0)

    # Force the HTML content to use the printer's real paint area so the
    # invoice fills the A5 page width rather than being squeezed by Qt's
    # default text width.
    page_rect = printer.pageLayout().paintRectPixels(printer.resolution())
    document.setTextWidth(page_rect.width())
    document.setPageSize(QSizeF(page_rect.size()))

    try:
        document.print_(printer)
    except Exception as exc:  # pragma: no cover - runtime-dependent
        return False, f"Printing failed: {exc}"

    printer_name_used = printer.printerName() or printer_name or "default printer"
    return True, f"Invoice printed successfully to {printer_name_used}."
