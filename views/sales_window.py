"""Sales and billing counter for Super Stationers & Sports.

The widget accepts either an existing sqlite3.Connection or a database path::

    counter = SalesWindow("super_pos.db")

It deliberately permits stock to become negative.  This is important for a
busy counter: stock discrepancies are dealt with later, never by blocking a
sale at the till.
"""
from __future__ import annotations

import html
import json
import os
import re
import sqlite3
import sys
import urllib.parse
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from views.a5_invoice_printer import print_a5_invoice
from views.thermal_printer import print_thermal_receipt
from utils.db_path_resolver import get_resource_path

try:
    from PySide6.QtCore import QObject, Signal, Slot, Qt, QEvent, QTimer, QThread
    from PySide6.QtGui import QPageSize, QTextDocument
    from PySide6.QtPrintSupport import QPrintDialog, QPrinter
    from PySide6.QtWidgets import (
        QAbstractItemView, QApplication, QButtonGroup, QComboBox, QCompleter, QDialog, QDialogButtonBox,
        QFormLayout, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
        QLineEdit, QMessageBox, QPushButton, QRadioButton, QStyledItemDelegate,
        QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QMenu, QAbstractSpinBox, QDoubleSpinBox,
        QInputDialog,
    )
    from PySide6.QtGui import QAction, QKeySequence
except ImportError:
    from PyQt6.QtCore import QObject, Signal, Slot, Qt, QEvent, QTimer, QThread
    from PyQt6.QtGui import QPageSize, QTextDocument
    from PyQt6.QtPrintSupport import QPrintDialog, QPrinter
    from PyQt6.QtWidgets import (
        QAbstractItemView, QApplication, QButtonGroup, QComboBox, QDialog, QDialogButtonBox,
        QFormLayout, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
        QLineEdit, QMessageBox, QPushButton, QRadioButton, QStyledItemDelegate,
        QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QMenu,
        QInputDialog,
    )
    from PyQt6.QtGui import QAction, QKeySequence

from utils.auto_select_inputs import enable_auto_select, install_numeric_input_auto_select
from utils.hardware_manager import HardwareManager
from utils.payment_breakdown import resolve_payment_breakdown
from utils.printer import SuperPOSPrinter
from sound_service import play_sale_complete_sound


WALK_IN_ID = 0
HEADERS = ("Barcode", "Item Name", "Unit Price", "Quantity", "Discount %", "Total")


def _format_whatsapp_phone_number(phone: Any) -> str | None:
    """Normalize a local phone number to the WhatsApp format used by wa.me."""
    if phone is None:
        return None
    digits = "".join(ch for ch in str(phone) if ch.isdigit())
    if not digits:
        return None
    if len(digits) == 10 and digits.startswith("3"):
        return f"92{digits}"
    if len(digits) == 11 and digits.startswith("03"):
        return f"92{digits[1:]}"
    if len(digits) == 12 and digits.startswith("923"):
        return digits
    return None


class AutoWhatsAppWorker(QObject):
    """Silent background send for credit-sale khata reminders."""
    finished = Signal()

    def __init__(self, customer_name: str, phone: Any, bill_amount: float, total_balance: float):
        super().__init__()
        self.customer_name = customer_name or "Customer"
        self.phone = phone
        self.bill_amount = float(bill_amount or 0.0)
        self.total_balance = float(total_balance or 0.0)

    @Slot()
    def send(self):
        try:
            formatted_phone = _format_whatsapp_phone_number(self.phone)
            if not formatted_phone:
                return
            message = (
                f"Muhtaram {self.customer_name}, Super Stationers se aap ki aaj ki khareedari: "
                f"Rs. {self.bill_amount:,.0f}. Kul Naya Baqaya: Rs. {self.total_balance:,.0f}. Shukriya!"
            )
            url = f"https://web.whatsapp.com/send?phone={formatted_phone}&text={urllib.parse.quote(message)}"
            webbrowser.open(url, new=2, autoraise=False)
        finally:
            self.finished.emit()


class WholesaleDiscountDelegate(QStyledItemDelegate):
    def __init__(self, parent_window: "SalesWindow", table: QTableWidget):
        super().__init__(table)
        self.parent_window = parent_window
        self.table = table

    def createEditor(self, parent, option, index):
        editor = super().createEditor(parent, option, index)
        if hasattr(editor, "selectAll"):
            QTimer.singleShot(0, editor.selectAll)
        return editor

    def eventFilter(self, editor, event):
        if event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab):
                current_index = self.table.currentIndex()
                if not current_index.isValid():
                    return super().eventFilter(editor, event)

                current_row = current_index.row()
                current_col = current_index.column()
                self.commitData.emit(editor)
                self.closeEditor.emit(editor, QStyledItemDelegate.NoHint)

                next_col = current_col
                next_row = current_row
                editable_columns = [2, 3, 4]

                if current_col not in editable_columns:
                    next_col = editable_columns[0]
                else:
                    current_pos = editable_columns.index(current_col)
                    if event.key() == Qt.Key.Key_Tab:
                        if current_pos < len(editable_columns) - 1:
                            next_col = editable_columns[current_pos + 1]
                        else:
                            next_col = editable_columns[0]
                            next_row = current_row + 1
                    else:
                        if current_pos < len(editable_columns) - 1:
                            next_col = editable_columns[current_pos + 1]
                        else:
                            next_col = editable_columns[0]
                            next_row = current_row + 1

                if self.parent_window.wholesale_radio.isChecked() and current_col == 4:
                    next_row = current_row + 1
                    next_col = editable_columns[0]

                if next_row < self.table.rowCount():
                    next_index = self.table.model().index(next_row, next_col)
                    self.table.setCurrentIndex(next_index)
                    self.table.edit(next_index)
                else:
                    self.parent_window.focus_process_button()
                return True
        return super().eventFilter(editor, event)


class DiscountNavigationTable(QTableWidget):
    def __init__(self, rows: int, columns: int, parent_window: "SalesWindow" | None = None):
        super().__init__(rows, columns)
        self.parent_window = parent_window
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)

    def keyPressEvent(self, event):
        if self.parent_window and self.parent_window.wholesale_radio.isChecked():
            current_col = self.currentColumn()
            current_row = self.currentRow()
            if current_col == 4 and current_row >= 0 and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Down):
                next_row = current_row + 1
                if next_row < self.rowCount():
                    self.setCurrentCell(next_row, 4)
                    self.editItem(self.item(next_row, 4))
                else:
                    self.parent_window.focus_process_button()
                return
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            if self.parent_window is not None:
                self.parent_window.remove_selected_cart_item()
                return
        super().keyPressEvent(event)

    def _show_context_menu(self, pos):
        menu = QMenu(self)
        remove_action = menu.addAction("Remove Item")
        action = menu.exec(self.mapToGlobal(pos))
        if action is remove_action and self.parent_window is not None:
            self.parent_window.remove_selected_cart_item()


