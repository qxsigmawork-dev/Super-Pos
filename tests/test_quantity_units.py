import sqlite3

from database.db_manager import DatabaseManager
from views.a5_invoice_printer import _receipt_item_price_and_discount
from views.thermal_printer import generate_thermal_receipt_html
from utils import html_templates
from utils.quantity_units import (
    ensure_garment_unit_schema,
    format_item_quantities,
    format_quantity,
    format_quantity_totals,
    is_valid_quantity,
    normalize_unit,
)


def test_units_normalize_format_and_validate_quantities():
    assert normalize_unit("Piece") == "pcs"
    assert normalize_unit("meters") == "meter"
    assert normalize_unit("yard") == "gaz"
    assert format_quantity(1.25, "meter") == "1.25 meter"
    assert is_valid_quantity(2, "pcs")
    assert not is_valid_quantity(2.5, "pcs")
    assert is_valid_quantity(2.375, "gaz")
    assert not is_valid_quantity(2.3751, "gaz")


def test_quantity_summaries_keep_pieces_meters_and_gaz_separate():
    items = [
        {"name": "Buttons", "quantity": 3, "unit": "pcs"},
        {"item_name": "Cotton", "quantity": 1.25, "unit": "meter"},
        {"name": "Lining", "qty": 0.5, "unit": "gaz"},
    ]

    assert format_quantity_totals(items) == "3 pcs | 1.25 meter | 0.5 gaz"
    assert format_item_quantities(items) == (
        "Buttons: 3 pcs; Cotton: 1.25 meter; Lining: 0.5 gaz"
    )


def test_invoice_and_thermal_receipt_render_line_units():
    item = {
        "name": "Cotton",
        "quantity": 1.25,
        "unit": "meter",
        "price": 100,
        "total": 125,
    }

    assert _receipt_item_price_and_discount(item)["unit"] == "meter"
    receipt = generate_thermal_receipt_html(
        {
            "invoice_no": "FAB-1",
            "items": [dict(item, qty=1.25)],
            "gross": 125,
            "net": 125,
            "paid_amount": 125,
        }
    )
    assert "1.25 meter" in receipt
    assert "QTY / UNIT" in receipt
    assert "UNIT RATE" in receipt
    assert "TOTAL QUANTITIES: 1.25 meter" in receipt


def test_legacy_invoice_templates_include_unit_rate_and_quantity_totals(monkeypatch):
    monkeypatch.setattr(html_templates, "get_shop_metadata", lambda: {})
    invoice = {
        "items": [
            {"name": "Cotton", "quantity": 1.25, "unit": "meter", "price": 80, "total": 100},
            {"name": "Buttons", "quantity": 3, "unit": "pcs", "price": 20, "total": 60},
        ],
    }

    thermal = html_templates.get_thermal_receipt_html(invoice)
    a5 = html_templates.get_a5_invoice_html(invoice)

    assert "TOTAL QUANTITIES: 3 pcs | 1.25 meter" in thermal
    assert "TOTAL QUANTITIES:" in a5
    for template in (thermal, a5):
        assert "1.25 meter" in template
        assert "3 pcs" in template
        assert "Unit Rate" in template


def test_unit_migration_preserves_existing_stock_and_sale_rows():
    connection = sqlite3.connect(":memory:")
    connection.executescript(
        """
        CREATE TABLE products (id INTEGER PRIMARY KEY, stock REAL);
        CREATE TABLE sale_items (
            id INTEGER PRIMARY KEY, product_id INTEGER, quantity REAL
        );
        CREATE TABLE sale_returns (
            id INTEGER PRIMARY KEY, return_quantity REAL
        );
        INSERT INTO products VALUES (1, 8.75);
        INSERT INTO sale_items VALUES (1, 1, 1.25);
        INSERT INTO sale_returns VALUES (1, 0.25);
        """
    )

    ensure_garment_unit_schema(connection)

    assert connection.execute("SELECT stock, unit FROM products").fetchone() == (
        8.75,
        "pcs",
    )
    assert connection.execute("SELECT quantity, unit FROM sale_items").fetchone() == (
        1.25,
        "pcs",
    )
    assert connection.execute(
        "SELECT return_quantity, unit FROM sale_returns"
    ).fetchone() == (0.25, "pcs")
    connection.close()


def test_custom_checkout_product_keeps_selected_unit():
    connection = sqlite3.connect(":memory:")
    connection.execute(
        """
        CREATE TABLE products (
            id INTEGER PRIMARY KEY, name TEXT, barcode TEXT, retail_price REAL,
            cost_price REAL, stock_quantity REAL, category TEXT, unit TEXT
        )
        """
    )
    manager = DatabaseManager(connection=connection)

    product = manager.add_quick_custom_product(
        "Custom Fabric", 50, stock_quantity=10, unit="meter"
    )

    assert product["unit"] == "meter"
    connection.close()


def test_invoice_update_reconciles_fractional_stock_and_keeps_unit():
    connection = sqlite3.connect(":memory:")
    connection.executescript(
        """
        CREATE TABLE products (
            id INTEGER PRIMARY KEY, stock REAL NOT NULL, unit TEXT NOT NULL
        );
        CREATE TABLE sales (
            id INTEGER PRIMARY KEY, invoice_no TEXT, total_amount REAL,
            gross_total REAL, cart_discount REAL, net_total REAL,
            receipt_data_json TEXT
        );
        CREATE TABLE sale_items (
            id INTEGER PRIMARY KEY, sale_id INTEGER, product_id INTEGER,
            barcode TEXT, item_name TEXT, unit_price REAL, quantity REAL,
            discount REAL, discount_percent REAL, total REAL, cost_price REAL,
            unit TEXT
        );
        CREATE TABLE customer_ledger (
            id INTEGER PRIMARY KEY, customer_id INTEGER, invoice_no TEXT,
            debit REAL, description TEXT
        );
        INSERT INTO products VALUES (1, 7.5, 'meter');
        INSERT INTO sales VALUES (1, 'INV-1', 10, 10, 0, 10, NULL);
        INSERT INTO sale_items VALUES (
            1, 1, 1, 'FAB-1', 'Fabric', 4, 2.5, 0, 0, 10, 0, 'meter'
        );
        """
    )
    manager = DatabaseManager(connection=connection)

    success, net_total = manager.update_invoice_complete_atomic(
        sale_id=1,
        invoice_id="INV-1",
        customer_id=None,
        items_list=[
            {
                "product_id": 1,
                "barcode": "FAB-1",
                "item_name": "Fabric",
                "unit_price": 4,
                "quantity": 1.25,
                "unit": "meter",
                "total": 5,
            }
        ],
        discount_amount=0,
    )

    assert success
    assert net_total == 5
    assert connection.execute("SELECT stock FROM products WHERE id = 1").fetchone()[0] == 8.75
    assert tuple(
        connection.execute(
            "SELECT quantity, unit FROM sale_items WHERE sale_id = 1"
        ).fetchone()
    ) == (1.25, "meter")
    connection.close()
