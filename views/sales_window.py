"""Sales and billing counter for the configured business.

The widget accepts either an existing sqlite3.Connection or a database path::

    counter = SalesWindow(DB_PATH)

It deliberately permits stock to become negative.  This is important for a
busy counter: stock discrepancies are dealt with later, never by blocking a
sale at the till.
"""
from __future__ import annotations

import difflib
import html
import json
import os
import re
import sqlite3
import sys
import threading
import traceback
import urllib.parse
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from views.a5_invoice_printer import print_a5_invoice
from views.thermal_printer import print_thermal_receipt
from db_helper import DB_PATH
from utils.db_path_resolver import get_resource_path

from PySide6.QtCore import QObject, Signal, Slot, Qt, QEvent, QTimer, QThread
from PySide6.QtGui import QAction, QKeySequence, QColor, QShortcut
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QComboBox, QCompleter, QDialog, QDialogButtonBox,
    QFormLayout, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMessageBox, QPushButton, QRadioButton, QStyledItemDelegate,
    QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QMenu, QAbstractSpinBox, QDoubleSpinBox,
    QInputDialog, QProgressBar,
)
from PySide6.QtWidgets import QGraphicsDropShadowEffect

from utils.auto_select_inputs import enable_auto_select, install_numeric_input_auto_select
from utils.hardware_manager import HardwareManager
from utils.payment_breakdown import resolve_payment_breakdown
from utils.printer import SuperPOSPrinter
from utils.smart_search import SmartSearchEngine
from utils.invoice_snapshot import create_invoice_snapshot, get_invoice_snapshot_for_reprint
from utils.quantity_units import (
    UNIT_LABELS,
    ensure_garment_unit_schema,
    format_quantity,
    format_item_quantities,
    format_quantity_number,
    is_valid_quantity,
    normalize_unit,
)
from services.whatsapp_service import MessageQueueManager, format_pakistan_phone
from services.voice_service import VoiceCommandThread
from sound_service import play_sale_complete_sound
from database.db_manager import DatabaseManager, get_shop_metadata
from services.recycle_bin import soft_delete
from utils.delete_protection import require_delete_pin
from services.calculator import calculate_cart_payload


WALK_IN_ID = 0
HEADERS = ("Barcode", "Item Name", "Unit Price", "Quantity", "Discount %", "Total", "Unit")


def get_closest_match(spoken_name: str, actual_names_list: list[str]) -> str | None:
    """Return the closest case-insensitive customer-name match at 50% similarity."""
    names_by_normalized = {
        str(name).strip().casefold(): str(name).strip()
        for name in actual_names_list
        if str(name).strip()
    }
    matches = difflib.get_close_matches(
        str(spoken_name or "").strip().casefold(),
        list(names_by_normalized),
        n=1,
        cutoff=0.5,
    )
    return names_by_normalized[matches[0]] if matches else None


def _format_whatsapp_phone_number(phone: Any) -> str | None:
    """Normalize a local phone number to the WhatsApp format used by wa.me."""
    return format_pakistan_phone(phone)


def _display_whatsapp_phone(phone: Any) -> str:
    """Return a friendly display number for user-facing status messages."""
    normalized = _format_whatsapp_phone_number(phone)
    if not normalized:
        return str(phone).strip() if phone else "No number"
    return f"+{normalized}" if not normalized.startswith("+") else normalized


def build_invoice_whatsapp_message(
    customer_name: str,
    invoice_no: str,
    date_time: str | None,
    shop_name: str,
    total_bill: float,
    paid_amount: float,
    new_khata_balance: float,
    items_summary: str = "",
) -> str:
    """Build a readable invoice summary message for dispatch over WhatsApp."""
    display_name = (customer_name or "Customer").strip() or "Customer"
    shop_label = (shop_name or get_shop_metadata().get("shop_name") or "Business Name").strip() or "Business Name"
    timestamp = date_time or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return (
        "Assalam-o-Alaikum {customer_name},\n"
        "{shop_name}\n"
        "📄 Invoice #: {invoice_no}\n"
        "🕒 Date/Time: {date_time}\n"
        "🛍️ Items: {items_summary}\n"
        "💰 Total Bill: Rs. {total_bill}\n"
        "💵 Paid Amount: Rs. {paid_amount}\n"
        "📊 New Khata Balance: Rs. {new_khata_balance}\n"
        "Thank you for shopping with us!"
    ).format(
        customer_name=display_name,
        shop_name=shop_label,
        invoice_no=invoice_no,
        date_time=timestamp,
        items_summary=items_summary or "See printed invoice",
        total_bill=f"{float(total_bill or 0.0):,.2f}",
        paid_amount=f"{float(paid_amount or 0.0):,.2f}",
        new_khata_balance=f"{float(new_khata_balance or 0.0):,.2f}",
    )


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
                f"Muhtaram {self.customer_name}, aaj ki khareedari: Rs. {self.bill_amount:,.0f}. "
                f"Kul Naya Baqaya: Rs. {self.total_balance:,.0f}. Shukriya!"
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


