"""Customer accounts, prefixed invoices, and payment ledger management."""
from __future__ import annotations

import sqlite3
import html
import webbrowser
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QMarginsF, Qt, QUrl, Slot

from db_helper import DB_PATH
from utils.db_path_resolver import get_resource_path
from utils.whatsapp_bridge_client import whatsapp_bridge_url
from utils.quantity_units import ensure_garment_unit_schema, format_item_quantities

try:
    # SuperPOS uses PySide6.  Do not create a PyQt6 widget here: passing a
    # PySide6 Qt.WidgetAttribute to a PyQt6 QWidget causes setAttribute's
    # "unexpected type 'WidgetAttribute'" error.
    from PySide6.QtGui import QAction, QDesktopServices, QFont, QPageLayout, QPageSize, QTextDocument
    from PySide6.QtPrintSupport import QPrintDialog, QPrinter
    from PySide6.QtWidgets import (
        QAbstractItemView, QApplication, QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
        QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
        QMessageBox, QPushButton, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem,
        QVBoxLayout, QWidget,
    )
except ImportError:
    from PyQt6.QtCore import QMarginsF, Qt, QUrl, Slot
    from PyQt6.QtGui import QAction, QDesktopServices, QFont, QPageLayout, QPageSize, QTextDocument
    from PyQt6.QtPrintSupport import QPrintDialog, QPrinter
    from PyQt6.QtWidgets import (
        QAbstractItemView, QApplication, QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
        QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
        QMessageBox, QPushButton, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem,
        QVBoxLayout, QWidget,
    )

from utils.pdf_utils import export_html_to_pdf
from database.db_manager import get_shop_metadata
from views.messaging_widget import ApiRequestThread
from utils.khata_reminders import ensure_khata_reminder_schema
from services.recycle_bin import soft_delete
from utils.delete_protection import require_delete_pin
from database.db_manager import DatabaseManager


