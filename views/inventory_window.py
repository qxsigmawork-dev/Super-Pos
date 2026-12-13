"""Inventory manager for the configured business."""
from __future__ import annotations

import random
import re
import sqlite3
import traceback
from pathlib import Path

try:
    import pandas as pd
except ImportError:  # pragma: no cover - runtime fallback for environments without pandas
    pd = None

from db_helper import DB_PATH
from utils.db_path_resolver import get_resource_path
from database.db_manager import DatabaseManager
from utils.quantity_units import (
    UNIT_LABELS,
    ensure_garment_unit_schema,
    format_quantity,
    normalize_unit,
)
from services.recycle_bin import soft_delete
from utils.delete_protection import require_delete_pin
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
    QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMessageBox, QPushButton, QTabWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)
from utils.auto_select_inputs import install_numeric_input_auto_select
from utils.smart_search import SmartSearchEngine
from utils.whatsapp_service import send_whatsapp_message
from views.ai_bill_scanner import AIBillScannerDialog

PRODUCT_CATEGORIES = (
    "General",
    "Garments & Apparel",
    "Food & Beverages",
    "Grocery & Kiryana",
    "Electronics & Appliances",
    "Mobile & Accessories",
    "Footwear",
    "Cosmetics & Personal Care",
    "Stationery & Books",
    "Home & Kitchen",
    "Hardware & Tools",
    "Pharmacy & Health",
    "Toys & Gifts",
    "Other",
)