class VoiceOrderReviewDialog(QDialog):
    """Let the cashier resolve ambiguous voice queries before cart insertion."""

    def __init__(self, matches: list[dict[str, Any]], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Review Voice Order")
        self.setMinimumSize(680, 360)
        self.setStyleSheet(
            "QDialog { background: #F8FAFC; } QLabel#badge { color: #0E7490; "
            "background: #CFFAFE; padding: 6px 10px; border-radius: 5px; font-weight: 700; } "
            "QTableWidget { background: #FFFFFF; border: 1px solid #CBD5E1; }"
        )
        layout = QVBoxLayout(self)
        heading = QLabel("Voice Order Review")
        heading.setStyleSheet("font-size: 20px; font-weight: 700; color: #0F172A;")
        layout.addWidget(heading)
        layout.addWidget(QLabel("Choose the product that matches each spoken query."))

        self.table = QTableWidget(len(matches), 3)
        self.table.setHorizontalHeaderLabels(("Spoken Query", "Matched Product", "Quantity"))
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._rows = matches
        for row, entry in enumerate(matches):
            query_item = QTableWidgetItem(str(entry["query"]))
            query_item.setData(Qt.ItemDataRole.UserRole, entry["query"])
            self.table.setItem(row, 0, query_item)
            selector = QComboBox()
            for product in entry["matches"]:
                selector.addItem(str(product["name"]), product)
            self.table.setCellWidget(row, 1, selector)
            self.table.setItem(row, 2, QTableWidgetItem(f"{float(entry['quantity']):g}"))
        layout.addWidget(self.table, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        confirm = buttons.addButton("Confirm & Add to Cart", QDialogButtonBox.ButtonRole.AcceptRole)
        confirm.setStyleSheet("background: #0891B2; color: white; padding: 9px 16px; font-weight: 700;")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def selected_items(self) -> list[tuple[Any, float]]:
        selected = []
        for row, entry in enumerate(self._rows):
            selector = self.table.cellWidget(row, 1)
            product = selector.currentData()
            selected.append((product, float(entry["quantity"])))
        return selected


class SalesWindow(QWidget):
    """A complete counter screen with simple, transaction-safe SQLite writes."""

    def __init__(self, user_info: dict, database: str | Path | sqlite3.Connection = None, parent=None):
        super().__init__(parent)
        install_numeric_input_auto_select()
        self.user_info = user_info
        self.printer = SuperPOSPrinter(parent=self)
        self.hw_manager = HardwareManager()
        if database is None:
            database = DB_PATH
        self.connection = database if isinstance(database, sqlite3.Connection) else sqlite3.connect(str(database))
        self.connection.row_factory = sqlite3.Row
        self.connection.create_function("ACRONYM", 1, lambda s: "" if s is None else "".join(w[0].lower() for w in str(s).split() if w))
        self.db_manager = DatabaseManager(self.connection)
        self.db = self.db_manager
        self.whatsapp_message_queue = MessageQueueManager(self)
        self.db_manager.ensure_customer_balance_columns()
        threading.Thread(target=self.db_manager.get_voice_catalog_context, daemon=True).start()
        self.voice_item_add_enabled = self._setting_enabled("enable_voice_item_add")
        self.send_bill_message_on_checkout = self._setting_enabled(
            "send_bill_message_on_checkout"
        )
        self.default_billing_mode = self.db.get_setting(
            "default_billing_mode", "Retail"
        ).strip().title()
        self._editing_cart = False
        self.voice_thread = None
        self.voice_worker = None
        self.voice_qthread = None
        self._ensure_schema()
        self._refresh_product_cache()
        self._build_ui()
        self.barcode_buffer = ""
        self.last_key_time = datetime.now()
        self.barcode_submit_timer = QTimer(self)
        self.barcode_submit_timer.setSingleShot(True)
        self.barcode_submit_timer.timeout.connect(self._auto_submit_barcode)
        QApplication.instance().installEventFilter(self)
        self.load_customers()
        self._apply_default_bill_state()
        self.barcode_input.setFocus()

    def apply_assistant_action(self, action: dict) -> None:
        """Select a Khata customer requested by the voice assistant."""
        target_customer = str(action.get("target_customer", "") or "").strip()
        if not target_customer:
            return

        self.customer_type_combo.setCurrentIndex(1)
        display_names = [
            self.khata_customer_combo.itemText(index)
            for index in range(self.khata_customer_combo.count())
        ]
        customer_names = [display_name.split(" | ", 1)[0].strip() for display_name in display_names]
        matched_name = get_closest_match(target_customer, customer_names)
        if matched_name is None:
            self.khata_customer_combo.setFocus()
            return

        matched_index = customer_names.index(matched_name)
        self.khata_customer_combo.setCurrentIndex(matched_index)
        self.khata_customer_combo.setFocus()

    # ==================== HOLD BILL / PARK SALE FUNCTIONALITY ====================
    
    def _apply_default_bill_state(self) -> None:
        """Reset the sales form to the default billing state for a new bill."""
        self.wholesale_radio.setChecked(self.default_billing_mode == "Wholesale")
        self.retail_radio.setChecked(self.default_billing_mode != "Wholesale")
        self.customer_type_combo.blockSignals(True)
        self.customer_type_combo.setCurrentIndex(0)
        self.customer_type_combo.blockSignals(False)
        self.walk_in_name_input.clear()
        self.customer_phone_input.clear()
        self.khata_customer_combo.blockSignals(True)
        self.khata_customer_combo.setCurrentIndex(-1)
        if self.khata_customer_combo.lineEdit() is not None:
            self.khata_customer_combo.lineEdit().clear()
        self.khata_customer_combo.blockSignals(False)
        self._customer_type_changed(0)
        self._refresh_khata_warning()
        self.update_totals()

    def _setting_enabled(self, key: str) -> bool:
        value = self.db.get_setting(key, "false")
        return str(value).strip().casefold() in {"1", "true", "yes", "on"}

    def set_voice_item_add_enabled(self, enabled: bool) -> None:
        """Apply the AI Voice preference to the current counter widgets."""
        self.voice_item_add_enabled = bool(enabled)
        if hasattr(self, "btn_voice_order"):
            self.btn_voice_order.setVisible(self.voice_item_add_enabled)
        if hasattr(self, "voice_status_label"):
            self.voice_status_label.setVisible(self.voice_item_add_enabled)
        if hasattr(self, "voice_action"):
            self.voice_action.setEnabled(self.voice_item_add_enabled)

    def refresh_runtime_settings(self) -> None:
        """Apply operational preferences changed while this counter is open."""
        self.set_voice_item_add_enabled(
            self._setting_enabled("enable_voice_item_add")
        )
        self.send_bill_message_on_checkout = self._setting_enabled(
            "send_bill_message_on_checkout"
        )
        mode = self.db.get_setting("default_billing_mode", "Retail").strip().title()
        self.default_billing_mode = mode if mode in {"Retail", "Wholesale"} else "Retail"
        if hasattr(self, "cart") and self.cart.rowCount() == 0:
            self.wholesale_radio.setChecked(self.default_billing_mode == "Wholesale")
            self.retail_radio.setChecked(self.default_billing_mode != "Wholesale")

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
            unit_item = self.cart.item(row, 6)
            unit = normalize_unit(unit_item.text() if unit_item else "pcs")
            barcode_item = self.cart.item(row, 0)
            barcode = barcode_item.text() if barcode_item else ""
            product = self.connection.execute(
                "SELECT * FROM products WHERE id = ?", (product_id,)
            ).fetchone() if product_id else None
            cost_price = 0.0
            if product:
                cost_price = float(
                    (product["cost_price"] if "cost_price" in product.keys() else None)
                    or (product["buy_price"] if "buy_price" in product.keys() else 0.0)
                    or 0.0
                )
            
            cart_items.append({
                'product_id': product_id,
                'name': name_item,
                'cost_price': cost_price,
                'qty': qty,
                'quantity': qty,
                'price': price,
                'discount_percent': discount_pct,
                'total': total,
                'subtotal': total,
                'barcode': barcode,
                'unit': unit,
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
                    (name.strip(), float(total_items), float(total_amount), cart_json, datetime.now().isoformat())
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
                row = self.cart.rowCount()
                self.cart.insertRow(row)
                quantity = float(item_data.get("quantity", item_data.get("qty", 1)) or 1)
                price = float(item_data.get("price", 0.0) or 0.0)
                subtotal = float(item_data.get("subtotal", item_data.get("total", price * quantity)) or 0.0)
                self._set_item(row, 0, item_data.get("barcode", ""), item_data.get("product_id"))
                self._set_item(row, 1, item_data.get("name", "Custom Item"))
                self._set_item(row, 2, price)
                self._set_item(row, 3, format_quantity_number(quantity))
                self._set_item(row, 4, f"{float(item_data.get('discount_percent', 0) or 0):g}%", editable=False)
                self._set_item(row, 5, subtotal, editable=False)
                self._set_item(row, 6, normalize_unit(item_data.get("unit")))
            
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
        if self.voice_qthread is not None and self.voice_qthread.isRunning():
            self.voice_qthread.quit()
            self.voice_qthread.wait()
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
                total_amount REAL NOT NULL DEFAULT 0,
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
        if "total_amount" not in sales_columns:
            cursor.execute("ALTER TABLE sales ADD COLUMN total_amount REAL NOT NULL DEFAULT 0")
            cursor.execute("UPDATE sales SET total_amount = COALESCE(net_total, gross_total, 0) WHERE total_amount IS NULL OR total_amount = 0")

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
        ensure_garment_unit_schema(self.connection)
        
        customer_columns = {row["name"] for row in cursor.execute("PRAGMA table_info(customers)")}
        if "prefix_code" not in customer_columns:
            cursor.execute("ALTER TABLE customers ADD COLUMN prefix_code TEXT")
        if "opening_balance" not in customer_columns:
            cursor.execute("ALTER TABLE customers ADD COLUMN opening_balance REAL NOT NULL DEFAULT 0")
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
        shop_name = str(get_shop_metadata().get("shop_name") or "Business Name")
        self.setWindowTitle(f"Sales & Billing Counter | {shop_name}")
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
        title = QLabel(f"SALES & BILLING COUNTER  //  {str(get_shop_metadata().get('shop_name') or 'BUSINESS NAME').upper()}"); title.setObjectName("title"); root.addWidget(title)

        controls = QFrame(); controls.setObjectName("panel"); grid = QGridLayout(controls); grid.setContentsMargins(14, 12, 14, 12)
        self.barcode_input = QLineEdit(); self.barcode_input.setPlaceholderText("Fast barcode scan — scan a barcode to add")
        self.barcode_input.returnPressed.connect(self.add_barcode)
        self.barcode_input.textChanged.connect(self._on_barcode_text_changed)
        self.search_input = QLineEdit(); self.search_input.setPlaceholderText("Search item by name or barcode…")
        self.search_input.textChanged.connect(self._on_search_text_changed)
        self.search_results = QComboBox(); self.search_results.setMinimumWidth(260); self.search_results.activated.connect(self.add_selected_search_item)
        self.btn_voice_order = QPushButton("🎙️ AI Voice Item Add (F5)")
        self.btn_voice_order.setCheckable(True)
        self.btn_voice_order.clicked.connect(self.toggle_voice_listening)
        self.btn_voice_order.setVisible(self.voice_item_add_enabled)
        self.voice_status_label = QLabel("")
        self.voice_status_label.setStyleSheet("color: #2563EB; font-weight: 700;")
        self.voice_status_label.setVisible(self.voice_item_add_enabled)
        self.voice_meter = QProgressBar()
        self.voice_meter.setRange(0, 100)
        self.voice_meter.setValue(0)
        self.voice_meter.setTextVisible(False)
        self.voice_meter.setMaximumWidth(110)
        self.voice_meter.setVisible(False)
        self.voice_meter.setStyleSheet(
            "QProgressBar { background: #E2E8F0; border: 1px solid #94A3B8; border-radius: 4px; }"
            "QProgressBar::chunk { background: #06B6D4; border-radius: 3px; }"
        )
        self.voice_pulse_timer = QTimer(self)
        self.voice_pulse_timer.setInterval(450)
        self.voice_pulse_timer.timeout.connect(self._pulse_voice_button)
        self._voice_pulse_on = False
        self.retail_radio, self.wholesale_radio = QRadioButton("Retail"), QRadioButton("Wholesale")
        self.retail_radio.setChecked(True)
        self.mode_group = QButtonGroup(self); self.mode_group.addButton(self.retail_radio); self.mode_group.addButton(self.wholesale_radio)
        self.retail_radio.toggled.connect(self._billing_mode_changed)
        self.customer_type_combo = QComboBox()
        self.customer_type_combo.addItem("Walk-in Customer", False)
        self.customer_type_combo.addItem("Khata Customer", True)
        self.customer_type_combo.setCurrentIndex(0)  # Default to walk-in customer
        self.customer_type_combo.currentIndexChanged.connect(self._customer_type_changed)
        self.walk_in_name_input = QLineEdit(); self.walk_in_name_input.setPlaceholderText("Enter walk-in customer's name")
        self.khata_customer_combo = QComboBox(); self.khata_customer_combo.setPlaceholderText("Search or Type Customer Name...")
        self.khata_customer_combo.setEditable(True)
        self.khata_customer_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        # Install focus event handler for auto-clear and auto-select on focus
        self.khata_customer_combo.focusInEvent = lambda event: self._on_khata_combo_focus_in(event)
        self.khata_customer_combo.lineEdit().returnPressed.connect(self._commit_khata_customer_selection)
        # Smart QCompleter with MatchContains mode for instant substring/partial name search
        self._setup_khata_completer()
        self.lbl_khata_warning = QLabel("")
        self.lbl_khata_warning.setVisible(False)
        self.lbl_khata_warning.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.customer_phone_input = QLineEdit()
        self.customer_phone_input.setPlaceholderText("Phone number for WhatsApp bill")
        self.customer_phone_input.setMaximumWidth(260)
        self.customer_phone_input.setMinimumHeight(36)
        # Connect to handle instant customer selection (Enter/Click) + auto-focus to barcode
        self.khata_customer_combo.currentIndexChanged.connect(self._on_khata_customer_selected)
        self.khata_customer_combo.currentIndexChanged.connect(self._refresh_khata_warning)
        self.customer_type_combo.currentIndexChanged.connect(self._refresh_khata_warning)
        customer_layout = QVBoxLayout(); customer_layout.setContentsMargins(0, 0, 0, 0); customer_layout.setSpacing(4)
        customer_layout.addWidget(self.customer_type_combo); customer_layout.addWidget(self.walk_in_name_input); customer_layout.addWidget(self.khata_customer_combo); customer_layout.addWidget(self.lbl_khata_warning)
        customer_layout.addWidget(QLabel("PHONE NUMBER")); customer_layout.addWidget(self.customer_phone_input)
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
        voice_controls = QHBoxLayout()
        voice_controls.addWidget(self.btn_voice_order)
        voice_controls.addWidget(self.voice_meter)
        voice_controls.addWidget(self.voice_status_label)
        voice_controls.addStretch()
        toolbar.insertLayout(4, voice_controls)
        self.voice_badge = QFrame()
        self.voice_badge.setObjectName("voice_badge")
        self.voice_badge.setStyleSheet(self._voice_badge_style(False))
        badge_shadow = QGraphicsDropShadowEffect(self)
        badge_shadow.setBlurRadius(14)
        badge_shadow.setOffset(0, 3)
        badge_shadow.setColor(QColor(15, 23, 42, 90))
        self.voice_badge.setGraphicsEffect(badge_shadow)
        badge_layout = QHBoxLayout(self.voice_badge)
        badge_layout.setContentsMargins(12, 6, 12, 6)
        self.lbl_badge_icon = QLabel("🔄")
        self.lbl_badge_text = QLabel("")
        badge_layout.addWidget(self.lbl_badge_icon)
        badge_layout.addWidget(self.lbl_badge_text, 1)
        self.voice_badge.setVisible(False)
        root.addWidget(self.voice_badge)
        self._voice_badge_pulse_on = False
        self._voice_badge_pulse_timer = QTimer(self)
        self._voice_badge_pulse_timer.setInterval(450)
        self._voice_badge_pulse_timer.timeout.connect(self._pulse_voice_badge)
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
        thermal = QPushButton("[ Print Thermal Receipt ]"); thermal.setObjectName("checkout"); thermal.clicked.connect(self._checkout_thermal)
        a5 = QPushButton("[ Print A5 Invoice ]"); a5.setObjectName("checkout"); a5.clicked.connect(self._checkout_a5)
        self.process_button = thermal
        bottom.addWidget(thermal); bottom.addWidget(a5)
        root.addWidget(totals)
        self._billing_mode_changed()
        self._customer_type_changed()
        
        # Register keyboard shortcuts
        self.addAction(self._create_shortcut(Qt.Key.Key_F6, self.hold_bill))
        self.addAction(self._create_shortcut(Qt.Key.Key_F7, self.show_held_bills_dialog))
        self.addAction(self._create_shortcut_sequence("Ctrl+Return", self._checkout_thermal))
        self.addAction(self._create_shortcut_sequence("Ctrl+Enter", self._checkout_thermal))
        self.voice_action = self._create_shortcut_sequence("F5", self.toggle_voice_listening)
        self.voice_action.setEnabled(self.voice_item_add_enabled)
        self.addAction(self.voice_action)
        self.set_voice_item_add_enabled(self.voice_item_add_enabled)
        self.shortcut_print_a5 = QShortcut(QKeySequence("Ctrl+P"), self)
        self.shortcut_print_a5.activated.connect(self._checkout_a5)
        self.shortcut_search_by_name = QShortcut(QKeySequence("Ctrl+S"), self)
        self.shortcut_search_by_name.activated.connect(self._focus_search_input)
        self.shortcut_focus_khata = QShortcut(QKeySequence("Ctrl+K"), self)
        self.shortcut_focus_khata.activated.connect(self._focus_khata_customer)

        self.activateWindow()
        self.barcode_input.setFocus()
        
        # Update held bills counter
        self._update_held_bills_count()

    def _focus_search_input(self) -> None:
        """Focus and select the product search field for immediate replacement."""
        self.search_input.setFocus()
        self.search_input.selectAll()

    def _focus_khata_customer(self) -> None:
        """Focus and select the editable Khata customer field."""
        self.khata_customer_combo.setFocus()
        line_edit = self.khata_customer_combo.lineEdit()
        if line_edit is not None:
            line_edit.selectAll()

    # ----------------------------- cart functions ----------------------------
    def toggle_voice_listening(self) -> None:
        """Toggle manual voice capture and processing."""
        if self.voice_thread is not None:
            self.btn_voice_order.setText("⚡ AI Processing...")
            self.btn_voice_order.setEnabled(False)
            self.voice_status_label.setText("Converting speech to text...")
            self.voice_thread.stop_and_process()
            return

        previous_thread = self.voice_qthread
        previous_worker = self.voice_worker
        if previous_thread is not None and previous_thread.isRunning():
            if previous_worker is not None:
                try:
                    previous_worker.finished.disconnect()
                except (RuntimeError, TypeError):
                    pass
            previous_thread.quit()
            previous_thread.wait()
        if previous_worker is not None:
            previous_worker.deleteLater()
        if previous_thread is not None:
            previous_thread.deleteLater()
        self.voice_worker = None
        self.voice_thread = None
        self.voice_qthread = None

        api_key = str(self.db.get_setting("gemini_api_key", "") or "").strip()
        if not api_key:
            api_key = str(self.db.get_setting("ai_api_key", "") or "").strip()
        if not api_key:
            self.btn_voice_order.setChecked(False)
            QMessageBox.warning(
                self,
                "API Key Missing",
                "Gemini API key nahi mili. Barah-e-karam Settings -> AI Tab mein ja kar apni API key save karein.",
            )
            return

        # Stage 1: Mic initialization (amber/orange "waiting" state)
        self.btn_voice_order.setChecked(True)
        self.btn_voice_order.setText("⏳ Mic ON ho raha hai...")
        self.btn_voice_order.setEnabled(False)
        self.btn_voice_order.setStyleSheet("QPushButton { background-color: #d97706; color: white; border-radius: 6px; padding: 8px; font-weight: 700; }")
        self.voice_status_label.setText("⏳ Initializing mic...")
        self.voice_meter.setValue(0)
        self.voice_meter.setVisible(False)  # Hidden until mic_ready
        
        self.voice_qthread = QThread(self)
        self.voice_worker = VoiceCommandThread(
            gemini_api_key=api_key,
            catalog_context=self.db.get_voice_catalog_context(),
        )
        self.voice_thread = self.voice_worker
        self.voice_worker.moveToThread(self.voice_qthread)
        
        # Connect hardware-ready signal for Stage 2 activation
        self.voice_thread.mic_ready.connect(self._on_mic_ready)
        
        self.voice_thread.status_changed.connect(self._on_voice_status_changed)
        self.voice_thread.audio_level_changed.connect(self.voice_meter.setValue)
        self.voice_thread.commands_detected.connect(
            self._handle_voice_cart_dispatch,
            Qt.ConnectionType.QueuedConnection,
        )
        self.voice_thread.error_occurred.connect(self._on_voice_error)
        self.voice_worker.finished.connect(self._voice_listening_finished)
        self.voice_worker.finished.connect(self._on_voice_worker_finished)
        self.voice_qthread.finished.connect(self._cleanup_voice_worker)
        self.voice_qthread.finished.connect(self.voice_worker.deleteLater)
        self.voice_qthread.started.connect(self.voice_worker.start_recording)
        self.voice_qthread.start()

    def _on_mic_ready(self) -> None:
        """Stage 2: Mic is actively recording; enable full voice UI."""
        # Play system chime for immediate feedback
        QApplication.beep()
        
        # Re-enable button for stop control
        self.btn_voice_order.setEnabled(True)
        self.btn_voice_order.setText("⏹️ AB BOLEN (Stop - F5)")
        # Pulsing red border for active recording
        self.btn_voice_order.setStyleSheet("QPushButton { background-color: #dc2626; color: white; border: 2px solid #dc2626; border-radius: 6px; padding: 8px; font-weight: 700; }")
        
        # Green banner showing mic is ready
        self.voice_status_label.setText("🟢 Ab bolein... (Mic tayar hai)")
        self.voice_status_label.setStyleSheet("color: #16a34a; font-weight: 700; background-color: #dcfce7; padding: 4px 8px; border-radius: 4px;")
        
        # Activate audio meter visualization
        self.voice_meter.setVisible(True)
        self.voice_pulse_timer.start()

    def _on_voice_status_changed(self, status: str) -> None:
        self.voice_status_label.setText(status)

    def _on_voice_error(self, message: str) -> None:
        self.voice_status_label.setText(f"Voice error: {message}")
        QApplication.beep()

    def _voice_listening_finished(self) -> None:
        self.voice_pulse_timer.stop()
        self.btn_voice_order.setStyleSheet("")
        self.btn_voice_order.setChecked(False)
        self.btn_voice_order.setText("🎙️ AI Voice Item Add (F5)")
        self.btn_voice_order.setEnabled(True)
        self.voice_status_label.setStyleSheet("color: #2563EB; font-weight: 700;")  # Reset to default blue
        self.voice_meter.setValue(0)
        self.voice_meter.setVisible(False)

    def _on_voice_worker_finished(self) -> None:
        """Stop the hosting thread after the worker has fully returned from run logic."""
        if self.voice_qthread is not None:
            self.voice_qthread.quit()

    def _cleanup_voice_worker(self) -> None:
        """Clear ownership only after the worker thread has stopped."""
        thread = self.voice_qthread
        self.voice_worker = None
        self.voice_thread = None
        self.voice_qthread = None
        if thread is not None:
            thread.deleteLater()

    def _pulse_voice_button(self) -> None:
        self._voice_pulse_on = not self._voice_pulse_on
        border = "#DC2626" if self._voice_pulse_on else "#FCA5A5"
        self.btn_voice_order.setStyleSheet(f"QPushButton {{ border: 2px solid {border}; }}")

    def _pulse_voice_badge(self) -> None:
        self._voice_badge_pulse_on = not self._voice_badge_pulse_on
        self.lbl_badge_icon.setText("⚡" if self._voice_badge_pulse_on else "🔄")

    def _handle_voice_cart_dispatch(self, data: dict) -> None:
        """Queue voice items for visible, sequential cart insertion."""
        print(">>> [VOICE STEP 1] Payload Received:", data)
        entries = data.get("items")
        if not isinstance(entries, list) or not entries:
            self.voice_status_label.setText("⚠️ Koi product samajh nahi aayi")
            QMessageBox.information(self, "Voice Order", "Koi product samajh nahi aayi. Barah-e-karam dobara bolein.")
            return

        if getattr(self, "_voice_timer", None) is not None:
            self._voice_timer.stop()
        self._pending_voice_items = entries
        self._voice_item_idx = 0
        self._voice_added_count = 0
        self._voice_unmatched = []
        self.voice_badge.setStyleSheet(self._voice_badge_style(False))
        self.voice_badge.setVisible(True)
        self._voice_badge_pulse_timer.start()
        self._voice_timer = QTimer(self)
        self._voice_timer.setInterval(60)
        self._voice_timer.timeout.connect(self._process_next_voice_item)
        self._voice_timer.start()

    @staticmethod
    def _voice_badge_style(success: bool = False) -> str:
        color = "#16a34a" if success else "#38bdf8"
        return (
            f"QFrame#voice_badge {{ background-color: #0f172a; color: {color}; "
            f"border: 1px solid {color}; border-radius: 10px; padding: 6px 12px; }}"
            f"QLabel {{ color: {color}; font-weight: 700; }}"
        )

    def _process_next_voice_item(self) -> None:
        total = len(self._pending_voice_items)
        if self._voice_item_idx >= total:
            self._finish_voice_batch(total)
            return

        entry = self._pending_voice_items[self._voice_item_idx]
        query = str(entry.get("item_query", "") or entry.get("matched_name", "") or entry.get("exact_name", "")).strip()
        try:
            quantity = float(entry.get("quantity", 1.0))
        except (TypeError, ValueError):
            quantity = 1.0
        display_name = str(entry.get("matched_name") or entry.get("exact_name") or query or "Unknown item")
        self.lbl_badge_text.setText(f"⚡ Adding {self._voice_item_idx + 1}/{total}: {display_name} (Qty: {quantity:g})")

        try:
            product_id = entry.get("product_id")
            product = None
            if product_id is not None:
                product_row = self.db.connection.execute("SELECT * FROM products WHERE id = ?", (int(product_id),)).fetchone()
                if product_row:
                    product = dict(product_row)
            if product is None and query:
                matches = self.db.search_products_fuzzy_match(query, limit=5, min_score=0.50)
                if len(matches) == 1:
                    product = dict(matches[0])
                elif len(matches) > 1:
                    dialog = VoiceOrderReviewDialog([{"query": query, "quantity": quantity, "matches": matches}], self)
                    if dialog.exec() == QDialog.DialogCode.Accepted:
                        selected = dialog.selected_items()
                        product = dict(selected[0][0]) if selected else None
            if product is None:
                self._voice_unmatched.append(query or display_name)
            else:
                product.setdefault("id", product.get("product_id"))
                product.setdefault("name", query)
                product.setdefault("barcode", "")
                product.setdefault("retail_price", product.get("price", 0.0))
                product.setdefault("stock_quantity", product.get("stock", 0.0))
                product.setdefault("wholesale_price", product.get("retail_price", 0.0))
                self._add_product_to_cart(product, qty=quantity)
                self._voice_added_count += 1
                self.cart.scrollToBottom()
        except Exception as exc:
            traceback.print_exc()
            self._voice_unmatched.append(query or display_name)

        self._voice_item_idx += 1
        if self._voice_item_idx >= total:
            self._finish_voice_batch(total)

    def _finish_voice_batch(self, total: int) -> None:
        if self._voice_timer is not None:
            self._voice_timer.stop()
        self._voice_badge_pulse_timer.stop()
        self._recalculate_sales_totals()
        self.cart.update()
        self.cart.viewport().update()
        QApplication.beep()
        self.voice_badge.setStyleSheet(self._voice_badge_style(True))
        self.lbl_badge_text.setText(f"✅ All {total} items added to cart!")
        QTimer.singleShot(3500, self.voice_badge.hide)
        if self._voice_unmatched:
            QMessageBox.information(
                self,
                "Voice Order - Summary",
                f"✅ {self._voice_added_count} items added.\n\n⚠️ Not found:\n• {chr(10).join(self._voice_unmatched)}",
            )

    def _on_voice_commands_detected(self, data: dict) -> None:
        """Backward-compatible alias for older voice worker connections."""
        self._handle_voice_cart_dispatch(data)

    def add_product_to_cart(self, product: Any, qty: float = 1.0) -> None:
        """Dispatch a voice result through the normal cart insertion path."""
        self.add_product(product, quantity=qty)

    def _add_product_to_cart(self, product: Any, qty: float = 1.0) -> None:
        self.add_product_to_cart(product, qty=qty)

    def price_column(self) -> str: return "retail_price"

    def _wholesale_discount_percent(self, retail_price: float, wholesale_price: float) -> float:
        if retail_price > 0 and wholesale_price > 0 and retail_price >= wholesale_price:
            return round(((retail_price - wholesale_price) / retail_price) * 100, 2)
        return 0.0

    def _product_discount_percent(self, product: Any, retail_price: float, wholesale_price: float) -> float:
        """Use a saved product percentage when available, otherwise derive it."""
        keys = product.keys() if hasattr(product, "keys") else ()
        for key in ("discount_percent", "discount_pct", "disc_pct"):
            if key in keys and product[key] not in (None, ""):
                return round(max(0.0, float(product[key])), 2)
        return self._wholesale_discount_percent(retail_price, wholesale_price)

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

    def _billing_mode_changed(self, _checked: bool = False) -> None:
        wholesale = self.wholesale_radio.isChecked()
        self.cart.setColumnHidden(4, False)
        self.retail_bill_discount_input.setVisible(True)
        self._editing_cart = True
        for row in range(self.cart.rowCount()):
            product_id = self.cart.item(row, 0).data(Qt.ItemDataRole.UserRole)
            if product_id is not None:
                product = self.connection.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
                if product:
                    retail_price = float(product['retail_price'])
                    wholesale_price = float(product['wholesale_price'])
                    discount_percent = self._product_discount_percent(product, retail_price, wholesale_price) if wholesale else 0.0
                    self._set_item(row, 2, retail_price)
                    self._set_item(row, 4, f"{discount_percent:g}%", editable=True)
            else:
                self._set_item(row, 4, "0%", editable=True)
            discount_item = self.cart.item(row, 4)
            if discount_item:
                flags = discount_item.flags()
                discount_item.setFlags(flags | Qt.ItemFlag.ItemIsEditable)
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

    def _refresh_product_cache(self) -> None:
        """Refresh once after product changes; keystrokes never query SQLite."""
        try:
            self.cached_products = self.connection.execute("SELECT * FROM products ORDER BY name COLLATE NOCASE").fetchall()
        except sqlite3.Error:
            self.cached_products = []
        self.smart_search = SmartSearchEngine(self.cached_products)

    def _on_search_text_changed(self, term: str) -> None:
        self.update_search_results(term)

    def update_search_results(self, term: str) -> None:
        """Instant in-memory ranked search for the sales product picker."""
        self.search_results.blockSignals(True)
        self.search_results.clear()

        try:
            search_term = (term or "").strip()
            ranked_rows = self.smart_search.search(search_term, limit=50)
            for row in ranked_rows:
                display_text = f"{self._get_product_field(row, 'name')}  [{self._get_product_field(row, 'barcode') or 'no barcode'}]"
                self.search_results.addItem(display_text, self._get_product_field(row, 'id'))
        except Exception as e:
            print(f"Search error: {e}")

        self.search_results.blockSignals(False)

    def add_selected_search_item(self) -> None:
        product_id = self.search_results.currentData()
        if product_id is not None:
            row = next((item for item in self.cached_products if self._get_product_field(item, "id") == str(product_id)), None)
            if row: self.add_product(row)
        self.search_input.clear(); self.barcode_input.setFocus()

    def add_product(self, product: sqlite3.Row, quantity: float = 1) -> None:
        product_unit = normalize_unit(product["unit"] if "unit" in product.keys() else "pcs")
        for row in range(self.cart.rowCount()):
            if (
                self.cart.item(row, 0).data(Qt.ItemDataRole.UserRole) == product['id']
                and normalize_unit(self.cart.item(row, 6).text()) == product_unit
            ):
                self._set_item(
                    row,
                    3,
                    format_quantity_number(
                        self._number(self.cart.item(row, 3)) + quantity
                    ),
                )
                self.recalculate_row(self.cart.item(row, 3))
                return
        row = self.cart.rowCount(); self.cart.insertRow(row)
        retail_price = float(product['retail_price'])
        wholesale_price = float(product['wholesale_price'])
        discount_percent = 0.0
        price_editable = True
        discount_editable = self.wholesale_radio.isChecked()
        if self.wholesale_radio.isChecked():
            discount_percent = self._product_discount_percent(product, retail_price, wholesale_price)
        self._set_item(row, 0, product['barcode'] or "", product['id'])
        barcode_item = self.cart.item(row, 0)
        if barcode_item is not None:
            barcode_item.setData(Qt.ItemDataRole.UserRole + 1, wholesale_price)
        self._set_item(row, 1, product['name'])
        self._set_item(row, 2, retail_price, editable=price_editable); self._set_item(row, 3, format_quantity_number(quantity)); self._set_item(row, 4, f"{discount_percent:g}%", editable=discount_editable); self._set_item(row, 5, retail_price * quantity, editable=False)
        self._set_item(row, 6, product_unit, editable=False)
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
        quantity_input = QDoubleSpinBox()
        quantity_input.setDecimals(3)
        quantity_input.setSingleStep(1.0)
        unit_input = QComboBox()
        for unit_key in ("pcs", "meter", "gaz"):
            unit_input.addItem(UNIT_LABELS[unit_key], unit_key)
        quantity_input.setRange(0.001, 99999)
        quantity_input.setValue(1)

        layout.addRow("Product Name", name_input)
        layout.addRow("Unit Price", price_input)
        layout.addRow("Quantity", quantity_input)
        layout.addRow("Unit", unit_input)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        item_name = name_input.text().strip()
        unit_price = float(price_input.value())
        quantity = float(quantity_input.value())
        unit = normalize_unit(unit_input.currentData())

        if not item_name:
            QMessageBox.warning(self, "Missing Item Name", "Please enter a product name for the custom item.")
            return
        if not is_valid_quantity(quantity, unit):
            QMessageBox.warning(
                self, "Invalid Quantity",
                "Piece quantities must be whole numbers; meter and gaz quantities may be fractional.",
            )
            return

        self.add_custom_item(item_name, unit_price, quantity, unit)

    def add_custom_item(self, name: str, unit_price: float, quantity: int = 1, unit: str = "pcs") -> None:
        try:
            product = self.db.add_quick_custom_product(
                name, unit_price, stock_quantity=10, unit=normalize_unit(unit)
            )
            self.add_product(product, quantity=quantity)
            self.voice_status_label.setText("✅ Custom item stock mein add ho gaya (Stock: 10)")
        except Exception as e:
            QMessageBox.critical(self, "Custom Item Error", f"Failed to add custom item: {e}")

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

    def _cart_raw_items(self) -> list[dict[str, Any]]:
        items = []
        for row in range(self.cart.rowCount()):
            product_id = self.cart.item(row, 0).data(Qt.ItemDataRole.UserRole) if self.cart.item(row, 0) else None
            product_info = self.connection.execute(
                "SELECT * FROM products WHERE id=?",
                (product_id,),
            ).fetchone() if product_id else None
            unit = (
                product_info["unit"]
                if product_info is not None and "unit" in product_info.keys()
                else self.cart.item(row, 6).text()
                if self.cart.item(row, 6)
                else "pcs"
            )
            items.append({
                "product_id": product_id,
                "barcode": self.cart.item(row, 0).text() if self.cart.item(row, 0) else "",
                "name": product_info["name"] if product_info else (self.cart.item(row, 1).text() if self.cart.item(row, 1) else "Custom Item"),
                "category": product_info["category"] if product_info else "Custom",
                "price": self._number(self.cart.item(row, 2)),
                "quantity": self._number(self.cart.item(row, 3)),
                "unit": normalize_unit(unit),
                "discount_percent": self._number(self.cart.item(row, 4)),
                "wholesale_price": float(product_info["wholesale_price"] or 0.0) if product_info else 0.0,
                "cost_price": float(product_info["buy_price"] or 0.0) if product_info else 0.0,
            })
        return items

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
            discount_percent = float(discount_item.text().replace(",", "").replace("%", "")) if discount_item else 0.0
        except ValueError:
            discount_percent = 0.0

        payload = calculate_cart_payload([{
            "quantity": quantity,
            "price": unit_price,
            "discount_percent": discount_percent,
        }])
        return float(payload["items"][0]["total"]) if payload["items"] else 0.0

    def recalculate_row(self, item: QTableWidgetItem) -> None:
        if self._editing_cart or item.column() not in (2, 3, 4):
            return

        row = item.row()
        self.cart.blockSignals(True)
        try:
            if item.column() == 4:
                self._set_item(row, 4, f"{self._number(item):g}%", editable=True)

            total = self._calc_row_total(row)
            self._set_item(row, 5, total, editable=False)
        finally:
            self.cart.blockSignals(False)

        self._recalculate_sales_totals()

    def recalculate_all_rows(self) -> None:
        self._editing_cart = True
        self.cart.blockSignals(True)
        try:
            for row in range(self.cart.rowCount()):
                total = self._calc_row_total(row)
                self._set_item(row, 5, total, editable=False)
        finally:
            self.cart.blockSignals(False)
            self._editing_cart = False
        self._recalculate_sales_totals()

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

    def _recalculate_sales_totals(self) -> None:
        payload = calculate_cart_payload(
            self._cart_raw_items(),
            bill_discount=self._number(self.retail_bill_discount_input),
            is_wholesale=self.wholesale_radio.isChecked(),
        )
        self.cart.blockSignals(True)
        try:
            for row, item in enumerate(payload["items"]):
                self._set_item(row, 5, item["total"], editable=False)
        finally:
            self.cart.blockSignals(False)
        self.gross_label.setText(f"Gross: Rs {payload['gross_total']:,.2f}")
        line_discount = payload["total_discount_given"] - payload["bill_discount"]
        self.discount_label.setText(f"Line Discounts: Rs {line_discount:,.2f}")
        self.net_label.setText(f"Net: Rs {payload['net_payable']:,.2f}")
        self.update_remaining_balance()

    def update_totals(self) -> None:
        """Compatibility wrapper for callers that refresh the cart totals."""
        self._recalculate_sales_totals()

    def load_customers(self) -> None:
        selected_id = self.khata_customer_combo.currentData() if self.khata_customer_combo.currentIndex() > 0 else None
        self.khata_customer_combo.blockSignals(True)
        self.khata_customer_combo.clear()
        # Do NOT add dummy "Select Khata account" text; use placeholder instead
        rows = self.connection.execute(
            """
            SELECT c.id, c.name, COALESCE(c.phone, '') AS phone,
                   COALESCE(c.opening_balance, 0) + COALESCE(SUM(l.debit), 0) - COALESCE(SUM(l.credit), 0) AS balance
            FROM customers c
            LEFT JOIN customer_ledger l ON l.customer_id = c.id
            WHERE c.is_khata = 1
            GROUP BY c.id, c.name, c.phone, c.opening_balance
            ORDER BY c.name
            """
        ).fetchall()
        for row in rows:
            balance = float(row['balance'] or 0.0)
            display_text = f"{row['name']} | {row['phone']} | Prev Bal: Rs. {balance:,.0f}" if row['phone'] else f"{row['name']} | Prev Bal: Rs. {balance:,.0f}"
            self.khata_customer_combo.addItem(display_text, row['id'])
            index = self.khata_customer_combo.count() - 1
            self.khata_customer_combo.setItemData(index, row['id'], Qt.ItemDataRole.UserRole)
        # Set index to -1 so placeholder is shown when no customer selected
        self.khata_customer_combo.setCurrentIndex(-1)
        # Try to restore previous selection if it exists
        if selected_id is not None:
            index = self.khata_customer_combo.findData(selected_id)
            if index >= 0: self.khata_customer_combo.setCurrentIndex(index)
        self.khata_customer_combo.blockSignals(False)
        # Re-setup completer with updated customer list for instant substring search
        self._setup_khata_completer()

    def _customer_type_changed(self, _index: int = -1) -> None:
        is_khata = bool(self.customer_type_combo.currentData())
        self.walk_in_name_input.setVisible(not is_khata)
        self.khata_customer_combo.setVisible(is_khata)
        self.paid_amount_input.setVisible(is_khata)
        self.remaining_balance_label.setVisible(is_khata)
        if not is_khata:
            self.paid_amount_input.setValue(0.0)
            self.remaining_balance_label.setText("Remaining: Rs 0.00")
        self._refresh_khata_warning()
        # Clear khata combo if switching to walk-in
        if not is_khata:
            self.khata_customer_combo.setCurrentIndex(-1)
            self.customer_phone_input.clear()
        self.barcode_input.setFocus()
    
    def _on_khata_combo_focus_in(self, event: QEvent) -> None:
        """Auto-select-all when customer search input receives focus (allows immediate typing overwrite)."""
        # Call parent class focusInEvent first
        super(QComboBox, self.khata_customer_combo).focusInEvent(event)
        # Auto-select all text in the line edit for immediate overwrite
        line_edit = self.khata_customer_combo.lineEdit()
        if line_edit is not None:
            line_edit.selectAll()

    def _setup_khata_completer(self) -> None:
        """Configure QCompleter with MatchContains mode for instant substring/partial name search."""
        # Build customer display list with name | phone | balance format
        customer_list = []
        for row in self.connection.execute(
            """
            SELECT c.name, COALESCE(c.phone, '') AS phone,
                   COALESCE(c.opening_balance, 0) + COALESCE(SUM(l.debit), 0) - COALESCE(SUM(l.credit), 0) AS balance
            FROM customers c
            LEFT JOIN customer_ledger l ON l.customer_id = c.id
            WHERE c.is_khata = 1
            GROUP BY c.id, c.name, c.phone, c.opening_balance
            ORDER BY c.name
            """
        ):
            balance = float(row['balance'] or 0.0)
            display_text = f"{row['name']} | {row['phone']} | Prev Bal: Rs. {balance:,.0f}" if row['phone'] else f"{row['name']} | Prev Bal: Rs. {balance:,.0f}"
            customer_list.append(display_text)
        
        # Create QCompleter with MatchContains filter mode (matches anywhere in string)
        completer = QCompleter(customer_list, self)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)  # Matches anywhere in name/phone/balance
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)  # Case-insensitive matching
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)  # Show dropdown popup
        
        # Attach completer to khata customer combo line edit
        self.khata_customer_combo.setCompleter(completer)
        completer.activated.connect(self._commit_khata_customer_selection)

    def _commit_khata_customer_selection(self, text: str = "") -> None:
        """Commit the highlighted or typed Khata customer and continue to barcode entry."""
        line_edit = self.khata_customer_combo.lineEdit()
        selected_text = (text or (line_edit.text() if line_edit is not None else "")).strip()
        if not selected_text:
            return

        customer_index = self.khata_customer_combo.findText(selected_text, Qt.MatchFlag.MatchExactly)
        if customer_index < 0 and self.khata_customer_combo.completer() is not None:
            completion = self.khata_customer_combo.completer().currentCompletion().strip()
            if completion:
                customer_index = self.khata_customer_combo.findText(completion, Qt.MatchFlag.MatchExactly)
        if customer_index < 0:
            return

        self.khata_customer_combo.setCurrentIndex(customer_index)
        self.khata_customer_combo.completer().popup().hide()
        self._on_khata_customer_selected()

    def _on_khata_customer_selected(self) -> None:
        """Handle instant customer selection when user presses Enter or clicks from completer popup.
        Resolves customer_id and auto-focuses to barcode input for ultra-fast billing."""
        # Only process if a valid customer is selected (index >= 0)
        if self.khata_customer_combo.currentIndex() < 0:
            self.customer_phone_input.clear()
            return

        customer_id = self.khata_customer_combo.currentData()
        customer_row = self.connection.execute(
            "SELECT phone FROM customers WHERE id = ?",
            (customer_id,),
        ).fetchone()
        self.customer_phone_input.setText(str(customer_row["phone"] or "") if customer_row else "")
        
        # Customer data automatically updated via currentIndexChanged connected to _refresh_khata_warning
        # which fetches balance and updates warning label
        
        # Auto-focus to barcode input for ultra-fast billing workflow
        self.barcode_input.setFocus()
        self.barcode_input.clear()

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

        balance = self.db_manager.get_customer_real_balance(customer_id)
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

    def _dispatch_invoice_whatsapp(
        self,
        customer_name: str,
        customer_phone: Any,
        invoice_no: str,
        bill_total: float,
        amount_paid: float,
        current_khata_balance: float,
        timestamp: str | None = None,
        is_account_holder: bool = False,
        items_summary: str = "",
        pdf_path: str | Path | None = None,
    ) -> bool:
        """Queue an invoice WhatsApp message after printing, without blocking the sales flow."""
        display_name = (customer_name or "Customer").strip() or "Customer"
        if display_name.lower() in {"walk-in", "walk in", "walkin", "n/a", "na"}:
            return False

        formatted_phone = _format_whatsapp_phone_number(customer_phone)
        if not formatted_phone:
            return False

        shop_name = self._load_shop_info().get("business_name") or get_shop_metadata().get("shop_name") or "Business Name"
        message = build_invoice_whatsapp_message(
            customer_name=display_name,
            invoice_no=invoice_no,
            date_time=timestamp,
            shop_name=shop_name,
            total_bill=float(bill_total or 0.0),
            paid_amount=float(amount_paid or 0.0),
            new_khata_balance=float(current_khata_balance or 0.0),
            items_summary=items_summary,
        )

        try:
            return self.whatsapp_message_queue.enqueue(formatted_phone, message, pdf_path)
        except Exception:
            return False

    def _dispatch_checkout_whatsapp_text(
        self,
        customer_phone: Any,
        bill_number: str,
        customer_name: str,
        total_amount: float,
        paid_amount: float,
        checkout_timestamp: str,
        is_khata_customer: bool,
    ) -> None:
        """Send a customer-type-aware checkout message without blocking the counter."""
        formatted_phone = self._format_phone_number(customer_phone)
        if not formatted_phone:
            return

        shop_name = (
            self._load_shop_info().get("business_name")
            or get_shop_metadata().get("shop_name")
            or "SuperPOS"
        )
        try:
            checkout_time = datetime.strptime(checkout_timestamp, "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            checkout_time = datetime.now()

        message_lines = [
            f"🛒 Thank you for shopping at {shop_name}!",
            "",
        ]
        if is_khata_customer and customer_name.strip():
            message_lines.append(f"👤 Name: {customer_name.strip()}")
        message_lines.extend(
            [
                f"🧾 Bill No: {bill_number}",
                f"📅 Date: {checkout_time:%Y-%m-%d}",
                f"⏰ Time: {checkout_time:%I:%M %p}",
                f"💰 Total Bill: Rs. {float(total_amount):,.2f}",
            ]
        )
        if is_khata_customer:
            message_lines.append(f"💵 Amount Paid: Rs. {float(paid_amount):,.2f}")
        message = "\n".join(message_lines)

        self.whatsapp_message_queue.enqueue(formatted_phone, message)

    @staticmethod
    def _format_phone_number(number: str | None) -> str:
        clean_num = str(number or "").strip().replace(" ", "").replace("-", "")
        if clean_num.startswith("03"):
            return "92" + clean_num[1:]
        if clean_num.startswith("+92"):
            return clean_num[1:]
        return clean_num

    def _show_print_confirmation(self, customer_name: str, customer_phone: Any, queued: bool) -> None:
        """Show the post-print confirmation immediately after successful printing."""
        if queued:
            display_name = (customer_name or "Customer").strip() or "Customer"
            display_phone = _display_whatsapp_phone(customer_phone)
            message = (
                "📄 Bill kamiyabi se print ho gaya hai!\n\n"
                f"📱 WhatsApp Status: Customer ({display_name} - {display_phone}) ko bill statement background mein send ho rahi hai.\n"
                "⏱️ Taqreeban 10 se 15 seconds ke andar customer ko WhatsApp par receive ho jayegi."
            )
            QMessageBox.information(self, "✅ Bill Printed & WhatsApp Queued", message)
            return

        QMessageBox.information(self, "✅ Bill Printed", "📄 Bill kamiyabi se print ho gaya hai!")

    def _cart_data(self) -> list[dict[str, Any]]:
        payload = calculate_cart_payload(
            self._cart_raw_items(),
            is_wholesale=self.wholesale_radio.isChecked(),
        )
        for item in payload["items"]:
            item["is_custom"] = item.get("product_id") is None
        return payload["items"]

    def _product_cost(self, product_id: int | None) -> float:
        if product_id is None: return 0.0
        row = self.connection.execute("SELECT buy_price FROM products WHERE id=?", (product_id,)).fetchone()
        return float(row[0]) if row else 0.0

    def _assign_customer_prefixes(self) -> None:
        used = {row[0] for row in self.connection.execute("SELECT prefix_code FROM customers WHERE prefix_code IS NOT NULL")}; sequence = 1
        for row in self.connection.execute("SELECT id FROM customers WHERE prefix_code IS NULL OR TRIM(prefix_code)='' ORDER BY id"):
            while chr(64 + sequence) in used: sequence += 1
            prefix = chr(64 + sequence); self.connection.execute("UPDATE customers SET prefix_code=? WHERE id=?", (prefix, row[0])); used.add(prefix); sequence += 1

    @staticmethod
    def resolve_immutable_sale_total(sale_row: sqlite3.Row | dict[str, Any] | None) -> float:
        """Return the persisted invoice total from the sale record, never by re-deriving from product prices."""
        if sale_row is None:
            return 0.0
        if isinstance(sale_row, sqlite3.Row):
            candidate_keys = ("total_amount", "net_total", "grand_total", "amount")
            for key in candidate_keys:
                if key in sale_row.keys():
                    value = sale_row[key]
                    if value is not None:
                        return float(value)
            return 0.0
        for key in ("total_amount", "net_total", "grand_total", "amount"):
            value = sale_row.get(key)
            if value is not None:
                return float(value)
        return 0.0

    @staticmethod
    def build_customer_ledger_entry(net_payable: float, cash_received: float) -> tuple[float, float]:
        """Persist the frozen sale total on the debit side and actual cash received on the credit side."""
        net_payable = max(0.0, float(net_payable or 0.0))
        cash_received = max(0.0, float(cash_received or 0.0))
        cash_received = min(cash_received, net_payable)
        return net_payable, cash_received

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

    def _checkout_thermal(self) -> None:
        self.checkout("thermal")

    def _checkout_a5(self) -> None:
        self.checkout("a5")

    def checkout(self, print_format: str) -> None:
        if print_format not in {"thermal", "a5"}:
            QMessageBox.warning(self, "Print Format Error", "Select either Thermal Receipt or A5 Invoice.")
            return

        khata_mode = bool(self.customer_type_combo.currentData())
        if khata_mode:
            customer_name_val = self.khata_customer_combo.currentText().strip()
        else:
            customer_name_val = self.walk_in_name_input.text().strip()

        if not customer_name_val:
            QMessageBox.warning(
                self,
                "Validation Error",
                "Customer name is required! Please enter a name or select 'Walk-in Customer' before printing."
            )
            if khata_mode:
                self.khata_customer_combo.setFocus()
            else:
                self.walk_in_name_input.setFocus()
            return

        raw_items = self._cart_raw_items()
        for item in raw_items:
            if not is_valid_quantity(item["quantity"], item["unit"]):
                QMessageBox.warning(
                    self,
                    "Invalid Quantity",
                    f"{item['name']}: Piece quantities must be whole numbers; "
                    "meter and gaz quantities must be greater than zero and use at most three decimals.",
                )
                return
        payload = calculate_cart_payload(
            raw_items,
            bill_discount=self._number(self.retail_bill_discount_input),
            is_wholesale=self.wholesale_radio.isChecked(),
        )
        items = payload["items"]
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
            customer_row = self.connection.execute(
                "SELECT name, phone FROM customers WHERE id = ?",
                (customer_id,),
            ).fetchone()
            customer_name = (customer_row["name"] if customer_row and customer_row["name"] else "Customer").strip()
            customer_phone = customer_row["phone"] if customer_row else None
        else:
            customer_id = None
            customer_name = customer_name_val
            customer_phone = None

        previous_khata = 0.0
        if khata:
            try:
                previous_khata = float(self.db.get_customer_real_balance(customer_id) or 0.0)
            except (TypeError, ValueError, sqlite3.Error):
                previous_khata = 0.0
        
        # Gross is based on the undiscounted unit rates; net uses frozen row totals.
        # The manual bill discount is applied once after all row-level discounts.
        gross = payload["gross_total"]
        discount = payload["bill_discount"]
        net = payload["net_payable"]
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        shop_info = self._load_shop_info()
        try:
            with self.connection:
                paid_amount = float(self.paid_amount_input.value()) if khata else net
                paid_amount = max(0.0, min(paid_amount, net))
                credit_amount = max(0.0, net - paid_amount) if khata else 0.0
                payment_summary = resolve_payment_breakdown(net, paid_amount, credit_amount)
                invoice = self._next_invoice(khata, customer_id)
                sale_id = self.connection.execute(
                    "INSERT INTO sales(invoice_no, customer_id, customer_name, cashier_username, is_khata, billing_mode, gross_total, cart_discount, net_total, total_amount, paid_amount, credit_amount, printed_format, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (invoice, customer_id, customer_name, cashier, int(khata), "Wholesale" if self.wholesale_radio.isChecked() else "Retail", gross, discount, net, net, paid_amount, credit_amount, print_format, timestamp)
                ).lastrowid
                
                for item in items:
                    # Store the entered percentage for display and the frozen discounted line total.
                    self.connection.execute("INSERT INTO sale_items(sale_id,product_id,barcode,item_name,unit_price,quantity,discount,discount_percent,total,cost_price,unit) VALUES(?,?,?,?,?,?,?,?,?,?,?)", (sale_id, item['product_id'], item['barcode'], item['name'], item['price'], item['quantity'], 0.0, item['discount_percent'], item['total'], item['cost_price'], normalize_unit(item.get("unit"))))
                    if item['product_id'] is not None:
                        self.connection.execute("UPDATE products SET stock=stock-? WHERE id=?", (item['quantity'], item['product_id']))
                self.db_manager.invalidate_catalog_cache()
                
                if khata:
                    debit_amount, credit_amount = self.build_customer_ledger_entry(net, paid_amount)
                    item_details = format_item_quantities(items)
                    description = (
                        f"Bill #{invoice} (Total: {net:,.2f}, Paid: {paid_amount:,.2f})"
                        + (f"; Items: {item_details}" if item_details else "")
                    )
                    self.connection.execute(
                        "INSERT INTO customer_ledger(customer_id,transaction_date,invoice_no,debit,credit,note,description) VALUES(?,?,?,?,?,?,?)",
                        (customer_id, timestamp, invoice, debit_amount, credit_amount, description, description),
                    )
                    self.db_manager.get_customer_real_balance(customer_id)

                snapshot_payload = create_invoice_snapshot(self.connection, sale_id, shop_info=shop_info)
                print_snapshot = snapshot_payload
        except sqlite3.Error as error:
            QMessageBox.critical(self, "Sale not saved", f"The transaction was rolled back safely.\\n{error}"); return

        paid_amount = float(self.paid_amount_input.value()) if khata else net
        entered_phone = self.customer_phone_input.text().strip()
        if entered_phone:
            customer_phone = entered_phone
        
        # --- Hardware Interactions ---
        if not khata and print_format == "thermal":
            self._call_hw_manager("open_cash_drawer")

        balance_due = max(0.0, net - paid_amount) if khata else 0.0

        new_khata_balance = 0.0
        if khata:
            customer_row = self.connection.execute(
                "SELECT phone FROM customers WHERE id = ?",
                (customer_id,),
            ).fetchone()
            if not customer_phone:
                customer_phone = customer_row["phone"] if customer_row else None
            new_khata_balance = self.db_manager.get_customer_real_balance(customer_id)
        total_khata_due = previous_khata + net - paid_amount if khata else 0.0

        if self.send_bill_message_on_checkout and customer_phone:
            self._dispatch_checkout_whatsapp_text(
                customer_phone=customer_phone,
                bill_number=invoice,
                customer_name=customer_name,
                total_amount=net,
                paid_amount=paid_amount,
                checkout_timestamp=timestamp,
                is_khata_customer=khata,
            )

        self.print_invoice(
            invoice,
            customer_name,
            items,
            gross,
            discount,
            net,
            print_format,
            timestamp,
            paid_amount,
            balance_due,
            credit_amount=credit_amount,
            customer_phone=customer_phone,
            is_account_holder=khata,
            new_khata_balance=new_khata_balance,
            previous_khata=previous_khata,
            total_khata_due=total_khata_due,
            sale_id=sale_id,
            sale_snapshot=locals().get('print_snapshot'),
            send_whatsapp_summary=False,
        )
        # Reset all sales fields to defaults
        self.cart.setRowCount(0)
        self.walk_in_name_input.clear()
        self.retail_bill_discount_input.clear()
        self.paid_amount_input.setValue(0.0)
        self._apply_default_bill_state()
        self.update_totals()
        self.barcode_input.setFocus()

    def update_remaining_balance(self) -> None:
        if not self.customer_type_combo.currentData():
            self.remaining_balance_label.setText("Remaining: Rs 0.00")
            return
        gross = sum(self._number(self.cart.item(r, 2)) * self._number(self.cart.item(r, 3)) for r in range(self.cart.rowCount()))
        retail_discount = self._number(self.retail_bill_discount_input) if self.retail_radio.isChecked() else 0
        discount = 0 if self.wholesale_radio.isChecked() else min(retail_discount, gross)
        net = gross - discount
        paid_amount = float(self.paid_amount_input.value())
        balance_due = max(0.0, net - paid_amount)
        self.remaining_balance_label.setText(f"Remaining: Rs {balance_due:,.2f}")

    def print_invoice(
        self,
        invoice: str,
        customer: str,
        items: list[dict[str, Any]],
        gross: float,
        discount: float,
        net: float,
        print_format: str,
        timestamp: str | None = None,
        paid_amount: float = 0.0,
        balance_due: float = 0.0,
        credit_amount: float = 0.0,
        customer_phone: Any = None,
        is_account_holder: bool = False,
        new_khata_balance: float = 0.0,
        previous_khata: float = 0.0,
        total_khata_due: float = 0.0,
        sale_id: int | None = None,
        sale_snapshot: dict[str, Any] | None = None,
        send_whatsapp_summary: bool = True,
    ) -> None:
        """Print the invoice using the appropriate printer module for thermal or A5 formats."""

        shop_info = self._load_shop_info()
        if sale_snapshot is None and sale_id is not None:
            sale_snapshot = get_invoice_snapshot_for_reprint(self.connection, sale_id, shop_info=shop_info)
        if sale_snapshot:
            items = sale_snapshot.get('items', items) or items
            gross = float(sale_snapshot.get('gross_total', gross))
            discount = float(sale_snapshot.get('cart_discount', discount))
            net = float(sale_snapshot.get('net_total', net))
            customer = str(sale_snapshot.get('customer_name') or customer)
            invoice = str(sale_snapshot.get('invoice_no') or invoice)
            shop_info = sale_snapshot.get('shop_info') or shop_info

        normalized_items = []
        normalized_gross = 0.0
        normalized_discount = float(sale_snapshot.get('cart_discount', discount) if sale_snapshot else discount or 0.0)

        for item in items:
            normalized = dict(item)
            quantity = float(normalized.get("qty", normalized.get("quantity", 1)) or 1)
            unit_price = float(normalized.get("price", normalized.get("unit_price", 0.0)) or 0.0)
            discount_percent = float(normalized.get("discount_percent", 0.0) or 0.0)

            normalized["price"] = unit_price
            normalized["unit_price"] = unit_price
            normalized["qty"] = quantity
            normalized["quantity"] = quantity
            normalized["unit"] = normalize_unit(normalized.get("unit"))
            normalized["discount_percent"] = discount_percent
            normalized["disc_pct"] = discount_percent
            # Preserve the frozen discounted line total from the sale snapshot.
            normalized["disc_amount"] = 0.0  # discount amounts not calculated at item level
            normalized["total"] = float(normalized.get("total", unit_price * quantity))
            normalized_items.append(normalized)
            normalized_gross += float(normalized["total"]) if normalized.get("total") is not None else unit_price * quantity
            # normalized_discount tracks order-level discounts only, not item-level

        normalized_net = max(0.0, normalized_gross - normalized_discount)

        whatsapp_items_summary = ", ".join(
            f"{item.get('name', 'Item')} x{format_quantity(item.get('qty', item.get('quantity', 1)), item.get('unit'))}"
            for item in normalized_items[:8]
        )
        if len(normalized_items) > 8:
            whatsapp_items_summary += f" +{len(normalized_items) - 8} more"

        if print_format == "thermal":
            thermal_items = [
                {
                    "name": str(item.get("name", "")),
                    "qty": item.get("qty", item.get("quantity", 1)),
                    "unit": normalize_unit(item.get("unit")),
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
                "previous_khata": float(previous_khata) if is_account_holder else 0.0,
                "total_khata_due": float(total_khata_due) if is_account_holder else 0.0,
                "payment_status": resolve_payment_breakdown(normalized_net, paid_amount, credit_amount).get("payment_status", "FULL CASH"),
                "shop_info": shop_info,
            }

            try:
                thermal_printer_name = self.db.get_setting("thermal_printer_name", "").strip()

                success, message = print_thermal_receipt(sale_data, printer_name=thermal_printer_name)
                if not success:
                    QMessageBox.critical(self, "Print Error", message)
                    return
                QMessageBox.information(self, "Receipt Printed", message)
                play_sale_complete_sound()
                queued = False
                if send_whatsapp_summary and is_account_holder and customer_phone:
                    try:
                        customer_message = build_invoice_whatsapp_message(
                            customer_name=customer,
                            invoice_no=invoice,
                            date_time=str(timestamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                            shop_name=self._load_shop_info().get("business_name") or get_shop_metadata().get("shop_name") or "Business Name",
                            total_bill=float(normalized_net),
                            paid_amount=float(paid_amount),
                            new_khata_balance=float(new_khata_balance),
                        )
                        queued = self._dispatch_invoice_whatsapp(
                            customer, customer_phone, invoice, float(normalized_net), float(paid_amount),
                            float(new_khata_balance), str(timestamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")), is_account_holder,
                            items_summary=whatsapp_items_summary,
                        )
                    except Exception:
                        queued = False
                if send_whatsapp_summary and not queued:
                    try:
                        queued = self._dispatch_invoice_whatsapp(
                            customer,
                            customer_phone,
                            invoice,
                            float(normalized_net),
                            float(paid_amount),
                            float(new_khata_balance),
                            timestamp=str(timestamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                            is_account_holder=is_account_holder,
                            items_summary=whatsapp_items_summary,
                        )
                    except Exception:
                        queued = False
                self._show_print_confirmation(customer, customer_phone, queued)
            except Exception as e:
                QMessageBox.critical(self, "Printing Error", f"Failed to print:\n{str(e)}")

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
                return
            play_sale_complete_sound()
            queued = False
            if send_whatsapp_summary and is_account_holder and customer_phone:
                try:
                    customer_message = build_invoice_whatsapp_message(
                        customer_name=customer,
                        invoice_no=invoice,
                        date_time=str(timestamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                        shop_name=self._load_shop_info().get("business_name") or get_shop_metadata().get("shop_name") or "Business Name",
                        total_bill=float(normalized_net),
                        paid_amount=float(paid_amount),
                        new_khata_balance=float(new_khata_balance),
                    )
                    queued = self._dispatch_invoice_whatsapp(
                        customer, customer_phone, invoice, float(normalized_net), float(paid_amount),
                        float(new_khata_balance), str(timestamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")), is_account_holder,
                        items_summary=whatsapp_items_summary,
                    )
                except Exception:
                    queued = False
            if send_whatsapp_summary and not queued:
                try:
                    queued = self._dispatch_invoice_whatsapp(
                        customer,
                        customer_phone,
                        invoice,
                        float(normalized_net),
                        float(paid_amount),
                        float(new_khata_balance),
                        timestamp=str(timestamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                        is_account_holder=is_account_holder,
                        items_summary=whatsapp_items_summary,
                    )
                except Exception:
                    queued = False
            self._show_print_confirmation(customer, customer_phone, queued)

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
                if not require_delete_pin(self, self.db_manager):
                    return
                bill = self.connection.execute(
                    "SELECT customer_name FROM held_sales WHERE id = ?", (bill_id,)
                ).fetchone()
                if bill is None:
                    raise LookupError("Held bill no longer exists.")
                soft_delete(
                    self.connection,
                    entity_type="Held sale",
                    table="held_sales",
                    record_id=bill_id,
                    summary=str(bill["customer_name"] or f"Held sale #{bill_id}"),
                )
                self.table.removeRow(row)
                QMessageBox.information(self, "Moved to Recycle Bin", "Held bill moved to the 30-day Recycle Bin.")
            except (sqlite3.Error, LookupError, ValueError) as e:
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