class CustomerEditDialog(QDialog):
    """A dialog for editing an existing customer's details."""
    def __init__(self, customer_data: sqlite3.Row, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Edit Customer Account")
        self.setMinimumWidth(400)
        
        layout = QFormLayout(self)
        self.name_input = QLineEdit(customer_data['name'])
        self.phone_input = QLineEdit(customer_data['phone'])
        self.auto_reminder_enabled_check = QCheckBox(
            "Enable automatic WhatsApp Khata reminders"
        )
        self.auto_reminder_enabled_check.setChecked(
            bool(customer_data["auto_reminder_enabled"])
        )
        self.reminder_interval_spinbox = QSpinBox()
        self.reminder_interval_spinbox.setRange(0, 90)
        self.reminder_interval_spinbox.setSuffix(" days")
        self.reminder_interval_spinbox.setSpecialValueText("Use global default")
        self.reminder_interval_spinbox.setValue(
            int(customer_data["reminder_interval_days"] or 0)
        )
        self.reminder_interval_spinbox.setEnabled(
            self.auto_reminder_enabled_check.isChecked()
        )
        self.auto_reminder_enabled_check.toggled.connect(
            self.reminder_interval_spinbox.setEnabled
        )
        
        layout.addRow("Full Name / Shop:", self.name_input)
        layout.addRow("Phone Number:", self.phone_input)
        layout.addRow(self.auto_reminder_enabled_check)
        layout.addRow("Reminder Interval:", self.reminder_interval_spinbox)
        
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def get_details(self) -> dict[str, Any]:
        """Returns the updated customer details."""
        return {
            "name": self.name_input.text().strip(),
            "phone": self.phone_input.text().strip() or None,
            "auto_reminder_enabled": self.auto_reminder_enabled_check.isChecked(),
            "reminder_interval_days": self.reminder_interval_spinbox.value() or None,
        }


class CustomerWindow(QWidget):
    """Customer directory with per-account invoice prefixes and payment ledger."""

    def __init__(self, database: str | Path | sqlite3.Connection = None, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowState(Qt.WindowState.WindowMaximized)
        if database is None:
            database = DB_PATH
        self.connection = database if isinstance(database, sqlite3.Connection) else sqlite3.connect(str(database))
        self.connection.row_factory = sqlite3.Row
        self.selected_customer_id: int | None = None
        self._ensure_schema()
        self._build_ui()
        self.load_customers()

    def closeEvent(self, event):
        connection = getattr(self, "connection", None)
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                pass
            self.connection = None
        event.accept()
        self.deleteLater()

    def _ensure_schema(self) -> None:
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS customers (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL,
                phone TEXT, address TEXT, prefix_code TEXT UNIQUE, is_khata INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS customer_ledger (
                id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL,
                transaction_date TEXT NOT NULL, invoice_no TEXT,
                debit REAL NOT NULL DEFAULT 0, credit REAL NOT NULL DEFAULT 0,
                note TEXT, description TEXT, FOREIGN KEY(customer_id) REFERENCES customers(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS invoice_counters (
                counter_key TEXT PRIMARY KEY, last_number INTEGER NOT NULL DEFAULT 0
            );
        """)
        columns = {row["name"] for row in self.connection.execute("PRAGMA table_info(customers)")}
        if "phone" not in columns: self.connection.execute("ALTER TABLE customers ADD COLUMN phone TEXT")
        if "address" not in columns: self.connection.execute("ALTER TABLE customers ADD COLUMN address TEXT")
        if "prefix_code" not in columns: self.connection.execute("ALTER TABLE customers ADD COLUMN prefix_code TEXT")
        if "opening_balance" not in columns: self.connection.execute("ALTER TABLE customers ADD COLUMN opening_balance REAL NOT NULL DEFAULT 0")
        if "balance" not in columns: self.connection.execute("ALTER TABLE customers ADD COLUMN balance REAL NOT NULL DEFAULT 0")
        if "current_balance" not in columns: self.connection.execute("ALTER TABLE customers ADD COLUMN current_balance REAL NOT NULL DEFAULT 0")
        ledger_columns = {row["name"] for row in self.connection.execute("PRAGMA table_info(customer_ledger)")}
        if "description" not in ledger_columns: self.connection.execute("ALTER TABLE customer_ledger ADD COLUMN description TEXT")
        ensure_garment_unit_schema(self.connection)
        ensure_khata_reminder_schema(self.connection)
        self._assign_missing_prefixes()
        self.connection.commit()

    @staticmethod
    def prefix_from_sequence(sequence: int) -> str:
        """Convert 1, 2 ... 26, 27, 28 into A, B ... Z, AA, AB."""
        result = ""
        while sequence:
            sequence, remainder = divmod(sequence - 1, 26)
            result = chr(65 + remainder) + result
        return result

    def _assign_missing_prefixes(self) -> None:
        used = {row["prefix_code"] for row in self.connection.execute("SELECT prefix_code FROM customers WHERE prefix_code IS NOT NULL")}
        sequence = 1
        for customer in self.connection.execute("SELECT id FROM customers WHERE prefix_code IS NULL OR TRIM(prefix_code)='' ORDER BY id"):
            while self.prefix_from_sequence(sequence) in used: sequence += 1
            prefix = self.prefix_from_sequence(sequence)
            self.connection.execute("UPDATE customers SET prefix_code=? WHERE id=?", (prefix, customer["id"]))
            used.add(prefix); sequence += 1

    def next_invoice_number(self, customer_id: int | None = None) -> str:
        """Create continuous walk-in numbers or independent A1/B1/AA1 account series."""
        if customer_id is None:
            counter_key, prefix = "walk_in", ""
        else:
            row = self.connection.execute("SELECT prefix_code FROM customers WHERE id=?", (customer_id,)).fetchone()
            if row is None: raise ValueError("Customer account does not exist.")
            counter_key, prefix = f"customer_{customer_id}", row["prefix_code"]
        with self.connection:
            self.connection.execute("INSERT OR IGNORE INTO invoice_counters(counter_key,last_number) VALUES(?,0)", (counter_key,))
            self.connection.execute("UPDATE invoice_counters SET last_number=last_number+1 WHERE counter_key=?", (counter_key,))
            number = self.connection.execute("SELECT last_number FROM invoice_counters WHERE counter_key=?", (counter_key,)).fetchone()[0]
        return f"{prefix}{number}"

    def _build_ui(self) -> None:
        self.setWindowTitle("Customer Accounts & Advanced Invoice Ledger")
        self.setMinimumSize(1200, 720)
        self.setStyleSheet("""
            QWidget { background:#F8FAFC; color:#1E293B; font-family:'Segoe UI'; font-size:13px; }
            QFrame#panel { background:#FFFFFF; border:1px solid #E2E8F0; border-radius:10px; }
            QLabel#title { color:#1E293B; font-size:24px; font-weight:700; letter-spacing:1px; }
            QLabel#section { color:#1E3A8A; font-size:16px; font-weight:700; }
            QLineEdit, QDoubleSpinBox { background:#FFFFFF; color:#1E293B; border:1px solid #94A3B8; border-radius:6px; padding:8px; font-weight:600; }
            QLineEdit:focus, QDoubleSpinBox:focus { border:2px solid #2563EB; }
            QTableWidget { background:#FFFFFF; border:1px solid #E2E8F0; border-radius:8px; gridline-color:#94A3B8; color:#0F172A; alternate-background-color:#F1F5F9; }
            QTableWidget::item { padding:8px; border:1px solid #F1F5F9; }
            QTableWidget::item:alternate { background-color:#F1F5F9; }
            QHeaderView::section { background:#1E3A8A; color:#FFFFFF; border:0; padding:12px; font-weight:700; height:35px; }
            QPushButton { background:#2563EB; color:#FFFFFF; border:1px solid #2563EB; border-radius:8px; padding:9px 14px; font-weight:700; }
            QPushButton:hover { background:#1D4ED8; }
        """)
        root = QVBoxLayout(self); root.setContentsMargins(18, 16, 18, 18); root.setSpacing(12)
        title = QLabel("CUSTOMER ACCOUNTS  //  ADVANCED INVOICE LEDGER"); title.setObjectName("title"); root.addWidget(title)
        search_panel = QFrame(); search_panel.setObjectName("panel"); search_layout = QHBoxLayout(search_panel)
        self.search_input = QLineEdit(); self.search_input.setPlaceholderText("SMART LIVE SEARCH — name, shop prefix, or phone number..."); self.search_input.textChanged.connect(self.load_customers)
        add_customer = QPushButton("Add Customer Account"); add_customer.clicked.connect(self.show_customer_dialog)
        search_layout.addWidget(self.search_input, 1); search_layout.addWidget(add_customer); root.addWidget(search_panel)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.customer_table = QTableWidget(0, 6); self.customer_table.setHorizontalHeaderLabels(("Customer ID", "Prefix", "Full Name / Shop", "Phone", "Credit Balance", "Last Transaction"))
        self.customer_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows); self.customer_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection); self.customer_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers); self.customer_table.setShowGrid(True); self.customer_table.itemSelectionChanged.connect(self.load_selected_customer)
        self.customer_table.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self._create_customer_actions()
        customer_header = self.customer_table.horizontalHeader()
        customer_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        customer_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        customer_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        customer_header.resizeSection(2, 185)
        customer_header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        customer_header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        customer_header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        splitter.addWidget(self.customer_table)
        detail = QFrame(); detail.setObjectName("panel"); detail_layout = QVBoxLayout(detail)
        self.customer_name_label = QLabel("Select a customer account"); self.customer_name_label.setObjectName("section")
        self.customer_summary_label = QLabel("Prefix: —\nBalance: Rs 0.00")
        ledger_actions = QHBoxLayout()
        self.previous_credit_button = QPushButton("Add Previous Udhar"); self.previous_credit_button.clicked.connect(self.add_previous_credit); self.previous_credit_button.setEnabled(False)
        self.receive_payment_button = QPushButton("Receive Payment"); self.receive_payment_button.clicked.connect(self.receive_payment); self.receive_payment_button.setEnabled(False)
        self.manual_entry_button = QPushButton("Add Manual Entry"); self.manual_entry_button.clicked.connect(self._add_manual_entry); self.manual_entry_button.setEnabled(False)
        self.send_reminder_button = QPushButton("Send WhatsApp Reminder"); self.send_reminder_button.clicked.connect(self._send_whatsapp_reminder); self.send_reminder_button.setEnabled(False)
        detail_layout.addWidget(self.customer_name_label); detail_layout.addWidget(self.customer_summary_label)
        ledger_actions.addWidget(self.previous_credit_button); ledger_actions.addWidget(self.receive_payment_button); ledger_actions.addWidget(self.manual_entry_button); ledger_actions.addWidget(self.send_reminder_button); detail_layout.addLayout(ledger_actions)
        detail_layout.addWidget(QLabel("TRANSACTION HISTORY"))
        self.ledger_table = QTableWidget(0, 7); self.ledger_table.setHorizontalHeaderLabels(("Date", "Invoice #", "Items / Quantities", "Total Bill", "Paid Cash", "Remaining Added to Khata", "Running Balance")); self.ledger_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers); self.ledger_table.setShowGrid(True)
        ledger_header = self.ledger_table.horizontalHeader()
        ledger_header.setMinimumSectionSize(95)
        ledger_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        ledger_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        ledger_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        ledger_header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        ledger_header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        ledger_header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        ledger_header.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        # Allow actions on the ledger table (right-click) such as deleting a transaction
        self.ledger_table.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        delete_txn_action = QAction("Delete Transaction", self)
        delete_txn_action.triggered.connect(self.delete_selected_ledger_entry)
        self.ledger_table.addAction(delete_txn_action)
        self.status_label = QLabel("Ready")
        self.status_label.setStyleSheet("color: #1D4ED8; font-weight: 600;")
        detail_layout.addWidget(self.status_label)
        detail_layout.addWidget(self.ledger_table, 1); splitter.addWidget(detail); splitter.setSizes([650, 550]); root.addWidget(splitter, 1)

    def _create_customer_actions(self):
        edit_action = QAction("Edit Customer", self)
        edit_action.triggered.connect(self.edit_selected_customer)
        self.customer_table.addAction(edit_action)
        
        delete_action = QAction("Delete Customer", self)
        delete_action.triggered.connect(self.delete_selected_customer)
        self.customer_table.addAction(delete_action)

    @staticmethod
    def _format_phone_number(number: str | None) -> str:
        clean_num = str(number or "").strip().replace(" ", "").replace("-", "")
        if clean_num.startswith("03"):
            return "92" + clean_num[1:]
        if clean_num.startswith("+92"):
            return clean_num[1:]
        return clean_num

    def _send_whatsapp_reminder(self) -> None:
        """Send a balance reminder to the selected customer through the local bridge."""
        if self.selected_customer_id is None:
            return
        customer = self.connection.execute("SELECT name, phone FROM customers WHERE id = ?", (self.selected_customer_id,)).fetchone()
        if customer is None:
            return
        balance_row = self.connection.execute("SELECT COALESCE(SUM(debit - credit), 0) AS balance FROM customer_ledger WHERE customer_id = ?", (self.selected_customer_id,)).fetchone()
        balance = float(balance_row["balance"] or 0.0) if balance_row else 0.0
        if balance <= 0:
            self.status_label.setText("Selected customer has no outstanding khata balance.")
            return
        phone = self._format_phone_number(customer["phone"])
        if not phone:
            QMessageBox.warning(self, "Phone Missing", "This customer does not have a phone number saved for WhatsApp reminders.")
            return
        shop_name = str(get_shop_metadata().get("shop_name") or "Business Name")
        message = (
            f"Dear {customer['name']},\n\n"
            f"This is a gentle reminder from {shop_name}.\n"
            f"Your current outstanding balance is Rs. {balance:,.2f}.\n"
            "Please arrange to clear these dues at your earliest convenience.\n\n"
            "Thank you!"
        )
        self.send_reminder_button.setEnabled(False)
        request_thread = ApiRequestThread(
            whatsapp_bridge_url("send-message"),
            "POST",
            {"number": phone, "message": message},
            self,
        )
        self._reminder_request_thread = request_thread
        request_thread.result_ready.connect(self._on_whatsapp_reminder_response)
        request_thread.finished.connect(request_thread.deleteLater)
        request_thread.start()

    def _on_whatsapp_reminder_response(self, _request_thread, payload: dict) -> None:
        self.send_reminder_button.setEnabled(True)
        self._reminder_request_thread = None
        if payload.get("status") == "success":
            self.status_label.setText("WhatsApp reminder sent.")
            QMessageBox.information(self, "Reminder Sent", "WhatsApp reminder sent successfully.")
            return
        self.status_label.setText("WhatsApp reminder failed.")
        QMessageBox.warning(
            self,
            "WhatsApp Failed",
            payload.get("message", "Could not send the WhatsApp reminder."),
        )

    def _show_all_customers_statement(self) -> None:
        """Show every customer's pending dues and most recent ledger update."""
        rows = self.connection.execute(
            """
            SELECT c.name, c.phone,
                   COALESCE(SUM(l.debit - l.credit), 0) AS balance,
                   MAX(l.transaction_date) AS last_update
            FROM customers c
            LEFT JOIN customer_ledger l ON l.customer_id = c.id
            GROUP BY c.id, c.name, c.phone
            ORDER BY c.name COLLATE NOCASE
            """
        ).fetchall()

        dialog = QDialog(self)
        dialog.setWindowTitle("All Customers Dues Statement")
        dialog.setMinimumSize(800, 560)
        layout = QVBoxLayout(dialog)
        table = QTableWidget(len(rows) + 1, 4, dialog)
        table.setHorizontalHeaderLabels(("Customer Name", "Phone", "Total Pending Dues", "Last Bill / Update"))
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        grand_total = 0.0
        for row_index, row in enumerate(rows):
            balance = float(row["balance"] or 0.0)
            grand_total += balance
            values = (row["name"], row["phone"] or "—", f"Rs {balance:,.2f}", (row["last_update"] or "—")[:19])
            for column, value in enumerate(values):
                table.setItem(row_index, column, QTableWidgetItem(str(value)))
        total_row = len(rows)
        table.setItem(total_row, 0, QTableWidgetItem("GRAND TOTAL"))
        table.setItem(total_row, 2, QTableWidgetItem(f"Rs {grand_total:,.2f}"))
        for column in range(4):
            item = table.item(total_row, column) or QTableWidgetItem("")
            item.setData(Qt.ItemDataRole.FontRole, QFont("Segoe UI", 10, QFont.Weight.Bold))
            table.setItem(total_row, column, item)
        layout.addWidget(table)

        buttons = QHBoxLayout()
        print_button = QPushButton("🖨️ Print Statement")
        close_button = QPushButton("Close")
        print_button.clicked.connect(lambda: self._print_all_customers_statement(rows, grand_total))
        close_button.clicked.connect(dialog.accept)
        buttons.addStretch(); buttons.addWidget(print_button); buttons.addWidget(close_button)
        layout.addLayout(buttons)
        dialog.exec()

    def _print_all_customers_statement(self, rows: list[sqlite3.Row], grand_total: float) -> None:
        """Print the consolidated dues report using a zero-margin A5 page."""
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setPageSize(QPageSize(QPageSize.PageSizeId.A5))
        printer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
        printer.setFullPage(True)
        print_dialog = QPrintDialog(printer, self)
        if print_dialog.exec() != QPrintDialog.DialogCode.Accepted:
            return
        body_rows = "".join(
            f"<tr><td>{row['name']}</td><td>{row['phone'] or '—'}</td><td>Rs {float(row['balance'] or 0):,.2f}</td><td>{(row['last_update'] or '—')[:19]}</td></tr>"
            for row in rows
        )
        html = f"""
        <html><body><h1>All Customers Dues Statement</h1>
        <p>Generated: {datetime.now():%d-%b-%Y %I:%M %p}</p>
        <table border='1' cellspacing='0' cellpadding='6' width='100%'>
        <tr><th>Customer Name</th><th>Phone</th><th>Total Pending Dues</th><th>Last Bill / Update</th></tr>
        {body_rows}<tr><th colspan='2'>GRAND TOTAL</th><th>Rs {grand_total:,.2f}</th><th></th></tr>
        </table></body></html>
        """
        document = QTextDocument()
        document.setHtml(html)
        document.setPageSize(printer.pageRect(QPrinter.Unit.Point).size())
        document.print_(printer)

    def load_customers(self) -> None:
        term = self.search_input.text().strip(); like = f"%{term}%"
        rows = self.connection.execute("""
            SELECT c.id,c.prefix_code,c.name,c.phone,
                   COALESCE(SUM(l.debit-l.credit),0) AS balance,
                   MAX(l.transaction_date) AS last_transaction
            FROM customers c LEFT JOIN customer_ledger l ON l.customer_id=c.id
            WHERE c.name LIKE ? OR c.prefix_code LIKE ? OR COALESCE(c.phone,'') LIKE ?
            GROUP BY c.id ORDER BY c.name COLLATE NOCASE
        """, (like, like, like)).fetchall()
        self.customer_table.setRowCount(0)
        for customer in rows:
            row = self.customer_table.rowCount(); self.customer_table.insertRow(row)
            values = (str(customer["id"]), customer["prefix_code"], customer["name"], customer["phone"] or "—", f"Rs {float(customer['balance']):,.2f}", customer["last_transaction"] or "—")
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0: item.setData(Qt.ItemDataRole.UserRole, customer["id"])
                if column == 4: item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.customer_table.setItem(row, column, item)

    @staticmethod
    def _immutable_sale_total(sale_row: sqlite3.Row | dict | None) -> float:
        if sale_row is None:
            return 0.0
        for key in ("total_amount", "net_total", "grand_total", "amount"):
            if key in sale_row.keys() if hasattr(sale_row, "keys") else key in sale_row:
                value = sale_row[key]
                if value is not None:
                    return float(value)
        return 0.0

    def _ledger_item_details(self, entry: sqlite3.Row) -> str:
        note = str(entry["note"] or "")
        description = str(entry["description"] or "")
        if "return" in note.casefold() or "returned:" in description.casefold():
            return description or note

        invoice_no = entry["invoice_no"]
        if invoice_no:
            item_rows = self.connection.execute(
                """
                SELECT si.item_name, si.quantity, si.unit
                FROM sales s
                JOIN sale_items si ON si.sale_id = s.id
                WHERE s.invoice_no = ?
                ORDER BY si.id
                """,
                (invoice_no,),
            ).fetchall()
            details = format_item_quantities(item_rows)
            if details:
                return details
        return description or note or "—"

    def load_selected_customer(self) -> None:
        selected_indexes = self.customer_table.selectionModel().selectedRows()
        if not selected_indexes:
            self.selected_customer_id = None
            self.customer_name_label.setText("Select a customer account")
            self.customer_summary_label.setText("Prefix: —\nBalance: Rs 0.00")
            self.ledger_table.setRowCount(0)
            self.previous_credit_button.setEnabled(False)
            self.receive_payment_button.setEnabled(False)
            self.manual_entry_button.setEnabled(False)
            return
            
        customer_item = self.customer_table.item(selected_indexes[0].row(), 0)
        if not customer_item: return
        
        customer_id = customer_item.data(Qt.ItemDataRole.UserRole)
        self.selected_customer_id = customer_id
        customer = self.connection.execute("SELECT * FROM customers WHERE id=?", (customer_id,)).fetchone()
        if customer is None: return
        
        self.customer_name_label.setText(customer["name"])
        self.previous_credit_button.setEnabled(True)
        self.receive_payment_button.setEnabled(True)
        self.manual_entry_button.setEnabled(True)
        self.send_reminder_button.setEnabled(True)
        
        ledger_rows = self.connection.execute("SELECT * FROM customer_ledger WHERE customer_id=? ORDER BY transaction_date,id", (customer_id,)).fetchall()
        self.ledger_table.setRowCount(0); balance = 0.0
        for entry in ledger_rows:
            debit_val = float(entry["debit"])
            credit_val = float(entry["credit"])
            balance += debit_val - credit_val
            sale_row = None
            if entry["invoice_no"]:
                sale_row = self.connection.execute("SELECT total_amount, net_total, paid_amount, credit_amount FROM sales WHERE invoice_no=? LIMIT 1", (entry["invoice_no"],)).fetchone()
            total_bill = 0.0
            paid_cash = 0.0
            if sale_row is not None:
                total_bill = self._immutable_sale_total(sale_row)
                paid_cash = float(sale_row["paid_amount"] or 0.0)
            remaining_added = debit_val if debit_val > 0 else max(0.0, total_bill - paid_cash)
            if entry["invoice_no"] and sale_row is None and credit_val > 0:
                remaining_added = 0.0
            row = self.ledger_table.rowCount(); self.ledger_table.insertRow(row)
            values = (
                entry["transaction_date"],
                entry["invoice_no"] or (entry["description"] or entry["note"] or "Payment"),
                self._ledger_item_details(entry),
                f"Rs {total_bill:,.2f}",
                f"Rs {paid_cash:,.2f}",
                f"Rs {remaining_added:,.2f}",
                f"Rs {balance:,.2f}",
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, entry["id"])
                if column == 1 and str(entry["invoice_no"] or "").startswith("M-"):
                    item.setToolTip(str(entry["description"] or entry["note"] or "Manual ledger entry"))
                if column == 3:
                    item.setData(Qt.ItemDataRole.UserRole, total_bill)
                if column == 4:
                    item.setData(Qt.ItemDataRole.UserRole, paid_cash)
                if column == 5:
                    item.setData(Qt.ItemDataRole.UserRole, remaining_added)
                if column > 2:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if column == 2:
                    item.setToolTip(item.text())
                self.ledger_table.setItem(row, column, item)
        self.customer_summary_label.setText(f"Prefix Code: {customer['prefix_code']}\nCurrent Credit Balance: Rs {balance:,.2f}")

    def show_customer_dialog(self) -> None:
        dialog = QDialog(self); dialog.setWindowTitle("Add Customer Account")
        form = QFormLayout(dialog); name = QLineEdit(); phone = QLineEdit()
        name.setPlaceholderText("Shop or customer name"); phone.setPlaceholderText("Phone number")
        form.addRow("Full Name / Shop:", name); form.addRow("Phone Number:", phone)
        auto_reminder = QCheckBox("Enable automatic WhatsApp Khata reminders")
        reminder_interval = QSpinBox()
        reminder_interval.setRange(0, 90)
        reminder_interval.setSuffix(" days")
        reminder_interval.setSpecialValueText("Use global default")
        reminder_interval.setToolTip(
            "Set a customer-specific interval, or use the global interval."
        )
        reminder_interval.setEnabled(False)
        auto_reminder.toggled.connect(reminder_interval.setEnabled)
        form.addRow(auto_reminder)
        form.addRow("Reminder Interval:", reminder_interval)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel); form.addRow(buttons)
        buttons.rejected.connect(dialog.reject)
        
        def save_customer() -> None:
            if not name.text().strip(): 
                QMessageBox.warning(dialog, "Name Required", "Enter the customer or shop name.")
                return
            try:
                with self.connection:
                    cursor = self.connection.execute(
                        """
                        INSERT INTO customers(
                            name, phone, is_khata, auto_reminder_enabled,
                            reminder_interval_days
                        ) VALUES(?,?,1,?,?)
                        """,
                        (
                            name.text().strip(),
                            phone.text().strip() or None,
                            int(auto_reminder.isChecked()),
                            reminder_interval.value() or None,
                        ),
                    )
                    customer_id = cursor.lastrowid
                    self._assign_missing_prefixes()
                self.load_customers()
                for row in range(self.customer_table.rowCount()):
                    if self.customer_table.item(row, 0).data(Qt.ItemDataRole.UserRole) == customer_id:
                        self.customer_table.selectRow(row)
                        break
                dialog.accept()
            except sqlite3.Error as error:
                QMessageBox.critical(dialog, "Customer Not Added", f"Could not create the customer account.\n{error}")

        buttons.accepted.connect(save_customer)
        dialog.exec()

    @Slot()
    def edit_selected_customer(self):
        if self.selected_customer_id is None:
            QMessageBox.information(self, "No Customer Selected", "Please select a customer from the table to edit.")
            return

        customer_data = self.connection.execute("SELECT * FROM customers WHERE id = ?", (self.selected_customer_id,)).fetchone()
        if not customer_data:
            QMessageBox.critical(self, "Error", "Could not find the selected customer in the database.")
            return

        dialog = CustomerEditDialog(customer_data, self)
        if dialog.exec():
            details = dialog.get_details()
            if not details['name']:
                QMessageBox.warning(self, "Name Required", "Customer name cannot be empty.")
                return

            try:
                with self.connection:
                    self.connection.execute(
                        """
                        UPDATE customers
                        SET name = ?, phone = ?, auto_reminder_enabled = ?,
                            reminder_interval_days = ?
                        WHERE id = ?
                        """,
                        (
                            details['name'],
                            details['phone'],
                            int(details['auto_reminder_enabled']),
                            details['reminder_interval_days'],
                            self.selected_customer_id,
                        )
                    )
                self._refresh_selected_customer()
            except sqlite3.Error as e:
                QMessageBox.critical(self, "Update Failed", f"Could not update customer details.\n{e}")
                
    @Slot()
    def delete_selected_customer(self):
        if self.selected_customer_id is None:
            QMessageBox.information(self, "No Customer Selected", "Please select a customer from the table to delete.")
            return
            
        balance_row = self.connection.execute("SELECT SUM(debit - credit) as balance FROM customer_ledger WHERE customer_id = ?", (self.selected_customer_id,)).fetchone()
        balance = balance_row['balance'] if balance_row and balance_row['balance'] is not None else 0

        if balance != 0:
            QMessageBox.warning(self, "Deletion Prevented", f"Cannot delete customer with an outstanding balance of Rs {balance:,.2f}. Please clear the ledger first.")
            return

        customer_name = self.customer_name_label.text()
        reply = QMessageBox.question(self, "Move to Recycle Bin", f"Move customer '{customer_name}' to the 30-day Recycle Bin?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)

        if reply == QMessageBox.StandardButton.Yes:
            if not require_delete_pin(self, DatabaseManager(connection=self.connection)):
                return
            try:
                with self.connection:
                    soft_delete(
                        self.connection,
                        entity_type="Customer",
                        table="customers",
                        record_id=self.selected_customer_id,
                        summary=customer_name,
                        child_tables=(("customer_ledger", "customer_id"),),
                    )
                
                self.selected_customer_id = None
                self.load_customers()
                self.load_selected_customer() # Resets the detail view
                QMessageBox.information(self, "Moved to Recycle Bin", f"Customer '{customer_name}' moved to the 30-day Recycle Bin.")
            except (sqlite3.Error, ValueError, LookupError) as e:
                QMessageBox.critical(self, "Deletion Failed", f"Could not delete the customer.\n{e}")

    def receive_payment(self) -> None:
        if self.selected_customer_id is None: return
        dialog = QDialog(self); dialog.setWindowTitle("Receive Payment")
        form = QFormLayout(dialog); amount = QDoubleSpinBox(); amount.setRange(0.01, 99_999_999); amount.setDecimals(2); amount.setPrefix("Rs "); note = QLineEdit(); note.setPlaceholderText("Optional payment note")
        form.addRow("Amount Received:", amount); form.addRow("Note:", note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel); form.addRow(buttons); buttons.rejected.connect(dialog.reject)
        def post_payment() -> None:
            with self.connection:
                self.connection.execute("INSERT INTO customer_ledger(customer_id,transaction_date,credit,note) VALUES(?,?,?,?)", (self.selected_customer_id, datetime.now().isoformat(timespec="seconds"), amount.value(), note.text().strip() or "Cash recovery"))
            dialog.accept(); self._refresh_selected_customer()
        buttons.accepted.connect(post_payment); dialog.exec()

    def _add_manual_entry(self) -> None:
        if self.selected_customer_id is None:
            QMessageBox.information(self, "No Customer Selected", "Select a customer before adding a manual entry.")
            return

        dialog = QDialog(self)
        dialog.setWindowTitle("Add Manual Khata Entry")
        form = QFormLayout(dialog)
        amount = QDoubleSpinBox()
        amount.setRange(0.0, 99_999_999.0)
        amount.setDecimals(2)
        amount.setPrefix("Rs ")
        note = QLineEdit()
        note.setPlaceholderText("Optional, e.g. Took items without bill")
        form.addRow("Amount:", amount)
        form.addRow("Note / Description:", note)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        form.addRow(buttons)
        buttons.rejected.connect(dialog.reject)

        def save_entry() -> None:
            amount_value = float(amount.value())
            if amount_value <= 0:
                QMessageBox.warning(dialog, "Invalid Amount", "Enter an amount greater than zero.")
                return

            created_at = datetime.now()
            transaction_date = created_at.isoformat(timespec="seconds")
            invoice_id = f"M-{created_at:%Y%m%d%H%M%S%f}"
            note_text = note.text().strip() or "Manual udhar entry"
            try:
                with self.connection:
                    self.connection.execute(
                        """
                        INSERT INTO customer_ledger(
                            customer_id, transaction_date, invoice_no, debit, note, description
                        ) VALUES(?, ?, ?, ?, ?, ?)
                        """,
                        (
                            self.selected_customer_id,
                            transaction_date,
                            invoice_id,
                            amount_value,
                            note_text,
                            note_text,
                        ),
                    )
            except sqlite3.Error as error:
                QMessageBox.critical(dialog, "Entry Not Saved", f"Could not save the manual entry.\n{error}")
                return

            dialog.accept()
            self._refresh_selected_customer()

        buttons.accepted.connect(save_entry)
        dialog.exec()

    @Slot()
    def delete_selected_ledger_entry(self) -> None:
        """Delete the currently-selected transaction from the customer's ledger.

        This will remove the row from `customer_ledger`, optionally adjust
        a `current_balance` column on `customers` if present, commit the
        change and refresh the displayed ledger.
        """
        if self.selected_customer_id is None:
            QMessageBox.information(self, "No Customer Selected", "Please select a customer first.")
            return

        selected_row = self.ledger_table.currentRow()
        if selected_row < 0:
            QMessageBox.warning(self, "Selection Error", "Please select a transaction to delete from the ledger.")
            return

        id_item = self.ledger_table.item(selected_row, 0)
        if id_item is None:
            QMessageBox.warning(self, "Selection Error", "Selected row invalid.")
            return

        txn_id = id_item.data(Qt.ItemDataRole.UserRole)
        if txn_id is None:
            QMessageBox.warning(self, "Selection Error", "Could not determine the transaction id for the selected row.")
            return

        debit = 0.0
        credit = 0.0
        debit_item = self.ledger_table.item(selected_row, 2)
        credit_item = self.ledger_table.item(selected_row, 3)
        try:
            if debit_item is not None:
                debit = float(debit_item.data(Qt.ItemDataRole.UserRole) or 0.0)
            if credit_item is not None:
                credit = float(credit_item.data(Qt.ItemDataRole.UserRole) or 0.0)
        except Exception:
            QMessageBox.critical(self, "Parse Error", "Could not parse numeric amounts for the selected transaction.")
            return

        net_effect = debit - credit

        reply = QMessageBox.question(
            self,
            "Confirm Delete",
            "Kya aap waqai yeh statement entry delete karna chahte hain?\nIs se total balance update ho jaye ga.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if reply != QMessageBox.StandardButton.Yes:
            return
        if not require_delete_pin(self, DatabaseManager(connection=self.connection)):
            return

        try:
            # Perform deletion and optional balance adjustment inside a transaction
            with self.connection:
                soft_delete(
                    self.connection,
                    entity_type="Customer ledger entry",
                    table="customer_ledger",
                    record_id=int(txn_id),
                    summary=f"Customer #{self.selected_customer_id}: {debit:,.2f} debit / {credit:,.2f} credit",
                )
                # If the customers table has a `current_balance` column, adjust it
                cols = {row["name"] for row in self.connection.execute("PRAGMA table_info(customers)")}
                if "current_balance" in cols:
                    # subtract the net effect of the deleted row from stored balance
                    self.connection.execute(
                        "UPDATE customers SET current_balance = COALESCE(current_balance,0) - ? WHERE id = ?",
                        (net_effect, self.selected_customer_id),
                    )

            QMessageBox.information(self, "Moved to Recycle Bin", "Transaction moved to the 30-day Recycle Bin.")
            # Refresh the ledger view for the active customer
            self.load_selected_customer()
        except (sqlite3.Error, ValueError, LookupError) as e:
            QMessageBox.critical(self, "Database Error", f"Could not delete transaction: {e}")

    def add_previous_credit(self) -> None:
        """Record a customer's pre-existing udhar/opening balance as ledger debit."""
        if self.selected_customer_id is None: return
        dialog = QDialog(self); dialog.setWindowTitle("Add Previous Udhar / Opening Balance")
        form = QFormLayout(dialog)
        amount = QDoubleSpinBox(); amount.setRange(0.01, 99_999_999); amount.setDecimals(2); amount.setPrefix("Rs ")
        note = QLineEdit(); note.setPlaceholderText("Optional note, e.g. Previous balance")
        form.addRow("Previous Udhar Amount:", amount); form.addRow("Note:", note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        form.addRow(buttons); buttons.rejected.connect(dialog.reject)
        def post_opening_balance() -> None:
            try:
                with self.connection:
                    self.connection.execute(
                        "INSERT INTO customer_ledger(customer_id,transaction_date,invoice_no,debit,note) VALUES(?,?,?,?,?)",
                        (self.selected_customer_id, datetime.now().isoformat(timespec="seconds"), "Opening Balance", amount.value(), note.text().strip() or "Previous udhar"),
                    )
            except sqlite3.Error as error:
                QMessageBox.critical(dialog, "Opening Balance Not Saved", f"Could not save previous udhar.\n{error}")
                return
            dialog.accept(); self._refresh_selected_customer()
        buttons.accepted.connect(post_opening_balance); dialog.exec()

    def _refresh_selected_customer(self) -> None:
        """Reload directory and restore the active customer's ledger selection."""
        customer_id = self.selected_customer_id
        current_row = self.customer_table.currentRow()
        self.load_customers()
        if customer_id is None: return
        
        # Find and re-select
        for row in range(self.customer_table.rowCount()):
            item = self.customer_table.item(row, 0)
            if item and item.data(Qt.ItemDataRole.UserRole) == customer_id:
                self.customer_table.selectRow(row)
                return

    def export_pdf_statement(self) -> None:
        """Export the selected customer's complete running ledger as a styled PDF."""
        if self.selected_customer_id is None: return
        customer = self.connection.execute("SELECT * FROM customers WHERE id=?", (self.selected_customer_id,)).fetchone()
        ledger_rows = self.connection.execute("SELECT * FROM customer_ledger WHERE customer_id=? ORDER BY transaction_date,id", (self.selected_customer_id,)).fetchall()
        safe_name = "_".join("".join(char for char in customer["name"] if char.isalnum() or char in " -_").split()) or "Customer"
        default_name = f"Statement_{safe_name}_{datetime.now():%Y-%m-%d}.pdf"
        file_path, _ = QFileDialog.getSaveFileName(self, "Export PDF Statement", default_name, "PDF Files (*.pdf)")
        if not file_path: return
        if not file_path.lower().endswith(".pdf"): file_path += ".pdf"
        balance = 0.0; rows_html = ""
        for entry in ledger_rows:
            debit, credit = float(entry["debit"]), float(entry["credit"]); balance += debit - credit
            item_details = html.escape(self._ledger_item_details(entry))
            rows_html += (
                f"<tr><td>{html.escape(str(entry['transaction_date'] or '')[:19])}</td>"
                f"<td>{html.escape(str(entry['invoice_no'] or 'Cash Payment'))}</td>"
                f"<td>{item_details}</td><td>Rs {debit:,.2f}</td>"
                f"<td>Rs {credit:,.2f}</td><td>Rs {balance:,.2f}</td></tr>"
            )
        shop_metadata = get_shop_metadata()
        shop_name = str(shop_metadata.get('shop_name') or 'Business Name')
        shop_subtitle = " | ".join(
            value for value in (
                str(shop_metadata.get("branch_location") or "").strip(),
                str(shop_metadata.get("shop_address") or "").strip(),
            ) if value
        )
        statement_html = f"""
            <html><body>
            <h1 style='text-align:center;margin-bottom:4px'>{shop_name}</h1>
            <p class='muted' style='text-align:center;margin:0 0 10px 0'>{shop_subtitle}</p>
            <div class='card'>
                <table style='font-size:9pt'>
                    <tr><td><b>Customer:</b> {customer['name']}</td><td><b>Prefix:</b> {customer['prefix_code']}</td></tr>
                    <tr><td><b>Phone:</b> {customer['phone'] or 'Not provided'}</td><td><b>Generated:</b> {datetime.now():%d-%b-%Y %I:%M %p}</td></tr>
                </table>
            </div>
            <div class='summary'>Current Outstanding Balance: Rs. {balance:,.2f}</div>
            <table style='margin-top:10px'><thead><tr><th>Date</th><th>Invoice / Ref ID</th><th>Items / Quantities</th><th>Debit / Borrowed</th><th>Credit / Paid</th><th>Running Balance</th></tr></thead><tbody>{rows_html or '<tr><td colspan="6" style="text-align:center">No transactions available.</td></tr>'}</tbody></table>
            <div class='footer'>Thank you for your business.</div>
            </body></html>
        """
        try:
            export_html_to_pdf(
                statement_html,
                file_path,
                title=f"Khata Statement - {customer['name']}",
                page_size="a5",
            )
        except Exception as error:
            QMessageBox.critical(self, "PDF Export Failed", f"Could not create the PDF statement.\n{error}"); return
        QMessageBox.information(self, "PDF Statement Created", "The PDF statement was created successfully.")
        QDesktopServices.openUrl(QUrl.fromLocalFile(file_path))


if __name__ == "__main__":
    import sys
    app = QApplication(sys.argv)
    window = CustomerWindow()
    window.show()
    sys.exit(app.exec())
