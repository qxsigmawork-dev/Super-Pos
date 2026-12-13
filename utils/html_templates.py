"""
HTML templates for generating receipts and invoices.
"""
import html
from datetime import datetime
from database.db_manager import get_shop_metadata
from utils.quantity_units import format_quantity, format_quantity_totals, normalize_unit

ASSETS_PATH = "assets/logo.png" # Assuming a fixed path relative to execution

def _resolve_shop_header(invoice_data: dict) -> tuple[str, str, str]:
    shop_info = invoice_data.get("shop_info") or {}
    if not isinstance(shop_info, dict):
        shop_info = {}
    metadata = get_shop_metadata()
    shop_name = shop_info.get("shop_name") or shop_info.get("brand_name") or shop_info.get("business_name") or metadata.get("shop_name") or "Business Name"
    shop_address = shop_info.get("shop_address") or shop_info.get("address") or metadata.get("shop_address") or ""
    shop_phone = shop_info.get("shop_phone") or shop_info.get("phone") or shop_info.get("contact") or metadata.get("shop_phone") or ""
    return str(shop_name), str(shop_address), str(shop_phone)

def get_thermal_receipt_html(invoice_data: dict) -> str:
    """Generates an 80mm thermal receipt HTML document."""

    shop_name, address, contact = _resolve_shop_header(invoice_data)
    footer_message = "Thank you for shopping with us!"

    invoice_id = html.escape(invoice_data.get("invoice_no", "N/A"))
    customer_name = html.escape(invoice_data.get("customer_name", "Walk-in"))
    date_str = datetime.now().strftime("%d-%b-%Y %I:%M %p")
    
    items_html = ""
    line_total_sum = 0.0
    items = invoice_data.get("items") or []
    for item in items:
        name = html.escape(item.get('name', ''))
        # keep description compact for narrow receipts
        if len(name) > 32:
            name = name[:31] + "…"
        qty = item.get('quantity', item.get('qty', 0))
        unit = normalize_unit(item.get("unit"))
        rate = float(item.get('price', item.get('unit_price', 0.0)) or 0.0)
        total = float(item.get('total', rate * qty) or 0.0)
        line_total_sum += total
        items_html += f"""
        <tr>
            <td width="18%" style="padding:2px 4px; text-align:center;">{html.escape(format_quantity(qty, unit))}</td>
            <td width="38%" style="padding:2px 4px; text-align:left;">{name}</td>
            <td width="20%" style="padding:2px 4px; text-align:right;">Rs {rate:,.2f}</td>
            <td width="24%" style="padding:2px 4px; text-align:right;">Rs {total:,.2f}</td>
        </tr>
        """

    gross = invoice_data.get('gross_total', 0.0)
    discount = invoice_data.get('cart_discount', 0.0)
    order_discount_amount = float(invoice_data.get('order_discount_amount', 0.0) or 0.0)
    net = line_total_sum - order_discount_amount
    
    # Optional fields for cash transactions
    cash_paid = invoice_data.get('cash_paid')
    change = invoice_data.get('change_due')

    # Simple logo check
    logo_html = f'<img src="{ASSETS_PATH}" width="120" alt="Logo"><br>' if True else '' # Replace True with os.path.exists check if needed

    # Compact, full-width 80mm receipt CSS suited for QTextDocument printing
    return f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <style>
            @page {{ size: 80mm auto; margin: 0mm; }}
            body {{ 
                width: 90%; 
                margin: 0; 
                padding: 0; 
                padding-right: 10px; 
                padding-left: 0; 
                font-family: monospace, Arial, sans-serif; 
                font-size: 11px; 
                line-height: 1.3; 
                color: #000; 
            }}
            table {{ 
                border-collapse: collapse; 
                width: 100%; 
            }}
            .center {{ text-align: center; }}
            .right {{ text-align: right; }}
            .bold {{ font-weight: bold; }}
            thead th {{ 
                font-weight: bold; 
                padding: 3px 4px; 
                text-align: left; 
                border-bottom: 1px solid #000;
            }}
            td {{ 
                padding: 2px 4px; 
                vertical-align: top; 
            }}
            .divider {{ 
                border-bottom: 1px dashed #000; 
                margin: 3px 0; 
            }}
            .shop-title {{ 
                font-size: 13px; 
                font-weight: bold; 
                margin: 2px 0; 
            }}
            .meta {{ 
                font-size: 10px; 
                margin: 1px 0; 
            }}
            .header-info {{
                font-size: 10px;
                margin: 2px 0;
                line-height: 1.2;
            }}
            .totals-table {{
                width: 100%;
                margin-top: 2px;
            }}
            .totals-table td {{
                padding: 2px 4px;
                font-size: 11px;
            }}
            .totals-label {{
                text-align: left;
                font-weight: normal;
            }}
            .totals-value {{
                text-align: right;
                font-weight: normal;
            }}
            .grand-total {{
                font-weight: bold;
                font-size: 12px;
                border-top: 1px solid #000;
                padding-top: 3px;
            }}
            .footer-text {{
                font-size: 10px;
                text-align: center;
                margin-top: 3px;
            }}
        </style>
    </head>
    <body>
        <table width="100%" border="0" cellspacing="0" cellpadding="0">
            <tr>
                <td class="center">
                    {logo_html}
                    <div class="shop-title">{shop_name}</div>
                    <div class="meta">{address} | {contact}</div>
                </td>
            </tr>
        </table>
        
        <div class="divider"></div>
        
        <table width="100%" border="0" cellspacing="0" cellpadding="0">
            <tr>
                <td class="header-info">
                    <strong>Invoice:</strong> {invoice_id}<br>
                    <strong>Date:</strong> {date_str}<br>
                    <strong>Customer:</strong> {customer_name}
                </td>
            </tr>
        </table>
        
        <div class="divider"></div>
        
        <table width="100%" border="0" cellspacing="0" cellpadding="0">
            <thead>
                <tr>
                    <th width="18%">Qty / Unit</th>
                    <th width="38%">Description</th>
                    <th width="20%">Unit Rate</th>
                    <th width="24%">Line Total</th>
                </tr>
            </thead>
            <tbody>
                {items_html}
            </tbody>
        </table>
        
        <div class="divider"></div>
        <div class="bold">TOTAL QUANTITIES: {html.escape(format_quantity_totals(items))}</div>
        
        <table width="100%" border="0" cellspacing="0" cellpadding="0" class="totals-table">
            <tr class="grand-total">
                <td class="totals-label">TOTAL:</td>
                <td class="totals-value">Rs {net:,.2f}</td>
            </tr>
        </table>
        
        <div class="divider"></div>
        
        <div class="footer-text">{footer_message}</div>
    </body>
    </html>
    """

def get_a5_invoice_html(invoice_data: dict) -> str:
    """Generates a premium full-page A5 invoice HTML document."""

    shop_name, shop_address, shop_phone = _resolve_shop_header(invoice_data)
    shop_tagline = "Retail & Wholesale Stationers"

    invoice_no = html.escape(invoice_data.get("invoice_no", "N/A"))
    customer_name = html.escape(invoice_data.get("customer_name", "Walk-in"))
    customer_phone = html.escape(invoice_data.get("customer_phone", "N/A"))
    cashier_name = html.escape(invoice_data.get("cashier_name", "Admin"))
    sale_type = html.escape(invoice_data.get("sale_type", "Retail"))
    paid_amount = invoice_data.get("paid_amount")
    balance_due = invoice_data.get("balance_due")
    date_str = datetime.now().strftime("%d-%b-%Y")
    time_str = datetime.now().strftime("%I:%M %p")

    logo_html = f'<img src="{ASSETS_PATH}" width="120" alt="Logo"><br>' if True else ''

    items_html = ""
    line_total_sum = 0.0
    items = invoice_data.get("items") or []
    for i, item in enumerate(items, 1):
        description = html.escape(item.get('name', ''))
        quantity = item.get('quantity', 0)
        unit = normalize_unit(item.get("unit"))
        rate = item.get('price', 0.0)
        discount_amount = item.get('discount', 0.0)
        total = float(item.get('total', item.get('price', 0) * item.get('qty', 1)) or 0.0)
        line_total_sum += total
        items_html += f"""
        <tr>
            <td>{i}</td>
            <td>{description}</td>
            <td class=\"center\">{html.escape(format_quantity(quantity, unit))}</td>
            <td class=\"right\">{rate:,.2f}</td>
            <td class=\"right\">{discount_amount:,.2f}</td>
            <td class=\"right\">{total:,.2f}</td>
        </tr>
        """

    gross = invoice_data.get('gross_total', 0.0)
    discount = invoice_data.get('cart_discount', 0.0)
    order_discount_amount = float(invoice_data.get('order_discount_amount', 0.0) or 0.0)
    net = line_total_sum - order_discount_amount
    paid_html = f"<tr><td>Paid Amount:</td><td class=\"right\">Rs {paid_amount:,.2f}</td></tr>" if paid_amount is not None else ""
    balance_html = f"<tr><td>Balance Due:</td><td class=\"right\">Rs {balance_due:,.2f}</td></tr>" if balance_due is not None else ""

    return f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="UTF-8">
        <style>
            @page {{ size: A5 portrait; margin: 10mm; }}
            body {{ margin: 0; padding: 0; background: #f4f5f8; color: #1f2937; font-family: 'Segoe UI', Arial, sans-serif; }}
            .page {{ width: 100%; min-height: 100%; padding: 18px; box-sizing: border-box; }}
            .invoice-card {{ background: #ffffff; border-radius: 18px; padding: 22px; box-shadow: 0 18px 40px rgba(15, 23, 42, 0.08); }}
            .top-bar {{ display: flex; justify-content: space-between; flex-wrap: wrap; gap: 18px; align-items: flex-start; }}
            .brand h1 {{ margin: 0; font-size: 24pt; color: #111827; letter-spacing: 0.35px; }}
            .brand p {{ margin: 8px 0 0; font-size: 9pt; color: #4b5563; line-height: 1.6; }}
            .invoice-meta {{ background: #f8fafc; border: 1px solid #e5e7eb; border-radius: 14px; padding: 16px; min-width: 220px; font-size: 9pt; color: #334155; }}
            .invoice-meta h2 {{ margin: 0 0 12px 0; font-size: 12pt; color: #111827; }}
            .invoice-meta p {{ margin: 6px 0; line-height: 1.5; }}
            .section-title {{ margin: 26px 0 12px; font-size: 9pt; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; color: #111827; }}
            .customer-box, .summary-box {{ background: #f8fafc; border: 1px solid #e5e7eb; border-radius: 14px; padding: 16px; font-size: 9pt; color: #334155; }}
            .customer-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }}
            .customer-grid div {{ line-height: 1.5; }}
            .items-table {{ width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 9pt; }}
            .items-table th, .items-table td {{ padding: 12px 10px; border-bottom: 1px solid #e5e7eb; }}
            .items-table th {{ background: #f8fafc; color: #111827; text-align: left; font-weight: 700; }}
            .items-table td.center {{ text-align: center; }}
            .items-table td.right {{ text-align: right; }}
            .summary-wrapper {{ display: flex; justify-content: flex-end; margin-top: 18px; }}
            .summary-box table {{ width: 100%; border-collapse: collapse; }}
            .summary-box td {{ padding: 8px 6px; }}
            .summary-box tr.total td {{ font-size: 11pt; font-weight: 700; color: #111827; border-top: 1px solid #d1d5db; padding-top: 10px; }}
            .signature-line {{ margin-top: 32px; width: 220px; text-align: center; }}
            .signature-line hr {{ border: none; border-top: 1px dashed #9ca3af; margin-bottom: 8px; }}
            .footer {{ margin-top: 24px; display: flex; justify-content: space-between; flex-wrap: wrap; gap: 10px; font-size: 8.5pt; color: #6b7280; }}
        </style>
    </head>
    <body>
        <div class="page">
            <div class="invoice-card">
                <div class="top-bar">
                    <div class="brand">
                        {logo_html}
                        <h1>{shop_name}</h1>
                        <p>{shop_tagline}<br>{shop_address}<br>Phone: {shop_phone}</p>
                    </div>
                    <div class="invoice-meta">
                        <h2>Invoice</h2>
                        <p><strong>Invoice #</strong><br>{invoice_no}</p>
                        <p><strong>Date</strong><br>{date_str}</p>
                        <p><strong>Time</strong><br>{time_str}</p>
                        <p><strong>Cashier</strong><br>{cashier_name}</p>
                        <p><strong>Sale Type</strong><br>{sale_type}</p>
                    </div>
                </div>
                <div>
                    <div class="section-title">Customer Details</div>
                    <div class="customer-box">
                        <div class="customer-grid">
                            <div><strong>Name</strong><br>{customer_name}</div>
                            <div><strong>Phone</strong><br>{customer_phone}</div>
                        </div>
                    </div>
                </div>
                <div>
                    <div class="section-title">Order Details</div>
                    <table class="items-table">
                        <thead>
                            <tr>
                                <th style="width: 4%;">#</th>
                                <th>Description</th>
                                <th class="center" style="width: 12%;">Qty / Unit</th>
                                <th class="right" style="width: 15%;">Unit Rate</th>
                                <th class="right" style="width: 15%;">Discount</th>
                                <th class="right" style="width: 18%;">Total</th>
                            </tr>
                        </thead>
                        <tbody>{items_html}</tbody>
                    </table>
                </div>
                <div class="summary-box" style="margin-top:12px;">
                    <strong>TOTAL QUANTITIES:</strong> {html.escape(format_quantity_totals(items))}
                </div>
                <div class="summary-wrapper">
                    <div class="summary-box">
                        <table>
                            <tr class="total"><td>TOTAL</td><td class="right">Rs {net:,.2f}</td></tr>
                        </table>
                    </div>
                </div>
                <div class="signature-line">
                    <hr>
                    <div>Authorized Signature</div>
                </div>
                <div class="footer">
                    <div>Return policy: Goods once sold are not returnable unless defective.</div>
                    <div>Powered by SuperPOS</div>
                </div>
            </div>
        </div>
    </body>
    </html>
    """
