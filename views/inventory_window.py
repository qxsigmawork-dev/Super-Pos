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
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton,
    QSpinBox, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from utils.auto_select_inputs import install_numeric_input_auto_select
from utils.smart_search import SmartSearchEngine
from utils.whatsapp_service import send_whatsapp_message
from views.ai_bill_scanner import AIBillScannerDialog


class InventoryWindow(QWidget):
    """Live inventory search, CRUD, stock alerts, and syllabus bundles."""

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
            CREATE TABLE IF NOT EXISTS syllabus_bundles (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS syllabus_bundle_items (
                bundle_id INTEGER NOT NULL, product_id INTEGER NOT NULL,
                quantity REAL NOT NULL DEFAULT 1, PRIMARY KEY(bundle_id, product_id),
                FOREIGN KEY(bundle_id) REFERENCES syllabus_bundles(id) ON DELETE CASCADE,
                FOREIGN KEY(product_id) REFERENCES products(id) ON DELETE CASCADE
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
        self.tabs.addTab(self._bundles_tab(), "Syllabus Bundle Creator")
        root.addWidget(self.tabs)
        self.load_syllabus_bundles()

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
        for text, method in (("Clear Form", self.clear_product_form), ("Import Excel", self.import_excel_products)):
            button = QPushButton(text); button.clicked.connect(method)
            buttons.addWidget(button)
        buttons.addStretch(); layout.addWidget(actions)
        form = QFrame(); form.setObjectName("panel"); fields = QGridLayout(form)
        self.product_id_label = QLabel("New Product"); self.product_id_label.setProperty("product_id", None)
        self.barcode_input = QLineEdit(); self.barcode_input.setPlaceholderText("Barcode / Product Code")
        self.item_name_input = QLineEdit(); self.item_name_input.setPlaceholderText("Item name")
        self.category_input = QComboBox(); self.category_input.setEditable(True)
        self.location_input = QLineEdit(); self.location_input.setPlaceholderText("e.g. Rack A-1, Shelf 2")
        self.brand_input = QLineEdit(); self.brand_input.setPlaceholderText("e.g. Dollar, Piano")
        self.supplier_name_input = QLineEdit(); self.supplier_name_input.setPlaceholderText("Supplier name")
        self.supplier_phone_input = QLineEdit(); self.supplier_phone_input.setPlaceholderText("Supplier phone")
        self.buy_price_input = self._number_input(0); self.retail_price_input = self._number_input(0); self.wholesale_price_input = self._number_input(0)
        self.discount_input = self._number_input(0); self.discount_input.setSuffix(" %"); self.discount_input.setSingleStep(0.25)
        self.stock_input = self._number_input(-9999999); self.minimum_alert_input = self._number_input(0)
        self.retail_price_input.valueChanged.connect(self._update_visual_discount)
        self.wholesale_price_input.valueChanged.connect(self._update_visual_discount)
        widgets = [("PRODUCT ID", self.product_id_label), ("BARCODE", self.barcode_input), ("ITEM NAME", self.item_name_input), ("CATEGORY", self.category_input), ("ITEM LOCATION / RACK (OPTIONAL)", self.location_input), ("BRAND", self.brand_input), ("SUPPLIER NAME", self.supplier_name_input), ("SUPPLIER PHONE", self.supplier_phone_input), ("BUY PRICE", self.buy_price_input), ("RETAIL PRICE", self.retail_price_input), ("DISCOUNT %", self.discount_input), ("WHOLESALE PRICE", self.wholesale_price_input), ("CURRENT STOCK", self.stock_input), ("MINIMUM ALERT LEVEL", self.minimum_alert_input)]
        for index, (label, widget) in enumerate(widgets):
            col, row = index % 4, (index // 4) * 2
            fields.addWidget(QLabel(label), row, col); fields.addWidget(widget, row + 1, col)
        layout.addWidget(form)
        return tab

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

    def _bundles_tab(self) -> QWidget:
        tab = QWidget(); layout = QVBoxLayout(tab); layout.setContentsMargins(8, 8, 8, 8); layout.setSpacing(12)
        panel = QFrame(); panel.setObjectName("panel"); header = QHBoxLayout(panel)
        self.bundle_name_input = QLineEdit(); self.bundle_name_input.setPlaceholderText("Bundle name, e.g. Class 5 - Standard Set")
        save = QPushButton("Save Syllabus Bundle"); save.clicked.connect(self.save_syllabus_bundle)
        clear = QPushButton("Clear Selection"); clear.clicked.connect(self.clear_bundle_form)
        header.addWidget(QLabel("BUNDLE NAME")); header.addWidget(self.bundle_name_input, 1); header.addWidget(save); header.addWidget(clear); layout.addWidget(panel)
        info = QLabel("Select the existing books/items and set the required quantity for each."); info.setObjectName("sectionTitle"); layout.addWidget(info)

        saved_panel = QFrame(); saved_panel.setObjectName("panel")
        saved_layout = QVBoxLayout(saved_panel); saved_layout.setSpacing(8)
        saved_label = QLabel("Saved Syllabus Bundles"); saved_label.setObjectName("sectionTitle")
        self.saved_bundles_table = QTableWidget(0, 4)
        self.saved_bundles_table.setHorizontalHeaderLabels(("Bundle Name", "Items", "Created", "Action"))
        self.saved_bundles_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.saved_bundles_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.saved_bundles_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.saved_bundles_table.setShowGrid(True)
        self.saved_bundles_table.verticalHeader().setVisible(False)
        self.saved_bundles_table.itemSelectionChanged.connect(self._load_selected_bundle_from_table)
        saved_layout.addWidget(saved_label)
        saved_layout.addWidget(self.saved_bundles_table)
        layout.addWidget(saved_panel)

        self.bundle_products_table = QTableWidget(0, 5); self.bundle_products_table.setHorizontalHeaderLabels(("Include", "Product ID / Barcode", "Book / Item Name", "Category", "Quantity"))
        self.bundle_products_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.bundle_products_table.setShowGrid(True)
        header_view = self.bundle_products_table.horizontalHeader(); header_view.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.bundle_products_table, 1)
        return tab

    def _product_table(self) -> QTableWidget:
        table = QTableWidget(0, 8); table.setHorizontalHeaderLabels(("Product ID / Barcode", "Item Name", "Category", "Location", "Retail Price", "Wholesale Price", "Current Stock", "Minimum Alert"))
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection); table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers); table.setShowGrid(True); table.verticalHeader().setVisible(False)
        header = table.horizontalHeader(); header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for col in (0, 2, 3, 4, 5, 6, 7): header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        return table

    @staticmethod
    def _number_input(minimum: float) -> QDoubleSpinBox:
        box = QDoubleSpinBox(); box.setRange(minimum, 9_999_999); box.setDecimals(2); return box

    def _update_visual_discount(self, _value: float = 0.0) -> None:
        try:
            retail = float(self.retail_price_input.value())
        except (ValueError, TypeError):
            retail = 0.0
        try:
            wholesale = float(self.wholesale_price_input.value())
        except (ValueError, TypeError):
            wholesale = 0.0
        discount_pct = round(((retail - wholesale) / retail) * 100, 2) if retail > 0 and wholesale > 0 and retail >= wholesale else 0.0
        self.discount_input.setDecimals(1 if discount_pct % 1 else 0)
        self.discount_input.setValue(discount_pct)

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
        current_filter, current_category = self.category_filter.currentText(), self.category_input.currentText()
        categories = [row["category"] for row in self.connection.execute("SELECT DISTINCT category FROM products WHERE TRIM(category) <> '' ORDER BY category COLLATE NOCASE")]
        self.category_filter.blockSignals(True); self.category_filter.clear(); self.category_filter.addItem("All Categories"); self.category_filter.addItems(categories); self.category_filter.setCurrentText(current_filter or "All Categories"); self.category_filter.blockSignals(False)
        self.category_input.clear(); self.category_input.addItems(list(dict.fromkeys(["Stationers", "Sports", "Books", "General", *categories]))); self.category_input.setCurrentText(current_category or "General")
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
            self.supplier_order_table.setItem(row, 1, QTableWidgetItem(f"{float(product['current_stock'] or 0):g}"))
            self.supplier_order_table.setItem(row, 2, QTableWidgetItem(f"{float(product['min_alert'] or 0):g}"))
            quantity_box = QSpinBox(); quantity_box.setRange(1, 9999); quantity_box.setValue(max(1, int(float(product["min_alert"] or 0) * 2)))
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
            quantity = qty_widget.value() if isinstance(qty_widget, QSpinBox) else 0
            if quantity > 0:
                lines.append(f"- {product_name}: {quantity} units")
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
                self.load_bundle_products()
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
        if not self._database_available():
            return
        selected = self.inventory_table.selectionModel().selectedRows()
        if not selected: return
        product_id = self.inventory_table.item(selected[0].row(), 0).data(Qt.ItemDataRole.UserRole)
        product = self.connection.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if not product: return
        self.product_id_label.setText(f"ID: {product['id']}"); self.product_id_label.setProperty("product_id", product["id"])
        self.barcode_input.setText(product["barcode"] or ""); self.item_name_input.setText(product["name"]); self.category_input.setCurrentText(product["category"])
        self.location_input.setText(product["location"] or ""); self.brand_input.setText(product["brand"] or ""); self.supplier_name_input.setText(product["supplier_name"] or ""); self.supplier_phone_input.setText(product["supplier_phone"] or "")
        self.buy_price_input.setValue(float(product["buy_price"])); self.retail_price_input.setValue(float(product["retail_price"])); self.wholesale_price_input.setValue(float(product["wholesale_price"])); self._update_visual_discount(); self.stock_input.setValue(float(product["stock"])); self.minimum_alert_input.setValue(float(product["min_stock_alert"] if "min_stock_alert" in product.keys() else (product["minimum_alert_level"] if "minimum_alert_level" in product.keys() else 0)))

    def _values(self) -> dict:
        return {"barcode": self.barcode_input.text().strip(), "name": self.item_name_input.text().strip(), "category": self.category_input.currentText().strip() or "General", "location": self.location_input.text().strip() or None, "brand": self.brand_input.text().strip(), "supplier_name": self.supplier_name_input.text().strip(), "supplier_phone": self.supplier_phone_input.text().strip(), "buy": self.buy_price_input.value(), "retail": self.retail_price_input.value(), "wholesale": self.wholesale_price_input.value(), "stock": self.stock_input.value(), "minimum": self.minimum_alert_input.value()}

    def _duplicate_barcode(self, barcode: str, excluded_id: int | None = None) -> bool:
        if not self._database_available():
            return False
        if not barcode: return False
        query, args = "SELECT id FROM products WHERE barcode=?", [barcode]
        if excluded_id is not None: query += " AND id != ?"; args.append(excluded_id)
        return self.connection.execute(query, args).fetchone() is not None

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
            f"Sample template saved successfully to:\n{file_path}\n\nUse these exact column names: Barcode, Product Name, Category, Purchase Price, Sale Price, Stock",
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

                        existing = self.connection.execute(
                            "SELECT id FROM products WHERE barcode = ? LIMIT 1",
                            (barcode,),
                        ).fetchone()

                        if existing is not None:
                            self.connection.execute(
                                """
                                UPDATE products
                                SET name = ?, category = ?, buy_price = ?, retail_price = ?, stock = ?, stock_qty = ?, cost_price = ?, selling_price = ?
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
                                    barcode,
                                ),
                            )
                        else:
                            self.connection.execute(
                                """
                                INSERT INTO products (
                                    barcode, name, category, buy_price, retail_price, wholesale_price,
                                    stock, stock_qty, cost_price, selling_price, minimum_alert_level, min_stock_alert
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
        values = self._values()
        if not values["barcode"]:
            try:
                values["barcode"] = self._generate_unique_barcode()
                self.barcode_input.setText(values["barcode"])
            except RuntimeError as exc:
                QMessageBox.critical(self, "Barcode Error", str(exc))
                return
        if not self._validate_values(values): return
        try:
            with self.connection:
                self.connection.execute(
                    "INSERT INTO products(barcode,name,category,location,brand,supplier_name,supplier_phone,buy_price,retail_price,wholesale_price,stock,minimum_alert_level,min_stock_alert) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (values["barcode"], values["name"], values["category"], values["location"], values["brand"], values["supplier_name"], values["supplier_phone"], values["buy"], values["retail"], values["wholesale"], values["stock"], values["minimum"], values["minimum"]) 
                )
            if hasattr(self, "db_manager"):
                self.db_manager.invalidate_catalog_cache()
        except sqlite3.Error as error:
            QMessageBox.critical(self, "Save Error", f"Could not add item.\n{error}")
            return
        self.clear_product_form(); self.load_categories(); self._refresh_product_cache(); self.load_inventory()

    def update_selected_item(self) -> None:
        if not self._database_available():
            return
        product_id = self.product_id_label.property("product_id")
        if product_id is None: QMessageBox.warning(self, "No Product Selected", "Select an inventory item before updating it."); return
        values = self._values()
        if not self._validate_values(values, product_id): return
        try:
            with self.connection: self.connection.execute("UPDATE products SET barcode=?,name=?,category=?,location=?,brand=?,supplier_name=?,supplier_phone=?,buy_price=?,retail_price=?,wholesale_price=?,stock=?,minimum_alert_level=?,min_stock_alert=? WHERE id=?", (values["barcode"] or None, values["name"], values["category"], values["location"], values["brand"], values["supplier_name"], values["supplier_phone"], values["buy"], values["retail"], values["wholesale"], values["stock"], values["minimum"], values["minimum"], product_id))
            if hasattr(self, "db_manager"):
                self.db_manager.invalidate_catalog_cache()
        except sqlite3.Error as error: QMessageBox.critical(self, "Update Error", f"Could not update item.\n{error}"); return
        self.clear_product_form(); self.load_categories(); self._refresh_product_cache(); self.load_inventory()

    def delete_selected_item(self) -> None:
        if not self._database_available():
            return
        product_id = self.product_id_label.property("product_id")
        if product_id is None: QMessageBox.warning(self, "No Product Selected", "Select an inventory item before deleting it."); return
        if QMessageBox.question(self, "Delete Item", "Are you sure you want to permanently delete the selected item?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes: return
        try:
            with self.connection: self.connection.execute("DELETE FROM products WHERE id=?", (product_id,))
            if hasattr(self, "db_manager"):
                self.db_manager.invalidate_catalog_cache()
        except sqlite3.Error as error: QMessageBox.critical(self, "Delete Error", f"Could not delete item.\n{error}"); return
        self.clear_product_form(); self.load_categories(); self._refresh_product_cache(); self.load_inventory()

    def clear_product_form(self) -> None:
        current_category = self.category_input.currentText().strip() or "General"
        self.inventory_table.clearSelection(); self.product_id_label.setText("New Product"); self.product_id_label.setProperty("product_id", None)
        self.barcode_input.clear(); self.item_name_input.clear(); self.category_input.setCurrentText(current_category); self.location_input.clear(); self.brand_input.clear(); self.supplier_name_input.clear(); self.supplier_phone_input.clear()
        for box in (self.buy_price_input, self.retail_price_input, self.wholesale_price_input, self.stock_input, self.minimum_alert_input): box.setValue(0)
        self.barcode_input.setFocus()

    def load_alerts(self) -> None:
        if not self._database_available():
            return
        products = self.connection.execute("SELECT * FROM products WHERE stock <= 0 OR (minimum_alert_level > 0 AND stock <= minimum_alert_level) ORDER BY stock ASC, name COLLATE NOCASE").fetchall()
        self._populate_product_table(self.alerts_table, products)

    def load_bundle_products(self) -> None:
        if not self._database_available():
            return
        selected = {}
        for row in range(self.bundle_products_table.rowCount()):
            checkbox, product = self.bundle_products_table.item(row, 0), self.bundle_products_table.item(row, 1)
            if checkbox and checkbox.checkState() == Qt.CheckState.Checked: selected[product.data(Qt.ItemDataRole.UserRole)] = self.bundle_products_table.cellWidget(row, 4).value()
        products = self.connection.execute("SELECT id,barcode,name,category FROM products ORDER BY name COLLATE NOCASE").fetchall(); self.bundle_products_table.setRowCount(0)
        for product in products:
            row = self.bundle_products_table.rowCount(); self.bundle_products_table.insertRow(row)
            include = QTableWidgetItem(); include.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable); include.setCheckState(Qt.CheckState.Checked if product["id"] in selected else Qt.CheckState.Unchecked)
            code = QTableWidgetItem(product["barcode"] or f"ID-{product['id']}"); code.setData(Qt.ItemDataRole.UserRole, product["id"])
            quantity = self._number_input(0.01); quantity.setValue(selected.get(product["id"], 1))
            self.bundle_products_table.setItem(row, 0, include); self.bundle_products_table.setItem(row, 1, code); self.bundle_products_table.setItem(row, 2, QTableWidgetItem(product["name"])); self.bundle_products_table.setItem(row, 3, QTableWidgetItem(product["category"])); self.bundle_products_table.setCellWidget(row, 4, quantity)

    def load_syllabus_bundles(self) -> None:
        if not self._database_available() or not hasattr(self, "saved_bundles_table"):
            return
        rows = self.connection.execute("SELECT id, name, created_at FROM syllabus_bundles ORDER BY created_at DESC, name COLLATE NOCASE").fetchall()
        self.saved_bundles_table.setRowCount(0)
        for bundle in rows:
            row = self.saved_bundles_table.rowCount(); self.saved_bundles_table.insertRow(row)
            item_count = self.connection.execute("SELECT COUNT(*) AS count FROM syllabus_bundle_items WHERE bundle_id=?", (bundle["id"],)).fetchone()["count"]
            name_item = QTableWidgetItem(bundle["name"])
            name_item.setData(Qt.ItemDataRole.UserRole, bundle["id"])
            self.saved_bundles_table.setItem(row, 0, name_item)
            self.saved_bundles_table.setItem(row, 1, QTableWidgetItem(str(item_count)))
            self.saved_bundles_table.setItem(row, 2, QTableWidgetItem(bundle["created_at"]))
            
            delete_button = QPushButton("Delete")
            delete_button.setObjectName("dangerButton")
            delete_button.clicked.connect(lambda _, b_id=bundle["id"]: self.delete_syllabus_bundle(b_id))
            self.saved_bundles_table.setCellWidget(row, 3, delete_button)

        self.saved_bundles_table.resizeColumnsToContents()

    def delete_syllabus_bundle(self, bundle_id: int) -> None:
        if not self._database_available():
            return
        
        bundle_name = self.connection.execute("SELECT name FROM syllabus_bundles WHERE id=?", (bundle_id,)).fetchone()["name"]
        if QMessageBox.question(self, "Delete Syllabus Bundle", f"Are you sure you want to delete the syllabus bundle '{bundle_name}'?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
            
        try:
            with self.connection:
                self.connection.execute("DELETE FROM syllabus_bundles WHERE id=?", (bundle_id,))
        except sqlite3.Error as error:
            QMessageBox.critical(self, "Delete Error", f"Could not delete syllabus bundle.\n{error}")
            return
            
        self.load_syllabus_bundles()
        self.clear_bundle_form()
        QMessageBox.information(self, "Bundle Deleted", f"Syllabus bundle '{bundle_name}' has been deleted successfully.")

    def _load_selected_bundle_from_table(self) -> None:
        if not self._database_available() or not hasattr(self, "saved_bundles_table"):
            return
        selected_rows = self.saved_bundles_table.selectionModel().selectedRows()
        if not selected_rows:
            return
        bundle_id = self.saved_bundles_table.item(selected_rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)
        bundle_items = self.connection.execute("SELECT product_id, quantity FROM syllabus_bundle_items WHERE bundle_id=?", (bundle_id,)).fetchall()
        selected_quantities = {row["product_id"]: float(row["quantity"]) for row in bundle_items}
        self.bundle_name_input.setText(self.connection.execute("SELECT name FROM syllabus_bundles WHERE id=?", (bundle_id,)).fetchone()["name"])
        for row in range(self.bundle_products_table.rowCount()):
            product_id = self.bundle_products_table.item(row, 1).data(Qt.ItemDataRole.UserRole)
            is_selected = product_id in selected_quantities
            self.bundle_products_table.item(row, 0).setCheckState(Qt.CheckState.Checked if is_selected else Qt.CheckState.Unchecked)
            if is_selected:
                self.bundle_products_table.cellWidget(row, 4).setValue(selected_quantities[product_id])
            else:
                self.bundle_products_table.cellWidget(row, 4).setValue(1)

    def save_syllabus_bundle(self) -> None:
        if not self._database_available():
            return
        name = self.bundle_name_input.text().strip()
        if not name: QMessageBox.warning(self, "Bundle Name Required", "Enter a name for the syllabus bundle."); return
        items = [(self.bundle_products_table.item(row, 1).data(Qt.ItemDataRole.UserRole), self.bundle_products_table.cellWidget(row, 4).value()) for row in range(self.bundle_products_table.rowCount()) if self.bundle_products_table.item(row, 0).checkState() == Qt.CheckState.Checked]
        if not items: QMessageBox.warning(self, "Books Required", "Select at least one existing book or item for this bundle."); return
        try:
            with self.connection:
                existing = self.connection.execute("SELECT id FROM syllabus_bundles WHERE name=?", (name,)).fetchone()
                bundle_id = existing["id"] if existing else self.connection.execute("INSERT INTO syllabus_bundles(name) VALUES(?)", (name,)).lastrowid
                if existing: self.connection.execute("DELETE FROM syllabus_bundle_items WHERE bundle_id=?", (bundle_id,))
                self.connection.executemany("INSERT INTO syllabus_bundle_items(bundle_id,product_id,quantity) VALUES(?,?,?)", [(bundle_id, product_id, quantity) for product_id, quantity in items])
        except sqlite3.Error as error: QMessageBox.critical(self, "Bundle Save Error", f"Could not save syllabus bundle.\n{error}"); return
        self.load_syllabus_bundles()
        QMessageBox.information(self, "Bundle Saved", f'"{name}" has been saved successfully.'); self.clear_bundle_form()

    def clear_bundle_form(self) -> None:
        self.bundle_name_input.clear()
        for row in range(self.bundle_products_table.rowCount()): self.bundle_products_table.item(row, 0).setCheckState(Qt.CheckState.Unchecked); self.bundle_products_table.cellWidget(row, 4).setValue(1)


if __name__ == "__main__":
    import sys
    from PySide6.QtWidgets import QApplication
    app = QApplication(sys.argv); window = InventoryWindow(); window.show(); sys.exit(app.exec())