class InventoryWindow(QWidget):
    """Live inventory search, CRUD, and stock alerts."""

    def __init__(self, database: str | Path | sqlite3.Connection = None, parent=None):
        super().__init__(parent)
        install_numeric_input_auto_select()
        if database is None:
            database = DB_PATH
        self.connection = database if isinstance(database, sqlite3.Connection) else sqlite3.connect(str(database))
        self.connection.row_factory = sqlite3.Row
        self.db_manager = DatabaseManager(self.connection)

        # Debounce timer for search to prevent lag
        self.search_timer = QTimer()
        self.search_timer.setSingleShot(True)
        self.search_timer.timeout.connect(self.load_inventory)
        
        self._ensure_schema()
        self._refresh_product_cache()
        self._selected_product_id = None
        self.product_form_fields = {}
        self._build_ui()
        self.load_categories()
        self.load_inventory()

    def apply_assistant_action(self, action: dict) -> None:
        if action.get("action") != "search_product":
            return
        target = str(action.get("target", "") or "").strip()
        if not target:
            return
        self.tabs.setCurrentIndex(0)
        self.search_input.setText(target)
        self.search_input.setFocus()
        self.search_timer.stop()
        self.load_inventory()

    def closeEvent(self, event):
        """Release resources only; closing must never trigger a database refresh."""
        for timer in self.findChildren(QTimer):
            timer.stop()
        connection = getattr(self, "connection", None)
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                pass
            self.connection = None
        event.accept()
        self.deleteLater()

    def _database_available(self) -> bool:
        """Return whether this view still owns an open database connection."""
        return getattr(self, "connection", None) is not None

    def _refresh_product_cache(self) -> None:
        """Load products once; live search then runs entirely in memory."""
        if not self._database_available():
            self.cached_products = []
        else:
            self.cached_products = self.connection.execute(
                """SELECT id, COALESCE(barcode, '') AS barcode, COALESCE(name, '') AS name,
                          COALESCE(category, 'General') AS category, COALESCE(location, '') AS location,
                          COALESCE(buy_price, 0) AS buy_price, COALESCE(retail_price, 0) AS retail_price,
                          COALESCE(wholesale_price, 0) AS wholesale_price, COALESCE(stock, 0) AS stock,
                          COALESCE(unit, 'pcs') AS unit,
                          COALESCE(minimum_alert_level, 0) AS minimum_alert_level FROM products
                   ORDER BY name COLLATE NOCASE"""
            ).fetchall()
        self.smart_search = SmartSearchEngine(self.cached_products)

    def _barcode_exists(self, barcode: str) -> bool:
        if not self._database_available() or not barcode:
            return False
        try:
            cursor = self.connection.cursor()
            cursor.execute("SELECT 1 FROM products WHERE barcode = ? LIMIT 1", (barcode,))
            return cursor.fetchone() is not None
        except sqlite3.Error:
            return False

    def _generate_random_barcode(self, length: int = 12) -> str:
        return ''.join(str(random.randint(0, 9)) for _ in range(length))

    def _generate_unique_barcode(self, length: int = 12, max_attempts: int = 1000) -> str:
        for _ in range(max_attempts):
            code = self._generate_random_barcode(length)
            if not self._barcode_exists(code):
                return code
        raise RuntimeError("Unable to generate a unique barcode after multiple attempts.")

    def _ensure_schema(self) -> None:
        if not self._database_available():
            return
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY, barcode TEXT UNIQUE, name TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'General', location TEXT,
                buy_price REAL NOT NULL DEFAULT 0, retail_price REAL NOT NULL DEFAULT 0,
                wholesale_price REAL NOT NULL DEFAULT 0, stock REAL NOT NULL DEFAULT 0,
                stock_qty REAL NOT NULL DEFAULT 0, cost_price REAL NOT NULL DEFAULT 0,
                selling_price REAL NOT NULL DEFAULT 0, minimum_alert_level REAL NOT NULL DEFAULT 0,
                brand TEXT NOT NULL DEFAULT '', supplier_name TEXT NOT NULL DEFAULT '',
                supplier_phone TEXT NOT NULL DEFAULT '', min_stock_alert REAL NOT NULL DEFAULT 5
            );
        """)
        columns = {row["name"] for row in self.connection.execute("PRAGMA table_info(products)")}
        required_columns = {
            "category": "TEXT NOT NULL DEFAULT 'General'",
            "location": "TEXT",
            "buy_price": "REAL NOT NULL DEFAULT 0",
            "retail_price": "REAL NOT NULL DEFAULT 0",
            "wholesale_price": "REAL NOT NULL DEFAULT 0",
            "stock": "REAL NOT NULL DEFAULT 0",
            "stock_qty": "REAL NOT NULL DEFAULT 0",
            "cost_price": "REAL NOT NULL DEFAULT 0",
            "selling_price": "REAL NOT NULL DEFAULT 0",
            "minimum_alert_level": "REAL NOT NULL DEFAULT 0",
            "brand": "TEXT NOT NULL DEFAULT ''",
            "supplier_name": "TEXT NOT NULL DEFAULT ''",
            "supplier_phone": "TEXT NOT NULL DEFAULT ''",
            "min_stock_alert": "REAL NOT NULL DEFAULT 5",
        }
        for column, definition in required_columns.items():
            if column not in columns:
                self.connection.execute(f"ALTER TABLE products ADD COLUMN {column} {definition}")
        ensure_garment_unit_schema(self.connection)
        self.connection.commit()

    def _build_ui(self) -> None:
        shop_name = str(__import__('database.db_manager', fromlist=['get_shop_metadata']).get_shop_metadata().get('shop_name') or 'Business Name')
        self.setWindowTitle(f"Stock Manager | {shop_name}")
        self.setMinimumSize(1200, 720)
        self.setStyleSheet("""
            QWidget { background:#F8FAFC; color:#1E293B; font-family:'Segoe UI'; font-size:13px; }
            QFrame#panel { background:#FFFFFF; border:1px solid #E2E8F0; border-radius:10px; }
            QLabel#title { color:#1E293B; font-size:25px; font-weight:700; letter-spacing:1px; }
            QLabel#sectionTitle { color:#1E3A8A; font-size:16px; font-weight:700; }
            QLineEdit, QComboBox, QDoubleSpinBox { background:#FFFFFF; color:#1E293B; border:1px solid #94A3B8; border-radius:6px; padding:8px; min-height:20px; font-weight:600; }
            QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus { border:2px solid #2563EB; }
            QComboBox QAbstractItemView { background:#FFFFFF; color:#1E293B; selection-background-color:#DBEAFE; }
            QTableWidget { background:#FFFFFF; border:1px solid #E2E8F0; border-radius:8px; gridline-color:#94A3B8; color:#0F172A; alternate-background-color:#F1F5F9; }
            QTableWidget::item { padding:8px; border:1px solid #F1F5F9; }
            QTableWidget::item:alternate { background-color:#F1F5F9; }
            QHeaderView::section { background:#1E3A8A; color:#FFFFFF; border:0; padding:12px; font-weight:700; height:35px; }
            QPushButton { background:#2563EB; color:#FFFFFF; border:1px solid #2563EB; border-radius:8px; padding:9px 14px; font-weight:700; }
            QPushButton:hover { background:#1D4ED8; }
            QPushButton#dangerButton { background:#1E293B; border-color:#1D4ED8; }
            QTabWidget::pane { border:1px solid #E2E8F0; background:#FFFFFF; border-radius:8px; }
            QTabBar::tab { background:#F8FAFC; color:#475569; padding:10px 20px; margin-right:2px; border:1px solid #E2E8F0; border-bottom:0; }
            QTabBar::tab:selected { background:#FFFFFF; color:#2563EB; font-weight:800; }
        """)
        root = QVBoxLayout(self); root.setContentsMargins(18, 16, 18, 18); root.setSpacing(12)
        title = QLabel(f"STOCK MANAGER  //  {str(__import__('database.db_manager', fromlist=['get_shop_metadata']).get_shop_metadata().get('shop_name') or 'BUSINESS NAME').upper()}"); title.setObjectName("title"); root.addWidget(title)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._inventory_tab(), "Inventory Control")
        self.tabs.addTab(self._alerts_tab(), "Low Stock Alerts")
        self.tabs.addTab(self._supplier_ordering_tab(), "Supplier Ordering")
        root.addWidget(self.tabs)

    def _inventory_tab(self) -> QWidget:
        tab = QWidget(); layout = QVBoxLayout(tab); layout.setContentsMargins(8, 8, 8, 8); layout.setSpacing(12)
        panel = QFrame(); panel.setObjectName("panel"); grid = QGridLayout(panel)
        self.search_input = QLineEdit(); self.search_input.setPlaceholderText("SMART LIVE SEARCH — type item name, product ID, or scan barcode...")
        self.search_input.textChanged.connect(self._on_search_text_changed)  # Debounced via timer
        self.search_input.returnPressed.connect(self._on_search_return_pressed)  # Instant search on Enter/barcode scan
        self.category_filter = QComboBox(); self.category_filter.currentTextChanged.connect(self.load_inventory)
        grid.addWidget(QLabel("SMART LIVE SEARCH"), 0, 0); grid.addWidget(QLabel("CATEGORY FILTER"), 0, 1)
        grid.addWidget(self.search_input, 1, 0); grid.addWidget(self.category_filter, 1, 1); layout.addWidget(panel)
        self.inventory_table = self._product_table(); self.inventory_table.itemSelectionChanged.connect(self.populate_selected_product); layout.addWidget(self.inventory_table, 1)
        actions = QFrame(); actions.setObjectName("panel"); buttons = QHBoxLayout(actions)
        for text, method, danger in (("Add Item", self.add_item, False), ("Update Item", self.update_selected_item, False), ("Delete Selected", self.delete_selected_item, True)):
            button = QPushButton(text); button.clicked.connect(method)
            if danger: button.setObjectName("dangerButton")
            buttons.addWidget(button)
        self.btn_ai_scan = QPushButton("📷 AI Bill Scanner")
        self.btn_ai_scan.clicked.connect(self._open_ai_bill_scanner)
        buttons.addWidget(self.btn_ai_scan)
        for text, method in (("Import Excel", self.import_excel_products),):
            button = QPushButton(text); button.clicked.connect(method)
            buttons.addWidget(button)
        buttons.addStretch(); layout.addWidget(actions)
        return tab

    def _create_product_dialog(self, product: sqlite3.Row | None = None) -> QDialog:
        dialog = QDialog(self)
        dialog.setWindowTitle("Update Item" if product else "Add Item")
        dialog.setModal(True)
        dialog.setMinimumWidth(720)

        layout = QVBoxLayout(dialog)
        form = QFrame()
        form.setObjectName("panel")
        fields = QGridLayout(form)

        barcode_input = QLineEdit()
        barcode_input.setPlaceholderText("Barcode / Product Code")
        name_input = QLineEdit()
        name_input.setPlaceholderText("Item name")
        category_input = QComboBox()
        category_input.setEditable(True)
        category_input.addItems(self._available_product_categories())
        location_input = QLineEdit()
        location_input.setPlaceholderText("e.g. Rack A-1, Shelf 2")

        buy_price_input = self._number_input(0)
        retail_price_input = self._number_input(0)
        discount_input = self._number_input(0)
        discount_input.setSuffix(" %")
        discount_input.setSingleStep(0.25)
        wholesale_price_input = self._number_input(0)
        stock_input = self._number_input(-9999999)
        minimum_alert_input = self._number_input(0)
        stock_input.setDecimals(3)
        minimum_alert_input.setDecimals(3)
        unit_input = QComboBox()
        unit_input.addItem(UNIT_LABELS["pcs"], "pcs")
        unit_input.addItem(UNIT_LABELS["meter"], "meter")
        unit_input.addItem(UNIT_LABELS["gaz"], "gaz")

        self.product_form_fields = {
            "barcode": barcode_input,
            "name": name_input,
            "category": category_input,
            "location": location_input,
            "buy": buy_price_input,
            "retail": retail_price_input,
            "discount": discount_input,
            "wholesale": wholesale_price_input,
            "stock": stock_input,
            "minimum": minimum_alert_input,
            "unit": unit_input,
        }

        core_fields = (
            ("BARCODE", barcode_input),
            ("ITEM NAME", name_input),
            ("CATEGORY", category_input),
            ("ITEM LOCATION (OPTIONAL)", location_input),
            ("BUY PRICE", buy_price_input),
            ("RETAIL PRICE", retail_price_input),
            ("DISCOUNT %", discount_input),
            ("WHOLESALE PRICE", wholesale_price_input),
            ("CURRENT STOCK", stock_input),
            ("STOCK UNIT", unit_input),
            ("MINIMUM STOCK ALERT", minimum_alert_input),
        )
        for index, (label, widget) in enumerate(core_fields):
            column = index % 2
            row = (index // 2) * 2
            fields.addWidget(QLabel(label), row, column)
            fields.addWidget(widget, row + 1, column)
        fields.setColumnStretch(0, 1)
        fields.setColumnStretch(1, 1)
        layout.addWidget(form)

        supplier_checkbox = QCheckBox("Add Brand & Supplier Details")
        supplier_fields = QFrame()
        supplier_fields.setObjectName("panel")
        supplier_grid = QGridLayout(supplier_fields)
        brand_input = QLineEdit()
        brand_input.setPlaceholderText("Brand")
        supplier_name_input = QLineEdit()
        supplier_name_input.setPlaceholderText("Supplier name")
        supplier_phone_input = QLineEdit()
        supplier_phone_input.setPlaceholderText("Supplier phone")
        for column, (label, widget) in enumerate((
            ("BRAND", brand_input),
            ("SUPPLIER NAME", supplier_name_input),
            ("SUPPLIER PHONE", supplier_phone_input),
        )):
            supplier_grid.addWidget(QLabel(label), 0, column)
            supplier_grid.addWidget(widget, 1, column)
        layout.addWidget(supplier_checkbox)
        layout.addWidget(supplier_fields)
        def set_supplier_fields_visible(visible: bool) -> None:
            supplier_fields.setVisible(visible)
            if not visible:
                brand_input.clear()
                supplier_name_input.clear()
                supplier_phone_input.clear()

        supplier_checkbox.toggled.connect(set_supplier_fields_visible)
        supplier_fields.setVisible(False)
        self.product_form_fields.update({
            "brand": brand_input,
            "supplier_name": supplier_name_input,
            "supplier_phone": supplier_phone_input,
        })

        retail_price_input.valueChanged.connect(self._update_visual_discount)
        wholesale_price_input.valueChanged.connect(self._update_visual_discount)
        if product is not None:
            barcode_input.setText(product["barcode"] or "")
            name_input.setText(product["name"] or "")
            category_input.setCurrentText(product["category"] or "General")
            location_input.setText(product["location"] or "")
            buy_price_input.setValue(float(product["buy_price"] or 0))
            retail_price_input.setValue(float(product["retail_price"] or 0))
            wholesale_price_input.setValue(float(product["wholesale_price"] or 0))
            stock_input.setValue(float(product["stock"] or 0))
            unit_input.setCurrentIndex(
                max(0, unit_input.findData(normalize_unit(product["unit"])))
            )
            minimum = product["min_stock_alert"] if "min_stock_alert" in product.keys() else product["minimum_alert_level"]
            minimum_alert_input.setValue(float(minimum or 0))
            brand_input.setText(product["brand"] or "")
            supplier_name_input.setText(product["supplier_name"] or "")
            supplier_phone_input.setText(product["supplier_phone"] or "")
            has_supplier_details = any((
                brand_input.text().strip(),
                supplier_name_input.text().strip(),
                supplier_phone_input.text().strip(),
            ))
            supplier_checkbox.setChecked(has_supplier_details)

        buttons = QHBoxLayout()
        buttons.addStretch()
        save_button = QPushButton("Save Changes" if product else "Add Item")
        cancel_button = QPushButton("Cancel")
        buttons.addWidget(save_button)
        buttons.addWidget(cancel_button)
        layout.addLayout(buttons)
        save_button.clicked.connect(lambda: self._save_product(dialog, product))
        cancel_button.clicked.connect(dialog.reject)
        return dialog

    def _available_product_categories(self) -> list[str]:
        existing = []
        if self._database_available():
            existing = [
                row["category"]
                for row in self.connection.execute(
                    "SELECT DISTINCT category FROM products WHERE TRIM(category) <> '' ORDER BY category COLLATE NOCASE"
                )
            ]
        return list(dict.fromkeys((*PRODUCT_CATEGORIES, *existing)))

    def _open_ai_bill_scanner(self) -> None:
        dialog = AIBillScannerDialog(self.connection, self)
        dialog.exec()

    def _alerts_tab(self) -> QWidget:
        tab = QWidget(); layout = QVBoxLayout(tab); layout.setContentsMargins(8, 8, 8, 8)
        panel = QFrame(); panel.setObjectName("panel"); header = QHBoxLayout(panel)
        label = QLabel("CRITICAL STOCK ALERTS"); label.setObjectName("sectionTitle"); refresh = QPushButton("Refresh Alerts"); refresh.clicked.connect(self.load_alerts)
        header.addWidget(label); header.addStretch(); header.addWidget(refresh); layout.addWidget(panel)
        self.alerts_table = self._product_table(); self.alerts_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection); layout.addWidget(self.alerts_table, 1)
        return tab

    def _supplier_ordering_tab(self) -> QWidget:
        tab = QWidget(); layout = QVBoxLayout(tab); layout.setContentsMargins(8, 8, 8, 8); layout.setSpacing(12)
        control_panel = QFrame(); control_panel.setObjectName("panel"); control_layout = QHBoxLayout(control_panel)
        self.supplier_brand_filter = QComboBox(); self.supplier_brand_filter.setEditable(True); self.supplier_brand_filter.currentIndexChanged.connect(self.load_supplier_order_rows)
        control_layout.addWidget(QLabel("Brand / Supplier:")); control_layout.addWidget(self.supplier_brand_filter, 1)
        self.send_supplier_order_button = QPushButton("Send Order to Supplier via WhatsApp")
        self.send_supplier_order_button.clicked.connect(self.send_supplier_order_whatsapp)
        control_layout.addWidget(self.send_supplier_order_button)
        layout.addWidget(control_panel)

        self.supplier_order_table = QTableWidget(0, 4)
        self.supplier_order_table.setHorizontalHeaderLabels(("Product Name", "Current Stock", "Min Alert", "Order Qty"))
        self.supplier_order_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.supplier_order_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.supplier_order_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.supplier_order_table.setShowGrid(True)
        self.supplier_order_table.verticalHeader().setVisible(False)
        header = self.supplier_order_table.horizontalHeader(); header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.supplier_order_table, 1)
        self.load_supplier_brands()
        self.load_supplier_order_rows()
        return tab

    def _product_table(self) -> QTableWidget:
        table = QTableWidget(0, 9); table.setHorizontalHeaderLabels(("Product ID / Barcode", "Item Name", "Category", "Location", "Retail Price", "Wholesale Price", "Current Stock", "Unit", "Minimum Alert"))
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection); table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers); table.setShowGrid(True); table.verticalHeader().setVisible(False)
        header = table.horizontalHeader(); header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for col in (0, 2, 3, 4, 5, 6, 7, 8): header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        return table

    @staticmethod
    def _number_input(minimum: float) -> QDoubleSpinBox:
        box = QDoubleSpinBox(); box.setRange(minimum, 9_999_999); box.setDecimals(2); return box

    def _update_visual_discount(self, _value: float = 0.0) -> None:
        try:
            retail = float(self.product_form_fields["retail"].value())
        except (ValueError, TypeError):
            retail = 0.0
        try:
            wholesale = float(self.product_form_fields["wholesale"].value())
        except (ValueError, TypeError):
            wholesale = 0.0
        discount_pct = round(((retail - wholesale) / retail) * 100, 2) if retail > 0 and wholesale > 0 and retail >= wholesale else 0.0
        discount_input = self.product_form_fields["discount"]
        discount_input.setDecimals(1 if discount_pct % 1 else 0)
        discount_input.setValue(discount_pct)

    def _tokenize_search_query(self, search_input: str) -> list[str]:
        """
        Smart regex tokenizer that splits character-number abbreviations.
        Converts "u9" into ["u", "9"], "ptb9" into ["ptb", "9"], etc.
        
        Args:
            search_input: Raw search string (e.g., "u9", "urdu 20", "ptb9")
            
        Returns:
            List of tokens (lowercased, no empty strings)
        """
        # Use regex to split letters and digits into separate tokens
        # r"[a-zA-Z]+|\d+" matches: one or more letters OR one or more digits
        tokens = [
            t.lower()
            for t in re.findall(r"[a-zA-Z]+|\d+", search_input)
            if len(t) > 0
        ]
        return tokens
    
    def _on_search_text_changed(self) -> None:
        """Handler for search text changes with debounce timer."""
        # Stop any pending search
        self.search_timer.stop()
        
        # Get current search term
        term = self.search_input.text().strip()
        
        # Matching is in memory, so update on every keystroke without a SQLite query.
        self.load_inventory(limit=100 if not term else None)
    
    def _on_search_return_pressed(self) -> None:
        """Handler for Enter/Return key - bypass timer for instant barcode scan."""
        self.search_timer.stop()
        self.load_inventory()

    def load_categories(self) -> None:
        if not self._database_available():
            return
        current_filter = self.category_filter.currentText()
        categories = [row["category"] for row in self.connection.execute("SELECT DISTINCT category FROM products WHERE TRIM(category) <> '' ORDER BY category COLLATE NOCASE")]
        self.category_filter.blockSignals(True); self.category_filter.clear(); self.category_filter.addItem("All Categories"); self.category_filter.addItems(categories); self.category_filter.setCurrentText(current_filter or "All Categories"); self.category_filter.blockSignals(False)
        category_input = self.product_form_fields.get("category")
        if category_input is not None:
            current_category = category_input.currentText()
            category_input.clear()
            category_input.addItems(list(dict.fromkeys((*PRODUCT_CATEGORIES, *categories))))
            category_input.setCurrentText(current_category or "General")
        self.load_supplier_brands()

    def load_supplier_brands(self) -> None:
        if not self._database_available():
            return
        brand_names = [
            row["brand"] for row in self.connection.execute(
                "SELECT DISTINCT TRIM(COALESCE(brand, '')) AS brand FROM products WHERE TRIM(COALESCE(brand, '')) <> '' ORDER BY brand COLLATE NOCASE"
            )
        ]
        current = self.supplier_brand_filter.currentText() if hasattr(self, "supplier_brand_filter") else ""
        self.supplier_brand_filter.blockSignals(True)
        self.supplier_brand_filter.clear()
        self.supplier_brand_filter.addItem("All Brands")
        self.supplier_brand_filter.addItems(brand_names)
        if current and current in brand_names:
            self.supplier_brand_filter.setCurrentText(current)
        elif brand_names:
            self.supplier_brand_filter.setCurrentText(brand_names[0])
        self.supplier_brand_filter.blockSignals(False)

    def load_supplier_order_rows(self) -> None:
        if not self._database_available() or not hasattr(self, "supplier_order_table"):
            return
        selected_brand = self.supplier_brand_filter.currentText().strip() if hasattr(self, "supplier_brand_filter") else ""
        query = """
            SELECT id, name, COALESCE(stock, 0) AS current_stock,
                   COALESCE(min_stock_alert, minimum_alert_level, 5) AS min_alert,
                   COALESCE(unit, 'pcs') AS unit,
                   COALESCE(brand, '') AS brand,
                   COALESCE(supplier_name, '') AS supplier_name,
                   COALESCE(supplier_phone, '') AS supplier_phone
            FROM products
            WHERE TRIM(COALESCE(brand, '')) <> ''
              AND COALESCE(stock, 0) <= COALESCE(min_stock_alert, minimum_alert_level, 5)
        """
        params = []
        if selected_brand and selected_brand != "All Brands":
            query += " AND LOWER(COALESCE(brand, '')) = ?"
            params.append(selected_brand.lower())
        query += " ORDER BY name COLLATE NOCASE"
        rows = self.connection.execute(query, params).fetchall()
        self.supplier_order_table.setRowCount(0)
        for product in rows:
            row = self.supplier_order_table.rowCount(); self.supplier_order_table.insertRow(row)
            self.supplier_order_table.setItem(row, 0, QTableWidgetItem(str(product["name"])))
            unit = normalize_unit(product["unit"])
            self.supplier_order_table.setItem(
                row, 1, QTableWidgetItem(format_quantity(product["current_stock"], unit))
            )
            self.supplier_order_table.setItem(
                row, 2, QTableWidgetItem(format_quantity(product["min_alert"], unit))
            )
            quantity_box = QDoubleSpinBox()
            quantity_box.setDecimals(0 if unit == "pcs" else 3)
            quantity_box.setRange(1 if unit == "pcs" else 0.001, 9999)
            quantity_box.setValue(max(1, float(product["min_alert"] or 0) * 2))
            quantity_box.setProperty("unit", unit)
            self.supplier_order_table.setCellWidget(row, 3, quantity_box)

    def send_supplier_order_whatsapp(self) -> None:
        if not self._database_available():
            return
        selected_brand = self.supplier_brand_filter.currentText().strip() if hasattr(self, "supplier_brand_filter") else ""
        if not selected_brand or selected_brand == "All Brands":
            QMessageBox.warning(self, "Select Brand", "Please choose a brand before sending supplier order.")
            return

        lines = [f"Dear {selected_brand} Supplier,", "Please arrange the following stock order:"]
        item_count = 0
        for row in range(self.supplier_order_table.rowCount()):
            product_name = self.supplier_order_table.item(row, 0).text().strip() if self.supplier_order_table.item(row, 0) else ""
            if not product_name:
                continue
            qty_widget = self.supplier_order_table.cellWidget(row, 3)
            quantity = qty_widget.value() if isinstance(qty_widget, QDoubleSpinBox) else 0
            if quantity > 0:
                unit = qty_widget.property("unit") if isinstance(qty_widget, QDoubleSpinBox) else "pcs"
                lines.append(f"- {product_name}: {format_quantity(quantity, unit)}")
                item_count += 1
        if item_count == 0:
            QMessageBox.warning(self, "No Order Items", "There are no low-stock items available for this brand.")
            return

        brand_products = self.connection.execute(
            "SELECT COALESCE(supplier_name, '') AS supplier_name, COALESCE(supplier_phone, '') AS supplier_phone FROM products WHERE LOWER(COALESCE(brand, '')) = ? LIMIT 1",
            (selected_brand.lower(),),
        ).fetchone()

        supplier_name = brand_products["supplier_name"] if brand_products and brand_products["supplier_name"] else selected_brand
        supplier_phone = brand_products["supplier_phone"] if brand_products else ""
        message = "\n".join(lines)
        if not supplier_phone:
            QMessageBox.warning(self, "Supplier Phone Missing", "This brand is missing a supplier phone number in the product database.")
            return
        if send_whatsapp_message(supplier_phone, message):
            QMessageBox.information(self, "WhatsApp Order", f"Supplier order for {selected_brand} was launched successfully.")
        else:
            QMessageBox.warning(self, "WhatsApp Failed", "Could not launch WhatsApp for the supplier order.")

    def load_inventory(self, limit: int | None = None) -> None:
        if not self._database_available():
            return
        try:
            search_term = self.search_input.text().strip()
            category = self.category_filter.currentText().strip()
            
            products = self.smart_search.search(search_term, limit=limit)
            if category and category != "All Categories":
                products = [product for product in products if str(product["category"] or "General") == category]
            self._populate_product_table(self.inventory_table, products)
            # These auxiliary tables are independent of search text.  Loading them
            # once avoids extra SQLite work for every character typed.
            if not getattr(self, "_inventory_aux_loaded", False):
                self.load_alerts()
                self._inventory_aux_loaded = True
        except Exception:
            print("Failed to load Stock Manager products:")
            traceback.print_exc()
            self.inventory_table.setRowCount(0)

    def _populate_product_table(self, table: QTableWidget, products: list[sqlite3.Row]) -> None:
        # Freeze UI updates for faster rendering
        table.setUpdatesEnabled(False)
        table.blockSignals(True)
        table.setRowCount(0)
        try:
            for product in products:
                row = table.rowCount()
                table.insertRow(row)
                stock = float(product["stock"] or 0)
                minimum = float(product["minimum_alert_level"] or 0)
                color = QColor("#7a1f3a") if stock <= 0 else QColor("#5f2334") if stock <= minimum and minimum > 0 else QColor("#0c0714")
                values = (
                    str(product["barcode"] or f"ID-{product['id']}"),
                    str(product["name"] or ""),
                    str(product["category"] or "General"),
                    str(product["location"] or ""),
                    f"Rs {float(product['retail_price'] or 0):,.2f}",
                    f"Rs {float(product['wholesale_price'] or 0):,.2f}",
                    f"{stock:g}",
                    normalize_unit(product["unit"]),
                    f"{minimum:g}",
                )
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setBackground(color)
                    if column == 0:
                        item.setData(Qt.ItemDataRole.UserRole, product["id"])
                    if column >= 4:
                        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    table.setItem(row, column, item)
        except Exception:
            print("Failed while rendering Stock Manager products:")
            traceback.print_exc()
        finally:
            # Re-enable UI updates after all rows inserted
            table.blockSignals(False)
            table.setUpdatesEnabled(True)

    def populate_selected_product(self) -> None:
        selected = self.inventory_table.selectionModel().selectedRows()
        self._selected_product_id = None
        if selected:
            self._selected_product_id = self.inventory_table.item(
                selected[0].row(), 0
            ).data(Qt.ItemDataRole.UserRole)

    def _values(self) -> dict:
        fields = self.product_form_fields
        return {
            "barcode": fields["barcode"].text().strip(),
            "name": fields["name"].text().strip(),
            "category": fields["category"].currentText().strip() or "General",
            "location": fields["location"].text().strip() or None,
            "brand": fields["brand"].text().strip(),
            "supplier_name": fields["supplier_name"].text().strip(),
            "supplier_phone": fields["supplier_phone"].text().strip(),
            "buy": fields["buy"].value(),
            "retail": fields["retail"].value(),
            "wholesale": fields["wholesale"].value(),
            "stock": fields["stock"].value(),
            "minimum": fields["minimum"].value(),
            "unit": normalize_unit(fields["unit"].currentData()),
        }

    def _duplicate_barcode(self, barcode: str, excluded_id: int | None = None) -> bool:
        if not self._database_available():
            return False
        if not barcode: return False
        query, args = "SELECT id FROM products WHERE barcode=?", [barcode]
        if excluded_id is not None: query += " AND id != ?"; args.append(excluded_id)
        return self.connection.execute(query, args).fetchone() is not None

    def _product_has_sales(self, product_id: int) -> bool:
        table_exists = self.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sale_items'"
        ).fetchone()
        if table_exists is None:
            return False
        return self.connection.execute(
            "SELECT 1 FROM sale_items WHERE product_id = ? LIMIT 1",
            (product_id,),
        ).fetchone() is not None

    def _validate_values(self, values: dict, excluded_id: int | None = None) -> bool:
        if not values["name"]: QMessageBox.warning(self, "Item Name Required", "Please enter an item name."); return False
        if self._duplicate_barcode(values["barcode"], excluded_id):
            QMessageBox.critical(self, "Duplicate Barcode", "Error: Duplicate Barcode detected! This barcode is already assigned to another product."); return False
        return True

    def download_sample_template(self) -> None:
        """Export a CSV template showing the exact column names expected by the Excel import flow."""
        if pd is None:
            QMessageBox.critical(
                self,
                "Missing pandas",
                "pandas is not installed. Please install it to use the Excel import feature.",
            )
            return

        sample = pd.DataFrame(
            [
                {
                    "Barcode": "SKU-1001",
                    "Product Name": "A4 Notebook",
                    "Category": "Stationery",
                    "Purchase Price": 95.00,
                    "Sale Price": 150.00,
                    "Stock": 25,
                    "Unit": "pcs",
                }
            ]
        )
        default_path = "superpos_product_import_template.csv"
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Product Import Template",
            default_path,
            "CSV Files (*.csv)",
        )
        if not file_path:
            return

        try:
            sample.to_csv(file_path, index=False)
        except Exception as exc:  # pragma: no cover - user-facing export error path
            QMessageBox.critical(self, "Template Export Failed", f"Could not save sample template.\n{exc}")
            return

        QMessageBox.information(
            self,
            "Template Ready",
            f"Sample template saved successfully to:\n{file_path}\n\nUse these exact column names: Barcode, Product Name, Category, Purchase Price, Sale Price, Stock, Unit",
        )

    def import_excel_products(self) -> None:
        """Import products from an Excel or CSV sheet and refresh the inventory table."""
        if pd is None:
            QMessageBox.critical(
                self,
                "Missing pandas",
                "pandas is not installed. Please install it before using the Excel import feature.",
            )
            return

        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select product import file",
            "",
            "Excel/CSV Files (*.xlsx *.xls *.csv)",
        )
        if not file_path:
            return

        try:
            file_ext = Path(file_path).suffix.lower()
            if file_ext in {".xlsx", ".xls"}:
                frame = pd.read_excel(file_path)
            else:
                frame = pd.read_csv(file_path)

            header_lookup = {}
            for column in frame.columns:
                normalized_header = re.sub(r"\s+", " ", str(column)).strip().lower()
                header_lookup.setdefault(normalized_header, column)

            aliases = {
                "name": ("product name", "item name", "name", "item", "description", "product"),
                "retail_price": ("sale price", "price", "retail price", "mrp", "rate"),
                "stock": ("stock", "qty", "quantity", "closing stock", "balance", "pieces"),
                "buy_price": ("purchase price", "cost", "buy price"),
                "barcode": ("barcode", "code", "item code"),
                "category": ("category", "type", "department"),
                "unit": ("unit", "stock unit", "measure", "uom"),
            }
            column_map = {
                field: next((header_lookup[alias] for alias in field_aliases if alias in header_lookup), None)
                for field, field_aliases in aliases.items()
            }
            if column_map["name"] is None:
                QMessageBox.critical(self, "Import Error", "Could not find a Product Name column.")
                return

            def value_for(row, field: str, default=None):
                source_column = column_map[field]
                if source_column is None:
                    return default
                value = row.get(source_column, default)
                return default if pd.isna(value) else value

            def text_value(row, field: str, default: str = "") -> str:
                value = value_for(row, field, default)
                if pd.isna(value):
                    return default
                if isinstance(value, float) and value.is_integer():
                    return str(int(value))
                return str(value).strip()

            def number_value(row, field: str) -> float:
                value = value_for(row, field, 0)
                if isinstance(value, str):
                    value = value.replace(",", "").strip()
                number = pd.to_numeric(value, errors="coerce")
                return float(number) if pd.notna(number) else 0.0

            imported_count = 0
            skipped_count = 0
            with self.connection:
                for _, row in frame.iterrows():
                    try:
                        name = text_value(row, "name")
                        if not name:
                            raise ValueError("Product name is empty")

                        barcode = text_value(row, "barcode") or self._generate_unique_barcode()
                        category = text_value(row, "category", "General") or "General"
                        buy_price = number_value(row, "buy_price")
                        retail_price = number_value(row, "retail_price")
                        stock = number_value(row, "stock")
                        unit = normalize_unit(text_value(row, "unit", "pcs"))

                        existing = self.connection.execute(
                            "SELECT id, unit FROM products WHERE barcode = ? LIMIT 1",
                            (barcode,),
                        ).fetchone()

                        if existing is not None:
                            if normalize_unit(existing["unit"]) != unit:
                                if self._product_has_sales(int(existing["id"])):
                                    raise ValueError(
                                        "Cannot change the unit of a product with sales history."
                                    )
                            self.connection.execute(
                                """
                                UPDATE products
                                SET name = ?, category = ?, buy_price = ?, retail_price = ?, stock = ?, stock_qty = ?, cost_price = ?, selling_price = ?, unit = ?
                                WHERE barcode = ?
                                """,
                                (
                                    name,
                                    category,
                                    buy_price,
                                    retail_price,
                                    stock,
                                    stock,
                                    buy_price,
                                    retail_price,
                                    unit,
                                    barcode,
                                ),
                            )
                        else:
                            self.connection.execute(
                                """
                                INSERT INTO products (
                                    barcode, name, category, buy_price, retail_price, wholesale_price,
                                    stock, stock_qty, cost_price, selling_price, minimum_alert_level, min_stock_alert, unit
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    barcode,
                                    name,
                                    category,
                                    buy_price,
                                    retail_price,
                                    retail_price,
                                    stock,
                                    stock,
                                    buy_price,
                                    retail_price,
                                    0,
                                    5,
                                    unit,
                                ),
                            )
                        imported_count += 1
                    except Exception:
                        skipped_count += 1

            if hasattr(self, "db_manager"):
                self.db_manager.invalidate_catalog_cache()
            self.load_categories()
            self._refresh_product_cache()
            self.load_inventory()
            QMessageBox.information(
                self,
                "Import Complete",
                f"{imported_count} products were imported successfully. {skipped_count} rows were skipped.",
            )
        except Exception as e:
            QMessageBox.critical(
                self,
                "Import Error",
                f"Failed to import Excel file.\nError: {str(e)}\n\nPlease ensure you are using the correct column names.",
            )

    def add_item(self) -> None:
        if not self._database_available():
            return
        self._show_product_dialog()

    def _show_product_dialog(self, product: sqlite3.Row | None = None) -> None:
        dialog = self._create_product_dialog(product)
        try:
            dialog.exec()
        finally:
            self.product_form_fields = {}

    def _save_product(self, dialog: QDialog, product: sqlite3.Row | None = None) -> None:
        if not self._database_available():
            return
        values = self._values()
        if not values["barcode"]:
            if product is None:
                try:
                    values["barcode"] = self._generate_unique_barcode()
                    self.product_form_fields["barcode"].setText(values["barcode"])
                except RuntimeError as exc:
                    QMessageBox.critical(self, "Barcode Error", str(exc))
                    return
        product_id = product["id"] if product is not None else None
        if not self._validate_values(values, product_id):
            return
        try:
            if product is not None and normalize_unit(product["unit"]) != values["unit"]:
                if self._product_has_sales(int(product_id)):
                    QMessageBox.warning(
                        self,
                        "Unit Cannot Be Changed",
                        "This item has sales history. Create a new item if its stock unit must change.",
                    )
                    return
            with self.connection:
                if product_id is None:
                    self.connection.execute(
                        "INSERT INTO products(barcode,name,category,location,brand,supplier_name,supplier_phone,buy_price,retail_price,wholesale_price,stock,minimum_alert_level,min_stock_alert,unit) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (values["barcode"], values["name"], values["category"], values["location"], values["brand"], values["supplier_name"], values["supplier_phone"], values["buy"], values["retail"], values["wholesale"], values["stock"], values["minimum"], values["minimum"], values["unit"]),
                    )
                else:
                    self.connection.execute(
                        "UPDATE products SET barcode=?,name=?,category=?,location=?,brand=?,supplier_name=?,supplier_phone=?,buy_price=?,retail_price=?,wholesale_price=?,stock=?,minimum_alert_level=?,min_stock_alert=?,unit=? WHERE id=?",
                        (values["barcode"] or None, values["name"], values["category"], values["location"], values["brand"], values["supplier_name"], values["supplier_phone"], values["buy"], values["retail"], values["wholesale"], values["stock"], values["minimum"], values["minimum"], values["unit"], product_id),
                    )
            if hasattr(self, "db_manager"):
                self.db_manager.invalidate_catalog_cache()
        except sqlite3.Error as error:
            action = "add" if product_id is None else "update"
            title = "Save Error" if product_id is None else "Update Error"
            QMessageBox.critical(self, title, f"Could not {action} item.\n{error}")
            return
        self.clear_product_form()
        self.load_categories()
        self._refresh_product_cache()
        self.load_inventory()
        dialog.accept()

    def update_selected_item(self) -> None:
        if not self._database_available():
            return
        product_id = self._selected_product_id
        if product_id is None:
            QMessageBox.warning(self, "No Product Selected", "Select an inventory item before updating it.")
            return
        product = self.connection.execute(
            "SELECT * FROM products WHERE id=?",
            (product_id,),
        ).fetchone()
        if product is None:
            QMessageBox.warning(self, "Product Not Found", "The selected inventory item no longer exists.")
            self.clear_product_form()
            return
        self._show_product_dialog(product)

    def delete_selected_item(self) -> None:
        if not self._database_available():
            return
        product_id = self._selected_product_id
        if product_id is None:
            QMessageBox.warning(self, "No Product Selected", "Select an inventory item before deleting it.")
            return
        product = self.connection.execute(
            "SELECT name FROM products WHERE id = ?", (product_id,)
        ).fetchone()
        if product is None:
            QMessageBox.warning(self, "Product Not Found", "The selected inventory item no longer exists.")
            return
        if QMessageBox.question(self, "Move to Recycle Bin", "Move the selected item to the 30-day Recycle Bin?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        if not require_delete_pin(self, self.db_manager):
            return
        try:
            with self.connection:
                soft_delete(
                    self.connection,
                    entity_type="Product",
                    table="products",
                    record_id=product_id,
                    summary=str(product["name"]),
                )
            if hasattr(self, "db_manager"):
                self.db_manager.invalidate_catalog_cache()
        except (sqlite3.Error, ValueError, LookupError) as error:
            QMessageBox.critical(self, "Delete Error", f"Could not delete item.\n{error}")
            return
        self.clear_product_form()
        self.load_categories()
        self._refresh_product_cache()
        self.load_inventory()

    def clear_product_form(self) -> None:
        self.inventory_table.clearSelection()
        self._selected_product_id = None

    def load_alerts(self) -> None:
        if not self._database_available():
            return
        products = self.connection.execute("SELECT * FROM products WHERE stock <= 0 OR (minimum_alert_level > 0 AND stock <= minimum_alert_level) ORDER BY stock ASC, name COLLATE NOCASE").fetchall()
        self._populate_product_table(self.alerts_table, products)

if __name__ == "__main__":
    import sys
    from PySide6.QtWidgets import QApplication
    app = QApplication(sys.argv); window = InventoryWindow(); window.show(); sys.exit(app.exec())