class SalesWindow(QWidget):
    """A complete counter screen with simple, transaction-safe SQLite writes."""

    def __init__(self, user_info: dict, database: str | Path | sqlite3.Connection = None, parent=None):
        super().__init__(parent)
        install_numeric_input_auto_select()
        self.user_info = user_info
        self.printer = SuperPOSPrinter(parent=self)
        self.hw_manager = HardwareManager()
        if database is None:
            database = get_resource_path("super_pos.db")
        self.connection = database if isinstance(database, sqlite3.Connection) else sqlite3.connect(str(database))
        self.connection.row_factory = sqlite3.Row
        self.connection.create_function("ACRONYM", 1, lambda s: "" if s is None else "".join(w[0].lower() for w in str(s).split() if w))
        self._editing_cart = False
        self._ensure_schema()
        self._build_ui()
        self.barcode_buffer = ""
        self.last_key_time = datetime.now()
        self.barcode_submit_timer = QTimer(self)
        self.barcode_submit_timer.setSingleShot(True)
        self.barcode_submit_timer.timeout.connect(self._auto_submit_barcode)
        QApplication.instance().installEventFilter(self)
        self.load_customers()
        self.barcode_input.setFocus()

    # ==================== HOLD BILL / PARK SALE FUNCTIONALITY ====================
    
    def _create_shortcut(self, key: Qt.Key, slot) -> QAction:
        """Create a keyboard shortcut action."""
        action = QAction(self)
        action.setShortcut(QKeySequence(key))
        action.triggered.connect(slot)
        return action

    def _create_shortcut_sequence(self, sequence: str, slot) -> QAction:
        """Create a complex key-sequence shortcut action."""
        action = QAction(self)
        action.setShortcut(QKeySequence(sequence))
        action.triggered.connect(slot)
        return action

    def hold_bill(self) -> None:
        """Hold/park the current bill for later recall."""
        # Check if cart is empty
        if self.cart.rowCount() == 0:
            QMessageBox.warning(self, "Hold Bill", "Cart is empty. Nothing to hold.")
            return
        
        # Get customer name
        if self.customer_type_combo.currentData():
            default_customer = self.khata_customer_combo.currentText().strip()
        else:
            default_customer = self.walk_in_name_input.text().strip()
        
        if not default_customer:
            default_customer = f"Customer {datetime.now().strftime('%H:%M:%S')}"
        
        # Prompt for customer name/note
        name, ok = QInputDialog.getText(
            self, "Hold Bill", "Customer Name / Note:", 
            text=default_customer
        )
        if not ok or not name.strip():
            return
        
        # Serialize cart data to JSON
        cart_items = []
        total_items = 0
        total_amount = 0.0
        
        for row in range(self.cart.rowCount()):
            product_id = self.cart.item(row, 0).data(Qt.ItemDataRole.UserRole)
            name_item = self.cart.item(row, 1).text()
            qty = self._number(self.cart.item(row, 3))
            price = self._number(self.cart.item(row, 2))
            discount_item = self.cart.item(row, 4)
            discount_pct = float(discount_item.text().replace("%", "")) if discount_item else 0.0
            total = self._number(self.cart.item(row, 5))
            barcode_item = self.cart.item(row, 6)
            barcode = barcode_item.text() if barcode_item else ""
            
            cart_items.append({
                'product_id': product_id,
                'name': name_item,
                'qty': qty,
                'price': price,
                'discount_percent': discount_pct,
                'total': total,
                'barcode': barcode,
            })
            total_items += qty
            total_amount += total
        
        import json
        cart_json = json.dumps(cart_items)
        
        # Save to database
        try:
            with self.connection:
                self.connection.execute(
                    "INSERT INTO held_sales(customer_name, total_items, total_amount, cart_data, held_at) VALUES(?, ?, ?, ?, ?)",
                    (name.strip(), int(total_items), float(total_amount), cart_json, datetime.now().isoformat())
                )
            
            # Clear cart and reset
            self.cart.setRowCount(0)
            self.barcode_input.clear()
            self.search_input.clear()
            self.paid_amount_input.setValue(0.0)
            self.retail_bill_discount_input.clear()
            self.update_totals()
            
            # Update held bills counter
            self._update_held_bills_count()
            
            QMessageBox.information(self, "Bill Held", f"Bill for '{name.strip()}' has been held successfully.")
            self.barcode_input.setFocus()
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to hold bill: {e}")

    def _update_held_bills_count(self) -> None:
        """Update the badge counter on Held Bills button."""
        try:
            count = self.connection.execute("SELECT COUNT(*) FROM held_sales").fetchone()[0]
            self.btn_held_bills.setText(f"📋 Held Bills ({count})")
        except Exception as e:
            print(f"Error updating held bills count: {e}")

    def show_held_bills_dialog(self) -> None:
        """Show dialog with list of held bills."""
        try:
            held_bills = self.connection.execute(
                "SELECT id, customer_name, total_items, total_amount, held_at FROM held_sales ORDER BY held_at DESC"
            ).fetchall()
            
            dialog = HeldBillsDialog(self, held_bills, self.connection)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                # Check if a bill was resumed
                resumed_data = dialog.get_resumed_data()
                if resumed_data:
                    self._restore_bill(resumed_data)
                
                # Refresh counter
                self._update_held_bills_count()
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to load held bills: {e}")

    def _restore_bill(self, cart_items: list[dict]) -> None:
        """Restore a held bill's cart items."""
        try:
            # Clear current cart
            self.cart.setRowCount(0)
            self.barcode_input.clear()
            self.search_input.clear()
            self.paid_amount_input.setValue(0.0)
            self.retail_bill_discount_input.clear()
            
            # Add items from held bill
            for item_data in cart_items:
                product_id = item_data.get('product_id')
                if product_id:
                    product = self.connection.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
                    if product:
                        self.add_product(product, item_data.get('qty', 1))
                        # Apply discount if it exists
                        if item_data.get('discount_percent', 0) > 0:
                            last_row = self.cart.rowCount() - 1
                            self.cart.item(last_row, 4).setText(f"{item_data['discount_percent']:.1f}%")
                            self.recalculate_row(self.cart.item(last_row, 4))
            
            self.update_totals()
            QMessageBox.information(self, "Bill Restored", "Held bill has been restored to the cart.")
            self.barcode_input.setFocus()
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to restore bill: {e}")

    def closeEvent(self, event):
        """Release global hooks and the SQLite handle before Qt deletes us."""
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        connection = getattr(self, "connection", None)
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                pass
            self.connection = None
        event.accept()
        self.deleteLater()

    def showEvent(self, event):
        super().showEvent(event)
        self.activateWindow()
        self.barcode_input.setFocus()

    def eventFilter(self, obj, event):
        """Captures rapid key presses from a barcode scanner when this window is active."""
        focused_widget = QApplication.focusWidget()
        if event.type() == QEvent.Type.KeyPress and QApplication.activeWindow() is self:
            if self.search_input.hasFocus() or self.walk_in_name_input.hasFocus() or self.khata_customer_combo.hasFocus() or self.paid_amount_input.hasFocus():
                return super().eventFilter(obj, event)
            if focused_widget is not None and focused_widget is not self.barcode_input and isinstance(focused_widget, QLineEdit):
                return super().eventFilter(obj, event)
            if focused_widget is not None and focused_widget is not self.barcode_input and isinstance(focused_widget, QAbstractSpinBox):
                return super().eventFilter(obj, event)

            if event.text() and event.text().isprintable():
                self.barcode_input.insert(event.text())
                self.barcode_submit_timer.start(150)
                return True
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                barcode = self.barcode_input.text().strip()
                if len(barcode) > 3:
                    self.add_barcode()
                    return True
                self.barcode_submit_timer.stop()
        return super().eventFilter(obj, event)

    # ---------------------------- database setup ----------------------------
    def _ensure_schema(self) -> None:
        """Create a small default schema; harmless when tables already exist."""
        cursor = self.connection.cursor()
        cursor.executescript("""
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY, barcode TEXT UNIQUE, name TEXT NOT NULL,
                category TEXT,
                retail_price REAL NOT NULL DEFAULT 0, wholesale_price REAL NOT NULL DEFAULT 0,
                buy_price REAL NOT NULL DEFAULT 0,
                stock REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS customers (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, prefix_code TEXT UNIQUE, is_khata INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS invoice_counters (counter_key TEXT PRIMARY KEY, last_number INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS customer_ledger (
                id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL, transaction_date TEXT NOT NULL,
                invoice_no TEXT, debit REAL NOT NULL DEFAULT 0, credit REAL NOT NULL DEFAULT 0, note TEXT
            );
            CREATE TABLE IF NOT EXISTS sales (
                id INTEGER PRIMARY KEY, invoice_no TEXT NOT NULL UNIQUE, customer_id INTEGER,
                customer_name TEXT,
                is_khata INTEGER NOT NULL DEFAULT 0, billing_mode TEXT NOT NULL,
                gross_total REAL NOT NULL, cart_discount REAL NOT NULL, net_total REAL NOT NULL,
                printed_format TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sale_items (
                id INTEGER PRIMARY KEY, sale_id INTEGER NOT NULL, product_id INTEGER,
                barcode TEXT, item_name TEXT NOT NULL, unit_price REAL NOT NULL,
                quantity REAL NOT NULL, discount REAL NOT NULL, total REAL NOT NULL,
                cost_price REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS held_sales (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_name TEXT,
                total_items INTEGER NOT NULL DEFAULT 0,
                total_amount REAL NOT NULL DEFAULT 0,
                cart_data TEXT NOT NULL,
                held_at TEXT NOT NULL
            );
        """)
        
        # Add columns if they don't exist
        sales_columns = {row["name"] for row in cursor.execute("PRAGMA table_info(sales)")}
        if "customer_name" not in sales_columns:
            cursor.execute("ALTER TABLE sales ADD COLUMN customer_name TEXT")
        if "cashier_username" not in sales_columns:
            cursor.execute("ALTER TABLE sales ADD COLUMN cashier_username TEXT")
        if "paid_amount" not in sales_columns:
            cursor.execute("ALTER TABLE sales ADD COLUMN paid_amount REAL DEFAULT 0")
        if "credit_amount" not in sales_columns:
            cursor.execute("ALTER TABLE sales ADD COLUMN credit_amount REAL DEFAULT 0")

        product_columns = {row["name"] for row in cursor.execute("PRAGMA table_info(products)")}
        if "buy_price" not in product_columns:
            cursor.execute("ALTER TABLE products ADD COLUMN buy_price REAL NOT NULL DEFAULT 0")
        if "category" not in product_columns:
            cursor.execute("ALTER TABLE products ADD COLUMN category TEXT")

        sale_item_columns = {row["name"] for row in cursor.execute("PRAGMA table_info(sale_items)")}
        if "cost_price" not in sale_item_columns:
            cursor.execute("ALTER TABLE sale_items ADD COLUMN cost_price REAL NOT NULL DEFAULT 0")
        if "discount_percent" not in sale_item_columns:
            cursor.execute("ALTER TABLE sale_items ADD COLUMN discount_percent REAL NOT NULL DEFAULT 0")
        
        customer_columns = {row["name"] for row in cursor.execute("PRAGMA table_info(customers)")}
        if "prefix_code" not in customer_columns:
            cursor.execute("ALTER TABLE customers ADD COLUMN prefix_code TEXT")
        if "current_balance" not in customer_columns:
            cursor.execute("ALTER TABLE customers ADD COLUMN current_balance REAL NOT NULL DEFAULT 0")
        if "balance" not in customer_columns:
            cursor.execute("ALTER TABLE customers ADD COLUMN balance REAL NOT NULL DEFAULT 0")

        ledger_columns = {row["name"] for row in cursor.execute("PRAGMA table_info(customer_ledger)")}
        if "description" not in ledger_columns:
            cursor.execute("ALTER TABLE customer_ledger ADD COLUMN description TEXT")
        
        self._assign_customer_prefixes()
        self.connection.commit()

    # ------------------------------- interface ------------------------------
    def _build_ui(self) -> None:
        self.setWindowTitle("Sales & Billing Counter | Super Stationers & Sports")
        self.setMinimumSize(1050, 680)
        self.setStyleSheet("""
            QWidget { background:#F8FAFC; color:#1E293B; font-family:'Segoe UI'; font-size:13px; }
            QFrame#panel { background:#FFFFFF; border:1px solid #E2E8F0; border-radius:10px; }
            QLabel#title { color:#2563EB; font-size:24px; font-weight:700; letter-spacing:1px; }
            QLabel#amount { color:#0F172A; font-size:19px; font-weight:700; }
            QLineEdit, QComboBox { background:#FFFFFF; border:1px solid #94A3B8; border-radius:5px; padding:8px; color:#1E293B; font-weight:600; }
            QLineEdit:focus, QComboBox:focus { border:2px solid #2563EB; background:#FFFFFF; }
            QComboBox QAbstractItemView { background:#FFFFFF; color:#1E293B; selection-background-color:#DBEAFE; }
            QTableWidget { background:#FFFFFF; border:1px solid #E2E8F0; gridline-color:#94A3B8; color:#0F172A; alternate-background-color:#F1F5F9; }
            QTableWidget::item { padding:8px; border:1px solid #F1F5F9; }
            QTableWidget::item:alternate { background-color:#F1F5F9; }
            QHeaderView::section { background:#1E3A8A; color:#FFFFFF; border:0; padding:12px; font-weight:700; height:35px; }
            QPushButton { background:#2563EB; color:#FFFFFF; border:1px solid #2563EB; border-radius:6px; padding:9px 14px; font-weight:700; }
            QPushButton:hover { background:#1D4ED8; } QPushButton#checkout { background:#1D4ED8; font-size:14px; }
            QPushButton#danger { background:#DC2626; border-color:#B91C1C; }
            QRadioButton { spacing:6px; } QRadioButton::indicator:checked { background:#2563EB; border:2px solid #2563EB; border-radius:7px; }
        """)
        root = QVBoxLayout(self); root.setContentsMargins(18, 16, 18, 18); root.setSpacing(12)
        title = QLabel("SALES & BILLING COUNTER  //  SUPER STATIONERS & SPORTS"); title.setObjectName("title"); root.addWidget(title)

        controls = QFrame(); controls.setObjectName("panel"); grid = QGridLayout(controls); grid.setContentsMargins(14, 12, 14, 12)
        self.barcode_input = QLineEdit(); self.barcode_input.setPlaceholderText("Fast barcode scan — scan a barcode to add")
        self.barcode_input.returnPressed.connect(self.add_barcode)
        self.barcode_input.textChanged.connect(self._on_barcode_text_changed)
        self.search_input = QLineEdit(); self.search_input.setPlaceholderText("Search item by name or barcode…")
        self.search_input.textChanged.connect(self.update_search_results)
        self.search_results = QComboBox(); self.search_results.setMinimumWidth(260); self.search_results.activated.connect(self.add_selected_search_item)
        self.retail_radio, self.wholesale_radio = QRadioButton("Retail"), QRadioButton("Wholesale")
        self.retail_radio.setChecked(True); self.mode_group = QButtonGroup(self); self.mode_group.addButton(self.retail_radio); self.mode_group.addButton(self.wholesale_radio)
        self.retail_radio.toggled.connect(self._billing_mode_changed)
        self.customer_type_combo = QComboBox()
        self.customer_type_combo.addItem("Walk-in Customer", False)
        self.customer_type_combo.addItem("Khata Customer", True)
        self.customer_type_combo.currentIndexChanged.connect(self._customer_type_changed)
        self.walk_in_name_input = QLineEdit(); self.walk_in_name_input.setPlaceholderText("Enter walk-in customer's name")
        self.khata_customer_combo = QComboBox(); self.khata_customer_combo.setPlaceholderText("Select Khata account")
        self.khata_customer_combo.setEditable(True)
        self.khata_customer_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        completer = self.khata_customer_combo.completer()
        if completer is not None:
            completer.setFilterMode(Qt.MatchFlag.MatchContains)
            completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.lbl_khata_warning = QLabel("")
        self.lbl_khata_warning.setVisible(False)
        self.lbl_khata_warning.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.khata_customer_combo.currentIndexChanged.connect(self._refresh_khata_warning)
        self.customer_type_combo.currentIndexChanged.connect(self._refresh_khata_warning)
        customer_layout = QVBoxLayout(); customer_layout.setContentsMargins(0, 0, 0, 0); customer_layout.setSpacing(4)
        customer_layout.addWidget(self.customer_type_combo); customer_layout.addWidget(self.walk_in_name_input); customer_layout.addWidget(self.khata_customer_combo); customer_layout.addWidget(self.lbl_khata_warning)
        grid.addWidget(QLabel("FAST BARCODE"), 0, 0); grid.addWidget(self.barcode_input, 1, 0)
        grid.addWidget(QLabel("SMART LIVE SEARCH"), 0, 1); grid.addWidget(self.search_input, 1, 1); grid.addWidget(self.search_results, 1, 2)
        modes = QHBoxLayout(); modes.addWidget(self.retail_radio); modes.addWidget(self.wholesale_radio); modes.addStretch()
        grid.addWidget(QLabel("BILLING MODE"), 0, 3); grid.addLayout(modes, 1, 3)
        grid.addWidget(QLabel("CUSTOMER / KHATA"), 0, 4); grid.addLayout(customer_layout, 1, 4)
        root.addWidget(controls)

        toolbar = QHBoxLayout(); remove = QPushButton("Remove Selected Row"); remove.setObjectName("danger"); remove.clicked.connect(self.remove_selected_cart_item)
        custom_item = QPushButton("➕ Add Custom Item"); custom_item.clicked.connect(self.open_custom_item_dialog)
        self.btn_hold_bill = QPushButton("💾 Hold Bill (F6)"); self.btn_hold_bill.clicked.connect(self.hold_bill)
        self.btn_held_bills = QPushButton("📋 Held Bills (0)"); self.btn_held_bills.clicked.connect(self.show_held_bills_dialog)
        toolbar.addWidget(remove); toolbar.addWidget(custom_item); toolbar.addWidget(self.btn_hold_bill); toolbar.addWidget(self.btn_held_bills); toolbar.addStretch(); root.addLayout(toolbar)
        self.cart = DiscountNavigationTable(0, len(HEADERS), parent_window=self)
        self.cart.setHorizontalHeaderLabels(HEADERS)
        self.cart.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.cart.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.cart.setTabKeyNavigation(True)
        self.cart.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed)
        self.cart.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for col in (0, 2, 3, 4, 5): self.cart.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.cart.itemChanged.connect(self.recalculate_row)
        self.cart.setItemDelegate(WholesaleDiscountDelegate(self, self.cart))
        root.addWidget(self.cart, 1)

        totals = QFrame(); totals.setObjectName("panel"); bottom = QHBoxLayout(totals); bottom.setContentsMargins(14, 10, 14, 10)
        self.gross_label = QLabel("Gross: Rs 0.00"); self.discount_label = QLabel("Cart Discount: Rs 0.00"); self.net_label = QLabel("Net: Rs 0.00")
        for label in (self.gross_label, self.discount_label, self.net_label): label.setObjectName("amount"); bottom.addWidget(label)
        self.retail_bill_discount_input = enable_auto_select(QLineEdit()); self.retail_bill_discount_input.setPlaceholderText("Total Bill Discount (Rs.)"); self.retail_bill_discount_input.setMaximumWidth(190); self.retail_bill_discount_input.textChanged.connect(self.update_totals)
        self.paid_amount_input = QDoubleSpinBox(); self.paid_amount_input.setRange(0, 999999); self.paid_amount_input.setDecimals(2); self.paid_amount_input.setPrefix("Paid: Rs "); self.paid_amount_input.setMaximumWidth(220); self.paid_amount_input.valueChanged.connect(self.update_remaining_balance)
        self.remaining_balance_label = QLabel("Remaining: Rs 0.00"); self.remaining_balance_label.setObjectName("amount")
        bottom.addWidget(self.retail_bill_discount_input); bottom.addWidget(self.paid_amount_input); bottom.addWidget(self.remaining_balance_label); bottom.addStretch(); 
        thermal = QPushButton("[ Print Thermal Receipt ]"); thermal.setObjectName("checkout"); thermal.clicked.connect(lambda: self.checkout("thermal"))
        a5 = QPushButton("[ Print A5 Invoice ]"); a5.setObjectName("checkout"); a5.clicked.connect(lambda: self.checkout("a5")); 
        self.process_button = thermal
        bottom.addWidget(thermal); bottom.addWidget(a5)
        root.addWidget(totals)
        self._billing_mode_changed()
        self._customer_type_changed()
        
        # Register keyboard shortcuts
        self.addAction(self._create_shortcut(Qt.Key.Key_F6, self.hold_bill))
        self.addAction(self._create_shortcut(Qt.Key.Key_F7, self.show_held_bills_dialog))
        self.addAction(self._create_shortcut_sequence("Ctrl+Return", lambda: self.checkout("thermal")))
        self.addAction(self._create_shortcut_sequence("Ctrl+Enter", lambda: self.checkout("thermal")))
        self.addAction(self._create_shortcut_sequence("F5", lambda: self.checkout("thermal")))

        self.activateWindow()
        self.barcode_input.setFocus()
        
        # Update held bills counter
        self._update_held_bills_count()

    # ----------------------------- cart functions ----------------------------
    def price_column(self) -> str: return "retail_price"

    def _wholesale_discount_percent(self, retail_price: float, wholesale_price: float) -> float:
        if retail_price > 0:
            return max(0.0, ((retail_price - wholesale_price) / retail_price) * 100)
        return 0.0

    def _is_stationery_category(self, category: str | None) -> bool:
        return str(category or "").strip().lower() == "stationery"

    def _is_stationery_row(self, row: int) -> bool:
        if not getattr(self, "connection", None):
            return False
        item = self.cart.item(row, 0)
        if not item:
            return False
        product_id = item.data(Qt.ItemDataRole.UserRole)
        if product_id is None:
            return False
        product = self.connection.execute("SELECT category FROM products WHERE id=?", (product_id,)).fetchone()
        return bool(product and self._is_stationery_category(product['category']))

    def _get_stationery_wholesale_price(self, row: int) -> float:
        item = self.cart.item(row, 0)
        if not item:
            return 0.0
        stored_wholesale = item.data(Qt.ItemDataRole.UserRole + 1)
        try:
            return float(stored_wholesale) if stored_wholesale is not None else 0.0
        except (TypeError, ValueError):
            return 0.0

    def _enforce_stationery_row(self, row: int) -> None:
        item = self.cart.item(row, 0)
        if not item:
            return
        product_id = item.data(Qt.ItemDataRole.UserRole)
        if product_id is None:
            return
        product = self.connection.execute("SELECT retail_price, wholesale_price, category FROM products WHERE id=?", (product_id,)).fetchone()
        if not product or not self._is_stationery_category(product['category']):
            return
        retail_price = float(product['retail_price'])
        wholesale_price = float(product['wholesale_price'])
        if wholesale_price <= 0:
            stored_wholesale = self._get_stationery_wholesale_price(row)
            if stored_wholesale > 0:
                wholesale_price = stored_wholesale
        effective_price = wholesale_price if wholesale_price > 0 else retail_price
        self.cart.blockSignals(True)
        try:
            self._set_item(row, 2, effective_price, editable=False)
            self._set_item(row, 4, "0%", editable=False)
        finally:
            self.cart.blockSignals(False)

    def _billing_mode_changed(self) -> None:
        wholesale = self.wholesale_radio.isChecked()
        self.cart.setColumnHidden(4, not wholesale)
        self.retail_bill_discount_input.setVisible(not wholesale)
        self._editing_cart = True
        for row in range(self.cart.rowCount()):
            if self._is_stationery_row(row):
                self._enforce_stationery_row(row)
            else:
                product_id = self.cart.item(row, 0).data(Qt.ItemDataRole.UserRole)
                if product_id is not None:
                    product = self.connection.execute("SELECT retail_price, wholesale_price FROM products WHERE id=?", (product_id,)).fetchone()
                    if product:
                        retail_price = float(product['retail_price'])
                        self._set_item(row, 2, retail_price)
                        if wholesale:
                            wholesale_price = float(product['wholesale_price'])
                            discount_percent = self._wholesale_discount_percent(retail_price, wholesale_price)
                            self._set_item(row, 4, f"{discount_percent:g}%", editable=True)
                        else:
                            self._set_item(row, 4, "0%", editable=False)
                else:
                    if not wholesale:
                        self._set_item(row, 4, "0%")
            discount_item = self.cart.item(row, 4)
            if discount_item:
                flags = discount_item.flags()
                discount_item.setFlags(flags | Qt.ItemFlag.ItemIsEditable if wholesale and not self._is_stationery_row(row) else flags & ~Qt.ItemFlag.ItemIsEditable)
        self._editing_cart = False
        self.recalculate_all_rows()

    def add_barcode(self) -> None:
        barcode = self.barcode_input.text().strip()
        if not barcode: return
        row = self.connection.execute(f"SELECT * FROM products WHERE barcode = ?", (barcode,)).fetchone()
        if row:
            self.add_product(row)
        else:
            QMessageBox.warning(self, "Item not found", f"No product is registered with barcode: {barcode}")
        self.barcode_input.clear(); self.barcode_input.setFocus()
        self.barcode_buffer = ""

    def _on_barcode_text_changed(self, text: str) -> None:
        if text.strip():
            self.barcode_submit_timer.start(300)
        else:
            self.barcode_submit_timer.stop()

    def _auto_submit_barcode(self) -> None:
        barcode = self.barcode_input.text().strip() or self.barcode_buffer.strip()
        if barcode and len(barcode) > 3:
            self.add_barcode()
        self.barcode_buffer = ""

    def handle_scanned_barcode(self, barcode: str):
        """Processes a barcode from the event filter, adding the product to the cart."""
        print(f"Barcode scanned via event filter: {barcode}")
        product = self.connection.execute("SELECT * FROM products WHERE barcode = ?", (barcode,)).fetchone()
        if product:
            self.add_product(product)
        else:
            QApplication.beep()

    def _acronym_from_name(self, name: str) -> str:
        if not name:
            return ""
        tokens = re.findall(r"\b[\w\d]+\b", str(name))
        return "".join(token[0].lower() for token in tokens if token)

    # ========== SMART MULTI-TOKEN PRODUCT SEARCH ==========
    # Supports out-of-order, multi-term searching:
    #   "urdu 20"        -> finds "PTP URDU NOTEBOOK 20 PAGES"
    #   "20 urdu"        -> finds same product (order-independent)
    #   "notebook"       -> finds all notebooks
    #   "1234 book"      -> finds products with barcode 1234 AND name containing "book"
    # Real-time updates as user types in search_input

    @staticmethod
    def _tokenize_search_query(search_input: str) -> list[str]:
        """Split a raw query into lowercase alpha/digit tokens without any length restrictions."""
        query = (search_input or "").strip().lower()
        if not query:
            return []

        tokens = re.findall(r"[a-zA-Z]+|\d+", query)
        if tokens:
            return [token for token in tokens if token]

        return [query]

    @staticmethod
    def _get_product_field(product: Any, field: str) -> str:
        if isinstance(product, dict):
            value = product.get(field, "")
        else:
            try:
                value = product[field]
            except (TypeError, KeyError, IndexError):
                value = ""
        return "" if value is None else str(value)

    @staticmethod
    def _score_product_match(product: Any, tokens: list[str]) -> tuple[bool, int]:
        """Return (matches, score) where every token must appear somewhere in the item name/barcode."""
        if not tokens:
            return False, 0

        text = f"{SalesWindow._get_product_field(product, 'name') or ''} {SalesWindow._get_product_field(product, 'barcode') or ''}".lower()
        if not text:
            return False, 0

        normalized_tokens = [str(token).lower() for token in tokens if str(token).strip()]
        if not normalized_tokens:
            return False, 0

        if any(token not in text for token in normalized_tokens):
            return False, 0

        score = 0
        for token in normalized_tokens:
            if re.search(rf"\b{re.escape(token)}\b", text):
                score += 100
            if token in text:
                score += 70
            if re.search(rf"\b{re.escape(token)}", text):
                score += 10

        score += 50
        return True, score

    @staticmethod
    def _rank_search_results(all_products: list[Any], search_tokens: list[str]) -> list[Any]:
        """Sort matched products by relevance score, descending."""
        if not search_tokens:
            return list(all_products)

        ranked = []
        for product in all_products:
            is_match, score = SalesWindow._score_product_match(product, search_tokens)
            if is_match:
                ranked.append((score, product))

        ranked.sort(key=lambda entry: entry[0], reverse=True)
        return [product for _, product in ranked]

    def _build_multi_token_sql(self, search_tokens: list[str]) -> tuple[str, tuple]:
        """
        Build a dynamic SQL query where ALL search tokens must match in name or barcode.
        
        Example: tokens ["urdu", "20"] produces:
          WHERE (LOWER(name) LIKE '%urdu%' OR LOWER(barcode) LIKE '%urdu%')
            AND (LOWER(name) LIKE '%20%' OR LOWER(barcode) LIKE '%20%')
        
        Args:
            search_tokens: List of search terms (already lowercased)
            
        Returns:
            (query_string, params_tuple) ready for execute()
        """
        if not search_tokens:
            return "", ()

        conditions = []
        params = []
        for token in search_tokens:
            conditions.append("(LOWER(name) LIKE ? OR LOWER(COALESCE(barcode, '')) LIKE ?)")
            params.append(f"%{token}%")
            params.append(f"%{token}%")

        where_clause = " AND ".join(conditions)
        query = f"SELECT * FROM products WHERE {where_clause} ORDER BY name COLLATE NOCASE LIMIT 50"
        return query, tuple(params)

    @staticmethod
    def _filter_products_in_memory(all_products: list[dict], search_tokens: list[str]) -> list[dict]:
        """Legacy compatibility helper for all-token matching and ranking."""
        if not search_tokens:
            return list(all_products)

        filtered = []
        for product in all_products:
            is_match, _ = SalesWindow._score_product_match(product, search_tokens)
            if is_match:
                filtered.append(product)
        return SalesWindow._rank_search_results(filtered, search_tokens)

    def update_search_results(self, term: str) -> None:
        """Real-time product search with zero-length safe multi-token matching and relevance sorting."""
        self.search_results.blockSignals(True)
        self.search_results.clear()

        search_term = (term or "").strip()
        if not search_term:
            self.search_results.blockSignals(False)
            return

        search_tokens = self._tokenize_search_query(search_term)
        if not search_tokens:
            self.search_results.blockSignals(False)
            return

        try:
            query, params = self._build_multi_token_sql(search_tokens)
            rows = self.connection.execute(query, params).fetchall()
            ranked_rows = self._rank_search_results(rows, search_tokens)

            for row in ranked_rows[:50]:
                display_text = f"{self._get_product_field(row, 'name')}  [{self._get_product_field(row, 'barcode') or 'no barcode'}]"
                self.search_results.addItem(display_text, self._get_product_field(row, 'id'))
        except Exception as e:
            print(f"Search error: {e}")

        self.search_results.blockSignals(False)

    def add_selected_search_item(self) -> None:
        product_id = self.search_results.currentData()
        if product_id is not None:
            row = self.connection.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
            if row: self.add_product(row)
        self.search_input.clear(); self.barcode_input.setFocus()

    def add_product(self, product: sqlite3.Row, quantity: float = 1) -> None:
        for row in range(self.cart.rowCount()):
            if self.cart.item(row, 0).data(Qt.ItemDataRole.UserRole) == product['id']:
                self._set_item(row, 3, self._number(self.cart.item(row, 3)) + quantity)
                self.recalculate_row(self.cart.item(row, 3))
                return
        row = self.cart.rowCount(); self.cart.insertRow(row)
        retail_price = float(product['retail_price'])
        wholesale_price = float(product['wholesale_price'])
        discount_percent = 0.0
        price_editable = True
        discount_editable = self.wholesale_radio.isChecked()
        if self._is_stationery_category(product['category']):
            retail_price = wholesale_price if wholesale_price > 0 else retail_price
            discount_percent = 0.0
            price_editable = False
            discount_editable = False
        elif self.wholesale_radio.isChecked():
            discount_percent = self._wholesale_discount_percent(retail_price, wholesale_price)
        self._set_item(row, 0, product['barcode'] or "", product['id'])
        barcode_item = self.cart.item(row, 0)
        if barcode_item is not None:
            barcode_item.setData(Qt.ItemDataRole.UserRole + 1, wholesale_price)
        self._set_item(row, 1, product['name'])
        self._set_item(row, 2, retail_price, editable=price_editable); self._set_item(row, 3, quantity); self._set_item(row, 4, f"{discount_percent:g}%", editable=discount_editable); self._set_item(row, 5, retail_price * quantity * (1 - discount_percent / 100), editable=False)
        self.recalculate_row(self.cart.item(row, 3))
        if discount_editable:
            self.cart.setCurrentCell(row, 4)
            item = self.cart.item(row, 4)
            if item is not None:
                self.cart.editItem(item)

    def open_custom_item_dialog(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Add Custom Item")
        dialog.setMinimumWidth(360)
        layout = QFormLayout(dialog)

        name_input = QLineEdit()
        name_input.setPlaceholderText("Loose Paper / Binding Service")
        price_input = QDoubleSpinBox()
        price_input.setRange(0.0, 9999999.99)
        price_input.setDecimals(2)
        price_input.setValue(0.0)
        quantity_input = QSpinBox()
        quantity_input.setRange(1, 99999)
        quantity_input.setValue(1)

        layout.addRow("Product Name", name_input)
        layout.addRow("Unit Price", price_input)
        layout.addRow("Quantity", quantity_input)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        item_name = name_input.text().strip()
        unit_price = float(price_input.value())
        quantity = int(quantity_input.value())

        if not item_name:
            QMessageBox.warning(self, "Missing Item Name", "Please enter a product name for the custom item.")
            return

        self.add_custom_item(item_name, unit_price, quantity)

    def add_custom_item(self, name: str, unit_price: float, quantity: int = 1) -> None:
        row = self.cart.rowCount()
        self.cart.insertRow(row)
        self._set_item(row, 0, "", None)
        self._set_item(row, 1, name)
        self._set_item(row, 2, float(unit_price))
        self._set_item(row, 3, float(quantity))
        self._set_item(row, 4, "0%", editable=False)
        self._set_item(row, 5, float(unit_price) * float(quantity), editable=False)
        item = self.cart.item(row, 0)
        if item is not None:
            item.setData(Qt.ItemDataRole.UserRole, None)
        self.cart.setCurrentCell(row, 1)
        self.update_totals()

    def _set_item(self, row: int, col: int, value: Any, data: Any = None, editable: bool = True) -> None:
        self._editing_cart = True
        item = self.cart.item(row, col)
        is_new_item = item is None
        if is_new_item: item = QTableWidgetItem()
        item.setText(f"{value:.2f}" if isinstance(value, float) else str(value))
        if data is not None: item.setData(Qt.ItemDataRole.UserRole, data)
        if editable:
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
        else:
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        if is_new_item: self.cart.setItem(row, col, item)
        self._editing_cart = False

    def focus_process_button(self) -> None:
        if hasattr(self, 'process_button') and self.process_button is not None:
            self.process_button.setFocus()

    def _number(self, item: Optional[QTableWidgetItem]) -> float:
        try:
            return float(item.text().replace(",", "").replace("%", "")) if item else 0.0
        except ValueError:
            return 0.0

    def _calc_row_total(self, row: int) -> float:
        unit_price_item = self.cart.item(row, 2)
        quantity_item = self.cart.item(row, 3)
        discount_item = self.cart.item(row, 4)

        try:
            unit_price = float(unit_price_item.text().replace(",", "")) if unit_price_item else 0.0
        except ValueError:
            unit_price = 0.0

        try:
            quantity = float(quantity_item.text().replace(",", "")) if quantity_item else 0.0
        except ValueError:
            quantity = 0.0

        try:
            discount_percent = float(discount_item.text().replace("%", "")) if discount_item else 0.0
        except ValueError:
            discount_percent = 0.0

        row_total = max(0.0, unit_price * quantity)
        if self._is_stationery_row(row):
            return row_total
        if self.wholesale_radio.isChecked():
            row_total = max(0.0, row_total * (1 - discount_percent / 100))

        return row_total

    def recalculate_row(self, item: QTableWidgetItem) -> None:
        if self._editing_cart or item.column() not in (2, 3, 4):
            return

        row = item.row()
        self.cart.blockSignals(True)
        try:
            if self._is_stationery_row(row):
                self._enforce_stationery_row(row)
            elif item.column() == 4 and self.wholesale_radio.isChecked():
                self._set_item(row, 4, f"{self._number(item):g}%", editable=True)

            total = self._calc_row_total(row)
            self._set_item(row, 5, total, editable=False)
        finally:
            self.cart.blockSignals(False)

        self.update_totals()

    def recalculate_all_rows(self) -> None:
        self._editing_cart = True
        self.cart.blockSignals(True)
        try:
            for row in range(self.cart.rowCount()):
                if self._is_stationery_row(row):
                    self._enforce_stationery_row(row)
                total = self._calc_row_total(row)
                self._set_item(row, 5, total, editable=False)
        finally:
            self.cart.blockSignals(False)
            self._editing_cart = False
        self.update_totals()

    def remove_selected_cart_item(self) -> None:
        current_row = self.cart.currentRow()
        if current_row < 0 or current_row >= self.cart.rowCount():
            return

        self.cart.removeRow(current_row)
        self.update_totals()

        if self.cart.rowCount() > 0:
            next_row = min(current_row, self.cart.rowCount() - 1)
            self.cart.setCurrentCell(next_row, 0)
        else:
            self.barcode_input.setFocus()

    def remove_selected_row(self) -> None:
        self.remove_selected_cart_item()

    def update_totals(self) -> None:
        gross = sum(self._number(self.cart.item(r, 2)) * self._number(self.cart.item(r, 3)) for r in range(self.cart.rowCount()))
        wholesale_discount = sum(self._number(self.cart.item(r, 2)) * self._number(self.cart.item(r, 3)) * self._number(self.cart.item(r, 4)) / 100 for r in range(self.cart.rowCount()))
        retail_discount = self._number(self.retail_bill_discount_input) if self.retail_radio.isChecked() else 0
        discount = wholesale_discount if self.wholesale_radio.isChecked() else min(retail_discount, gross)
        net = gross - discount
        self.gross_label.setText(f"Gross: Rs {gross:,.2f}"); self.discount_label.setText(f"Cart Discount: Rs {discount:,.2f}"); self.net_label.setText(f"Net: Rs {net:,.2f}")
        self.update_remaining_balance()

    def load_customers(self) -> None:
        selected_id = self.khata_customer_combo.currentData()
        self.khata_customer_combo.blockSignals(True)
        self.khata_customer_combo.clear(); self.khata_customer_combo.addItem("Select Khata account", None)
        for row in self.connection.execute("SELECT id, name, COALESCE(phone, '') AS phone FROM customers WHERE is_khata = 1 ORDER BY name"):
            display_text = f"{row['name']} ({row['phone']})" if row['phone'] else row['name']
            self.khata_customer_combo.addItem(display_text, row['id'])
            index = self.khata_customer_combo.count() - 1
            self.khata_customer_combo.setItemData(index, row['id'], Qt.ItemDataRole.UserRole)
        index = self.khata_customer_combo.findData(selected_id)
        if index >= 0: self.khata_customer_combo.setCurrentIndex(index)
        self.khata_customer_combo.blockSignals(False)

    def _customer_type_changed(self) -> None:
        is_khata = bool(self.customer_type_combo.currentData())
        self.walk_in_name_input.setVisible(not is_khata)
        self.khata_customer_combo.setVisible(is_khata)
        self.paid_amount_input.setVisible(is_khata)
        self.remaining_balance_label.setVisible(is_khata)
        if not is_khata:
            self.paid_amount_input.setValue(0.0)
            self.remaining_balance_label.setText("Remaining: Rs 0.00")
        self._refresh_khata_warning()
        self.barcode_input.setFocus()

    def _refresh_khata_warning(self) -> None:
        if not self.customer_type_combo.currentData():
            self.lbl_khata_warning.setVisible(False)
            self.lbl_khata_warning.setText("")
            return

        customer_id = self.khata_customer_combo.currentData()
        if customer_id is None:
            self.lbl_khata_warning.setVisible(False)
            self.lbl_khata_warning.setText("")
            return

        row = self.connection.execute(
            "SELECT COALESCE(current_balance, 0) AS current_balance FROM customers WHERE id = ?",
            (customer_id,),
        ).fetchone()
        balance = float(row["current_balance"]) if row and row["current_balance"] is not None else 0.0
        if balance > 0:
            self.lbl_khata_warning.setText(f"⚠️ Baqaya: Rs. {balance:,.0f}")
            self.lbl_khata_warning.setStyleSheet(
                "color: #EF4444; font-weight: bold; background: #FEE2E2; padding: 4px 8px; border-radius: 4px;"
            )
            self.lbl_khata_warning.setVisible(True)
        else:
            self.lbl_khata_warning.setVisible(False)
            self.lbl_khata_warning.setText("")

    def _dispatch_auto_whatsapp(self, customer_name: str, customer_phone: Any, bill_amount: float, total_balance: float) -> None:
        """Launch a silent WhatsApp reminder in a worker thread without blocking the sales flow."""
        formatted_phone = _format_whatsapp_phone_number(customer_phone)
        if not formatted_phone:
            return

        thread = QThread(self)
        worker = AutoWhatsAppWorker(customer_name, formatted_phone, bill_amount, total_balance)
        worker.moveToThread(thread)
        thread.started.connect(worker.send)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def _cart_data(self) -> list[dict[str, Any]]:
        cart_items = []
        for r in range(self.cart.rowCount()):
            product_id = self.cart.item(r, 0).data(Qt.ItemDataRole.UserRole)
            product_info = self.connection.execute("SELECT name, category, buy_price, wholesale_price FROM products WHERE id=?", (product_id,)).fetchone() if product_id else None
            custom_item = product_id is None and self.cart.item(r, 1) is not None

            item_data = {
                "product_id": product_id,
                "barcode": self.cart.item(r, 0).text(),
                "name": product_info['name'] if product_info else self.cart.item(r, 1).text(),
                "category": product_info['category'] if product_info else ("Custom" if custom_item else ""),
                "price": self._number(self.cart.item(r, 2)),
                "quantity": self._number(self.cart.item(r, 3)),
                "discount_percent": self._number(self.cart.item(r, 4)),
                "total": self._calc_row_total(r),
                "cost_price": float(product_info['buy_price']) if product_info else 0.0,
                "is_custom": custom_item,
            }

            if product_info and self._is_stationery_category(item_data['category']):
                wholesale_price = float(product_info['wholesale_price'])
                item_data['price'] = wholesale_price if wholesale_price > 0 else item_data['price']
                item_data['discount_percent'] = 0.0
                item_data['total'] = item_data['price'] * item_data['quantity']

            cart_items.append(item_data)
        return cart_items

    def _product_cost(self, product_id: int | None) -> float:
        if product_id is None: return 0.0
        row = self.connection.execute("SELECT buy_price FROM products WHERE id=?", (product_id,)).fetchone()
        return float(row[0]) if row else 0.0

    def _assign_customer_prefixes(self) -> None:
        used = {row[0] for row in self.connection.execute("SELECT prefix_code FROM customers WHERE prefix_code IS NOT NULL")}; sequence = 1
        for row in self.connection.execute("SELECT id FROM customers WHERE prefix_code IS NULL OR TRIM(prefix_code)='' ORDER BY id"):
            while chr(64 + sequence) in used: sequence += 1
            prefix = chr(64 + sequence); self.connection.execute("UPDATE customers SET prefix_code=? WHERE id=?", (prefix, row[0])); used.add(prefix); sequence += 1

    def _next_invoice(self, khata: bool, customer_id: int | None = None) -> str:
        # Use new 'SS-XXXXXX' format for retail, keep old logic for Khata
        if not khata:
            cursor = self.connection.cursor()
            cursor.execute("SELECT MAX(invoice_no) FROM sales WHERE invoice_no LIKE 'SS-%'")
            max_id = cursor.fetchone()[0]
            next_num = int(max_id.replace('SS-', '')) + 1 if max_id else 1
            return f"SS-{next_num:06d}"
        else:
            # Existing logic for Khata customers
            row = self.connection.execute("SELECT prefix_code FROM customers WHERE id=?", (customer_id,)).fetchone()
            if not row: raise ValueError("Selected Khata account no longer exists.")
            key, prefix = f"customer_{customer_id}", row[0]
            self.connection.execute("INSERT OR IGNORE INTO invoice_counters(counter_key,last_number) VALUES(?,0)", (key,))
            self.connection.execute("UPDATE invoice_counters SET last_number=last_number+1 WHERE counter_key=?", (key,))
            number = self.connection.execute("SELECT last_number FROM invoice_counters WHERE counter_key=?", (key,)).fetchone()[0]
            return f"{prefix}{number}"

    def _load_shop_info(self) -> dict[str, str]:
        """Fetches the active shop metadata/terms (config.json 'Shop Metadata & Terms')
        so receipts and invoices always reflect the current settings.

        Falls back to empty strings for any missing/None field so printers
        never crash or fall back to stale hardcoded shop text.
        """
        settings: dict[str, Any] = {}
        try:
            config_path = Path(get_resource_path("config.json"))
            if config_path.exists():
                with open(config_path, "r", encoding="utf-8") as f:
                    settings = json.load(f) or {}
        except (OSError, json.JSONDecodeError):
            settings = {}

        return {
            "business_name": settings.get("shop_name") or "",
            "branch_location": settings.get("branch_name") or "",
            "shop_address": settings.get("address") or "",
            "contact": settings.get("phone_numbers") or "",
            "receipt_header_notes": settings.get("receipt_header") or "",
            "receipt_footer_notes": settings.get("receipt_footer") or "",
        }

    def checkout(self, print_format: str) -> None:

        items = self._cart_data()
        for item in items:
            if self._is_stationery_category(item.get('category')):
                wholesale_price = self.connection.execute("SELECT wholesale_price FROM products WHERE id=?", (item['product_id'],)).fetchone()
                wholesale_price_val = float(wholesale_price['wholesale_price']) if wholesale_price else 0.0
                item['price'] = wholesale_price_val if wholesale_price_val > 0 else item['price']
                item['discount_percent'] = 0.0
                item['total'] = item['price'] * item['quantity']
        if not items:
            QMessageBox.information(self, "Empty Cart", "Add at least one item before checkout.")
            return

        # FEATURE 2: Book Binding Fee Warning
        binding_keywords = ["book", "books", "stationery", "notebook"]
        has_binding_item = any(
            any(keyword in (item.get('category', '') or '').lower() or keyword in item.get('name', '').lower() for keyword in binding_keywords)
            for item in items
        )

        if has_binding_item:
            reply = QMessageBox.question(self, "Binding Fee Reminder",
                                         "The cart includes books or stationery. Do you want to add binding fees before printing?",
                                         QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                         QMessageBox.StandardButton.No)
            if reply == QMessageBox.StandardButton.Yes:
                return  # Stop the checkout process

        khata = bool(self.customer_type_combo.currentData())
        cashier = self.user_info.get("username", "Unknown")
        
        if khata:
            customer_id = self.khata_customer_combo.currentData()
            if customer_id is None:
                QMessageBox.warning(self, "Khata account required", "Select a Khata customer before checkout."); return
            customer_name = self.khata_customer_combo.currentText()
        else:
            customer_id = None
            customer_name = self.walk_in_name_input.text().strip() or "Walk-in Customer"
        
        gross = sum(i['price']*i['quantity'] for i in items)
        discount = sum(i['price'] * i['quantity'] * i['discount_percent'] / 100 for i in items) if self.wholesale_radio.isChecked() else min(self._number(self.retail_bill_discount_input), gross)
        net = gross-discount
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        try:
            with self.connection:
                paid_amount = float(self.paid_amount_input.value()) if khata else net
                paid_amount = max(0.0, min(paid_amount, net))
                credit_amount = max(0.0, net - paid_amount) if khata else 0.0
                payment_summary = resolve_payment_breakdown(net, paid_amount, credit_amount)
                invoice = self._next_invoice(khata, customer_id)
                sale_id = self.connection.execute(
                    "INSERT INTO sales(invoice_no, customer_id, customer_name, cashier_username, is_khata, billing_mode, gross_total, cart_discount, net_total, paid_amount, credit_amount, printed_format, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (invoice, customer_id, customer_name, cashier, int(khata), "Wholesale" if self.wholesale_radio.isChecked() else "Retail", gross, discount, net, paid_amount, credit_amount, print_format, timestamp)
                ).lastrowid
                
                for item in items:
                    item_discount = item['price'] * item['quantity'] * item['discount_percent'] / 100
                    self.connection.execute("INSERT INTO sale_items(sale_id,product_id,barcode,item_name,unit_price,quantity,discount,discount_percent,total,cost_price) VALUES(?,?,?,?,?,?,?,?,?,?)", (sale_id, item['product_id'], item['barcode'], item['name'], item['price'], item['quantity'], item_discount, item['discount_percent'], item['total'], item['cost_price']))
                    if item['product_id'] is not None:
                        self.connection.execute("UPDATE products SET stock=stock-? WHERE id=?", (item['quantity'], item['product_id']))
                
                if khata:
                    remaining_balance = float(payment_summary.get("credit_amount") or 0.0)
                    description = f"Bill #{invoice} (Total: {net:,.2f}, Paid: {paid_amount:,.2f})"
                    self.connection.execute(
                        "INSERT INTO customer_ledger(customer_id,transaction_date,invoice_no,debit,credit,note,description) VALUES(?,?,?,?,?,?,?)",
                        (customer_id, timestamp, invoice, remaining_balance, 0.0, description, description),
                    )
                    self.connection.execute(
                        "UPDATE customers SET balance = COALESCE(balance, 0) + ?, current_balance = COALESCE(current_balance, 0) + ? WHERE id = ?",
                        (remaining_balance, remaining_balance, customer_id)
                    )
        except sqlite3.Error as error:
            QMessageBox.critical(self, "Sale not saved", f"The transaction was rolled back safely.\\n{error}"); return
        
        # --- Hardware Interactions ---
        if not khata and print_format == "thermal":
            self._call_hw_manager("open_cash_drawer")

        if khata and (paid_amount < net or credit_amount > 0):
            customer_row = self.connection.execute(
                "SELECT name, phone, current_balance FROM customers WHERE id = ?",
                (customer_id,),
            ).fetchone()
            customer_name_clean = customer_row["name"] if customer_row else customer_name
            customer_phone = customer_row["phone"] if customer_row else None
            total_balance = float(customer_row["current_balance"]) if customer_row and customer_row["current_balance"] is not None else 0.0
            self._dispatch_auto_whatsapp(customer_name_clean, customer_phone, net, total_balance)

        paid_amount = float(self.paid_amount_input.value()) if khata else net
        balance_due = max(0.0, net - paid_amount) if khata else 0.0
        self.print_invoice(invoice, customer_name, items, gross, discount, net, print_format, timestamp, paid_amount, balance_due, credit_amount=credit_amount)
        self.cart.setRowCount(0); self.walk_in_name_input.clear(); self.retail_bill_discount_input.clear(); self.paid_amount_input.setValue(0.0); self.update_totals(); self.barcode_input.setFocus()

    def update_remaining_balance(self) -> None:
        if not self.customer_type_combo.currentData():
            self.remaining_balance_label.setText("Remaining: Rs 0.00")
            return
        gross = sum(self._number(self.cart.item(r, 2)) * self._number(self.cart.item(r, 3)) for r in range(self.cart.rowCount()))
        wholesale_discount = sum(self._number(self.cart.item(r, 2)) * self._number(self.cart.item(r, 3)) * self._number(self.cart.item(r, 4)) / 100 for r in range(self.cart.rowCount()))
        retail_discount = self._number(self.retail_bill_discount_input) if self.retail_radio.isChecked() else 0
        discount = wholesale_discount if self.wholesale_radio.isChecked() else min(retail_discount, gross)
        net = gross - discount
        paid_amount = float(self.paid_amount_input.value())
        balance_due = max(0.0, net - paid_amount)
        self.remaining_balance_label.setText(f"Remaining: Rs {balance_due:,.2f}")

    def print_invoice(self, invoice: str, customer: str, items: list[dict[str, Any]], gross: float, discount: float, net: float, print_format: str, timestamp: str | None = None, paid_amount: float = 0.0, balance_due: float = 0.0, credit_amount: float = 0.0) -> None:
        """Print the invoice using the appropriate printer module for thermal or A5 formats."""

        # Fetch the active shop settings/metadata before building sale_data so
        # both printer formats always reflect the current System Settings.
        shop_info = self._load_shop_info()

        normalized_items = []
        normalized_gross = 0.0
        normalized_discount = 0.0

        for item in items:
            normalized = dict(item)
            category_name = str(normalized.get("category") or "").strip()
            quantity = float(normalized.get("qty", normalized.get("quantity", 1)) or 1)
            unit_price = float(normalized.get("price", normalized.get("unit_price", 0.0)) or 0.0)
            wholesale_price = float(normalized.get("wholesale_price", normalized.get("wholesale", 0.0)) or 0.0)
            discount_percent = float(normalized.get("discount_percent", 0.0) or 0.0)

            if category_name.lower() == "stationery":
                effective_price = wholesale_price if wholesale_price > 0 else unit_price
                normalized["price"] = effective_price
                normalized["unit_price"] = effective_price
                normalized["qty"] = quantity
                normalized["quantity"] = quantity
                normalized["discount_percent"] = 0.0
                normalized["disc_pct"] = 0.0
                normalized["disc_amount"] = 0.0
                normalized["total"] = quantity * effective_price
                normalized["wholesale_price"] = effective_price
                normalized_items.append(normalized)
                normalized_gross += quantity * effective_price
                continue

            normalized["price"] = unit_price
            normalized["unit_price"] = unit_price
            normalized["qty"] = quantity
            normalized["quantity"] = quantity
            normalized["discount_percent"] = discount_percent
            normalized["disc_pct"] = discount_percent
            normalized["disc_amount"] = unit_price * quantity * discount_percent / 100
            normalized["total"] = float(normalized.get("total", unit_price * quantity * (1 - discount_percent / 100)))
            normalized_items.append(normalized)
            normalized_gross += float(normalized["total"]) if normalized.get("total") is not None else unit_price * quantity
            normalized_discount += unit_price * quantity * discount_percent / 100

        normalized_net = max(0.0, normalized_gross - normalized_discount)

        if print_format == "thermal":
            thermal_items = [
                {
                    "name": str(item.get("name", "")),
                    "qty": item.get("qty", item.get("quantity", 1)),
                    "price": float(item.get("price", 0.0)),
                    "discount_percent": float(item.get("discount_percent", 0.0)),
                    "total": float(item.get("total", 0.0)),
                    "category": str(item.get("category") or ("Custom" if item.get("product_id") is None else "")),
                }
                for item in normalized_items
            ]

            sale_data = {
                "invoice_no": str(invoice),
                "customer": str(customer),
                "date": str(timestamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                "items": thermal_items,
                "gross": float(normalized_gross),
                "discount": float(normalized_discount),
                "net": float(normalized_net),
                "paid_amount": float(paid_amount),
                "balance_due": float(balance_due),
                "credit_amount": float(credit_amount),
                "payment_status": resolve_payment_breakdown(normalized_net, paid_amount, credit_amount).get("payment_status", "FULL CASH"),
                "shop_info": shop_info,
            }

            try:
                success, message = print_thermal_receipt(sale_data)
                if not success:
                    QMessageBox.critical(self, "Print Error", message)
                else:
                    play_sale_complete_sound()
            except Exception as e:
                QMessageBox.critical(self, "Print Error", f"Failed to print thermal receipt: {str(e)}")

        else:
            a5_items = []
            for item in normalized_items:
                disc_amount = float(item.get("disc_amount", 0.0))
                a5_item = dict(item)
                a5_item['disc_amount'] = disc_amount
                a5_item['is_custom'] = bool(item.get('is_custom'))
                a5_items.append(a5_item)

            sale_data = {
                "invoice_no": invoice,
                "customer_name": customer,
                "customer_phone": "N/A",
                "cashier_name": self.user_info.get('username', 'Admin'),
                "sale_type": "Wholesale" if self.wholesale_radio.isChecked() else "Retail",
                "items": a5_items,
                "gross_total": float(normalized_gross),
                "cart_discount": float(normalized_discount),
                "net_total": float(normalized_net),
                "paid_amount": float(paid_amount),
                "balance_due": float(balance_due),
                "credit_amount": float(credit_amount),
                "payment_status": resolve_payment_breakdown(normalized_net, paid_amount, credit_amount).get("payment_status", "FULL CASH"),
                "shop_info": shop_info,
            }
            success, msg = print_a5_invoice(sale_data)
            if not success:
                QMessageBox.critical(self, "Print Error", msg)
            else:
                play_sale_complete_sound()

    def _call_hw_manager(self, method_name: str, *args: Any, **kwargs: Any) -> bool:
        """Safely invoke a hardware-manager method without crashing the checkout flow."""
        hw_manager = getattr(self, "hw_manager", None)
        if hw_manager is None:
            return False

        method = getattr(hw_manager, method_name, None)
        if not callable(method):
            return False

        try:
            method(*args, **kwargs)
        except Exception:
            return False
        return True

    @staticmethod
    def _invoice_item_label(item: dict[str, Any]) -> str:
        label = html.escape(item["name"])
        return f"{label} <small>({item['discount_percent']:g}% off)</small>" if item["discount_percent"] else label


class HeldBillsDialog(QDialog):
    """Modal dialog for viewing and managing held bills."""
    
    def __init__(self, parent, held_bills: list, connection):
        super().__init__(parent)
        self.setWindowTitle("Held Bills / Recall")
        self.setMinimumSize(800, 400)
        self.connection = connection
        self.resumed_data = None
        self._apply_stylesheet()
        self._build_ui(held_bills)
    
    def _apply_stylesheet(self) -> None:
        """Apply Navy Blue theme stylesheet to dialog."""
        stylesheet = """
            QDialog {
                background-color: #F8FAFC;
                color: #0F172A;
            }
            QTableWidget {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                gridline-color: #94A3B8;
                color: #0F172A;
                alternate-background-color: #F1F5F9;
            }
            QTableWidget::item {
                padding: 8px;
                border: 1px solid #F1F5F9;
            }
            QTableWidget::item:alternate {
                background-color: #F1F5F9;
            }
            QTableWidget::item:selected {
                background-color: #DBEAFE;
                color: #0F172A;
            }
            QHeaderView::section {
                background-color: #1E3A8A;
                color: #FFFFFF;
                padding: 12px;
                border: none;
                font-weight: 700;
                height: 35px;
            }
            QPushButton {
                font-size: 11px;
                font-weight: 700;
                padding: 2px 8px;
                min-height: 24px;
                max-height: 28px;
                border-radius: 4px;
                background-color: #2563EB;
                color: #FFFFFF;
                border: none;
            }
            QPushButton:hover {
                background-color: #1D4ED8;
            }
            QPushButton#danger {
                background-color: #DC2626;
            }
            QPushButton#danger:hover {
                background-color: #B91C1C;
            }
        """
        self.setStyleSheet(stylesheet)
    
    def _build_ui(self, held_bills: list) -> None:
        """Build the dialog UI."""
        layout = QVBoxLayout(self)
        
        # Table to display held bills
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Time", "Customer", "Items", "Amount", "Actions"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setShowGrid(True)
        
        # Populate table
        for idx, bill in enumerate(held_bills):
            self.table.insertRow(idx)
            
            # Time
            held_time = bill['held_at']
            if 'T' in held_time:
                held_time = held_time.split('T')[1][:5]  # Extract HH:MM
            self.table.setItem(idx, 0, QTableWidgetItem(held_time))
            
            # Customer name
            self.table.setItem(idx, 1, QTableWidgetItem(bill['customer_name']))
            
            # Total items
            self.table.setItem(idx, 2, QTableWidgetItem(str(bill['total_items'])))
            
            # Total amount
            self.table.setItem(idx, 3, QTableWidgetItem(f"Rs {bill['total_amount']:,.2f}"))
            
            # Action buttons
            actions_widget = QWidget()
            actions_layout = QHBoxLayout(actions_widget)
            actions_layout.setContentsMargins(2, 2, 2, 2)
            
            resume_btn = QPushButton("✓ Resume")
            resume_btn.setMaximumWidth(100)
            resume_btn.clicked.connect(lambda checked, bill_id=bill['id']: self._on_resume(bill_id))
            
            delete_btn = QPushButton("✗ Delete")
            delete_btn.setMaximumWidth(100)
            delete_btn.setObjectName("danger")
            delete_btn.clicked.connect(lambda checked, bill_id=bill['id'], row=idx: self._on_delete(bill_id, row))
            
            actions_layout.addWidget(resume_btn)
            actions_layout.addWidget(delete_btn)
            actions_layout.addStretch()
            
            self.table.setCellWidget(idx, 4, actions_widget)
            self.table.item(idx, 0).setData(Qt.ItemDataRole.UserRole, bill['id'])
        
        layout.addWidget(self.table, 1)
        
        # Close button
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.reject)
        layout.addWidget(close_btn)
    
    def _on_resume(self, bill_id: int) -> None:
        """Resume a held bill."""
        try:
            bill = self.connection.execute(
                "SELECT cart_data FROM held_sales WHERE id = ?", (bill_id,)
            ).fetchone()
            
            if bill:
                import json
                self.resumed_data = json.loads(bill['cart_data'])
                
                # Delete from database
                self.connection.execute("DELETE FROM held_sales WHERE id = ?", (bill_id,))
                self.connection.commit()
                
                self.accept()
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to resume bill: {e}")
    
    def _on_delete(self, bill_id: int, row: int) -> None:
        """Delete a held bill."""
        reply = QMessageBox.question(
            self, "Confirm Delete", 
            "Are you sure you want to delete this held bill?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        
        if reply == QMessageBox.StandardButton.Yes:
            try:
                self.connection.execute("DELETE FROM held_sales WHERE id = ?", (bill_id,))
                self.connection.commit()
                self.table.removeRow(row)
                QMessageBox.information(self, "Deleted", "Held bill has been deleted.")
            except Exception as e:
                QMessageBox.critical(self, "Error", f"Failed to delete bill: {e}")
    
    def get_resumed_data(self):
        """Get the resumed bill data."""
        return self.resumed_data


if __name__ == "__main__":
    import sys
    app = QApplication(sys.argv)
    # Mock user_info for standalone testing
    mock_user_info = {'username': 'testuser'}
    window = SalesWindow(user_info=mock_user_info); window.showMaximized()
    sys.exit(app.exec())
