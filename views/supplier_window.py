
import sys
import sqlite3
from datetime import datetime
from pathlib import Path

from utils.db_path_resolver import get_resource_path
from db_helper import DB_PATH
from database.db_manager import DatabaseManager, ensure_supplier_name_schema
from services.recycle_bin import soft_delete
from utils.delete_protection import require_delete_pin
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QGroupBox, QMessageBox, QGridLayout, QTableWidget,
    QTableWidgetItem, QHeaderView, QDialog, QDialogButtonBox,
    QFormLayout, QDoubleSpinBox, QDateEdit, QComboBox
)
from PySide6.QtCore import Qt, Signal, QDate
from PySide6.QtGui import QFont, QIcon, QColor, QTextDocument
from PySide6.QtPrintSupport import QPrinter, QPrintDialog

class SupplierWindow(QWidget):
    """
    Manages supplier/vendor profiles, ledgers (khatas), and transactions.
    """
    DB_FILE = DB_PATH

    def __init__(self, parent=None):
        super().__init__(parent)
        self.selected_supplier_id = None
        self._init_db()
        self._init_ui()
        self.load_suppliers()

    def _init_db(self):
        """Ensures the necessary supplier tables exist in the database."""
        try:
            with sqlite3.connect(DB_PATH) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS suppliers (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        company_name TEXT NOT NULL,
                        contact_person TEXT,
                        phone TEXT,
                        address TEXT
                    )
                """)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS supplier_ledger (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        supplier_id INTEGER NOT NULL,
                        date TEXT NOT NULL,
                        details TEXT,
                        invoice_no TEXT,
                        debit REAL DEFAULT 0,
                        credit REAL DEFAULT 0,
                        FOREIGN KEY(supplier_id) REFERENCES suppliers(id) ON DELETE CASCADE
                    )
                """)
                ensure_supplier_name_schema(conn)
                # Add opening balance if not exists in suppliers table
                cursor.execute("PRAGMA table_info(suppliers)")
                columns = [info[1] for info in cursor.fetchall()]
                if 'opening_balance' not in columns:
                    cursor.execute("ALTER TABLE suppliers ADD COLUMN opening_balance REAL DEFAULT 0")

                conn.commit()
        except sqlite3.Error as e:
            msg = f"Failed to initialize database tables: {e}"
            self._show_message("Database Error", msg)

    def _init_ui(self):
        """Initializes the user interface."""
        self.setWindowTitle("Supplier & Vendor Khata Manager")
        self.setMinimumSize(1400, 800)
        
        main_layout = QHBoxLayout(self)
        
        # --- Left Panel ---
        left_panel = QVBoxLayout()
        left_panel.addWidget(self._create_supplier_list_group())
        left_panel.addWidget(self._create_supplier_form_group())
        
        # --- Right Panel ---
        right_panel = self._create_ledger_group()
        
        main_layout.addLayout(left_panel, 1)
        main_layout.addWidget(right_panel, 2)
        self._apply_stylesheet()
    
    def _create_supplier_list_group(self):
        group = QGroupBox("Supplier List")
        layout = QVBoxLayout(group)
        self.suppliers_table = QTableWidget()
        self.suppliers_table.setColumnCount(5)
        self.suppliers_table.setHorizontalHeaderLabels(["ID", "Company Name", "Contact Person", "Phone", "Payable Balance (Rs.)"])
        self.suppliers_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.suppliers_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.suppliers_table.setShowGrid(True)
        self.suppliers_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.suppliers_table.itemSelectionChanged.connect(self._on_supplier_selected)
        layout.addWidget(self.suppliers_table)
        return group
        
    def _create_supplier_form_group(self):
        group = QGroupBox("Add / Update Supplier Profile")
        self.supplier_form_layout = QFormLayout(group)
        self.company_name_input = QLineEdit()
        self.contact_person_input = QLineEdit()
        self.phone_input = QLineEdit()
        self.address_input = QLineEdit()
        self.opening_balance_input = QDoubleSpinBox(); self.opening_balance_input.setRange(-9999999, 9999999)

        self.supplier_form_layout.addRow("Company/Supplier Name:", self.company_name_input)
        self.supplier_form_layout.addRow("Contact Person:", self.contact_person_input)
        self.supplier_form_layout.addRow("Phone Number:", self.phone_input)
        self.supplier_form_layout.addRow("City/Address:", self.address_input)
        self.supplier_form_layout.addRow("Opening Balance (Payable):", self.opening_balance_input)

        btn_layout = QHBoxLayout()
        self.add_btn = QPushButton("Add New Supplier")
        self.update_btn = QPushButton("Update Selected")
        self.delete_btn = QPushButton("Delete Selected")
        self.reset_form_btn = QPushButton("Clear Form")
        
        self.add_btn.clicked.connect(self._add_supplier)
        self.update_btn.clicked.connect(self._update_supplier)
        self.delete_btn.clicked.connect(self._delete_supplier)
        self.reset_form_btn.clicked.connect(self._reset_supplier_form)

        btn_layout.addWidget(self.add_btn); btn_layout.addWidget(self.update_btn)
        btn_layout.addWidget(self.delete_btn); btn_layout.addWidget(self.reset_form_btn)
        self.supplier_form_layout.addRow(btn_layout)
        return group

    def _create_ledger_group(self):
        self.ledger_group = QGroupBox("Supplier Ledger")
        layout = QVBoxLayout(self.ledger_group)
        
        # Ledger Table
        self.ledger_table = QTableWidget()
        self.ledger_table.setColumnCount(6)
        self.ledger_table.setHorizontalHeaderLabels(["Date", "Invoice #", "Details", "Purchases (Credit)", "Payments (Debit)", "Balance"])
        self.ledger_table.setShowGrid(True)
        self.ledger_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.ledger_table, 2)
        
        # Transaction Forms
        forms_layout = QHBoxLayout()
        forms_layout.addWidget(self._create_purchase_form())
        forms_layout.addWidget(self._create_payment_form())
        layout.addLayout(forms_layout, 1)

        # Export Button
        self.export_pdf_btn = QPushButton("Export Vendor Statement to PDF")
        self.export_pdf_btn.clicked.connect(self._export_ledger_pdf)
        layout.addWidget(self.export_pdf_btn, 0, Qt.AlignmentFlag.AlignRight)
        
        self.ledger_group.setEnabled(False) # Disabled by default
        return self.ledger_group

    def _create_purchase_form(self):
        group = QGroupBox("Record Stock Purchase (Credit Inward)")
        layout = QFormLayout(group)
        self.purchase_date = QDateEdit(date=QDate.currentDate(), calendarPopup=True)
        self.purchase_invoice_no = QLineEdit()
        self.purchase_bill_amount = QDoubleSpinBox(); self.purchase_bill_amount.setRange(0, 99999999)
        self.purchase_paid_amount = QDoubleSpinBox(); self.purchase_paid_amount.setRange(0, 99999999)
        self.record_purchase_btn = QPushButton("Record Purchase")
        self.record_purchase_btn.clicked.connect(self._record_purchase)
        
        layout.addRow("Date:", self.purchase_date)
        layout.addRow("Invoice No.:", self.purchase_invoice_no)
        layout.addRow("Total Bill Amount:", self.purchase_bill_amount)
        layout.addRow("Paid Amount (if any):", self.purchase_paid_amount)
        layout.addRow(self.record_purchase_btn)
        return group
        
    def _create_payment_form(self):
        group = QGroupBox("Record Supplier Payment (Debit Outward)")
        layout = QFormLayout(group)
        self.payment_date = QDateEdit(date=QDate.currentDate(), calendarPopup=True)
        self.payment_amount = QDoubleSpinBox(); self.payment_amount.setRange(0, 99999999)
        self.payment_method = QComboBox(); self.payment_method.addItems(["Cash", "Bank Transfer", "Cheque"])
        self.payment_remarks = QLineEdit()
        self.record_payment_btn = QPushButton("Record Payment")
        self.record_payment_btn.clicked.connect(self._record_payment)
        
        layout.addRow("Date:", self.payment_date)
        layout.addRow("Amount Paid:", self.payment_amount)
        layout.addRow("Payment Method:", self.payment_method)
        layout.addRow("Remarks/Cheque No.:", self.payment_remarks)
        layout.addRow(self.record_payment_btn)
        return group
        
    def _apply_stylesheet(self):
        self.setStyleSheet("""
            QWidget { background-color: #F8FAFC; color: #1E293B; font-family: 'Segoe UI'; font-size: 14px; }
            QGroupBox { background-color: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 8px; margin-top: 10px; padding: 10px; }
            QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top center; padding: 0 10px; color: #1E293B; font-weight: bold; }
            QTableWidget { background-color: #FFFFFF; border: 1px solid #E2E8F0; gridline-color: #94A3B8; color:#0F172A; alternate-background-color:#F1F5F9; }
            QTableWidget::item { padding: 8px; border:1px solid #F1F5F9; }
            QTableWidget::item:alternate { background-color:#F1F5F9; }
            QTableWidget::item:selected { background-color: #DBEAFE; color: #1E293B; }
            QHeaderView::section { background-color: #1E3A8A; color: #FFFFFF; padding: 12px; font-weight: bold; height:35px; }
            QLineEdit, QDoubleSpinBox, QDateEdit, QComboBox { background-color: #FFFFFF; border: 1px solid #94A3B8; border-radius: 6px; padding: 8px; color: #1E293B; font-weight:600; }
            QLineEdit:focus, QDoubleSpinBox:focus, QDateEdit:focus, QComboBox:focus { border: 2px solid #2563EB; }
            QPushButton { background-color: #2563EB; color: #FFFFFF; border: none; padding: 8px 16px; border-radius: 4px; font-weight: bold; }
            QPushButton:hover { background-color: #1D4ED8; }
        """)

    # --- Core Logic ---
    def load_suppliers(self):
        try:
            with sqlite3.connect(self.DB_FILE) as conn:
                cursor = conn.cursor()
                query = """
                    SELECT s.id, s.company_name, s.contact_person, s.phone,
                           s.opening_balance + TOTAL(l.credit) - TOTAL(l.debit) AS balance
                    FROM suppliers s
                    LEFT JOIN supplier_ledger l ON s.id = l.supplier_id
                    GROUP BY s.id
                    ORDER BY s.company_name;
                """
                suppliers = cursor.execute(query).fetchall()
            
            self.suppliers_table.setRowCount(0)
            for row_num, row_data in enumerate(suppliers):
                self.suppliers_table.insertRow(row_num)
                for col_num, data in enumerate(row_data):
                    item = QTableWidgetItem()
                    if col_num == 4: # Balance
                        item.setText(f"{data:,.2f}")
                        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                        item.setForeground(QColor("#FFBF00"))
                    else:
                        item.setText(str(data))
                    self.suppliers_table.setItem(row_num, col_num, item)
            self._reset_supplier_form()
        except sqlite3.Error as e:
            msg = f"Failed to load suppliers: {e}"
            self._show_message("Database Error", msg)
            
    def _on_supplier_selected(self):
        selected_rows = self.suppliers_table.selectedItems()
        if not selected_rows:
            self.ledger_group.setEnabled(False)
            return

        self.selected_supplier_id = int(selected_rows[0].text())
        
        try:
            with sqlite3.connect(self.DB_FILE) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT id, company_name, contact_person, phone, address, opening_balance
                    FROM suppliers WHERE id = ?
                    """,
                    (self.selected_supplier_id,),
                )
                supplier_data = cursor.fetchone()
            
            if supplier_data:
                self.company_name_input.setText(supplier_data[1])
                self.contact_person_input.setText(supplier_data[2])
                self.phone_input.setText(supplier_data[3])
                self.address_input.setText(supplier_data[4])
                self.opening_balance_input.setValue(supplier_data[5])
                self.opening_balance_input.setEnabled(False)
                self.add_btn.setEnabled(False)
                self.update_btn.setEnabled(True)
                self.delete_btn.setEnabled(True)
                
                self.ledger_group.setEnabled(True)
                self.ledger_group.setTitle(f"Supplier Ledger: {supplier_data[1]}")
                self._load_ledger_for_supplier()
        except sqlite3.Error as e:
            msg = f"Failed to fetch supplier details: {e}"
            self._show_message("Database Error", msg)

    def _load_ledger_for_supplier(self):
        if self.selected_supplier_id is None: return
        try:
            with sqlite3.connect(self.DB_FILE) as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT opening_balance FROM suppliers WHERE id=?", (self.selected_supplier_id,))
                balance = cursor.fetchone()[0]
                
                cursor.execute("SELECT date, invoice_no, details, credit, debit FROM supplier_ledger WHERE supplier_id=? ORDER BY date, id", 
                               (self.selected_supplier_id,))
                transactions = cursor.fetchall()
            
            self.ledger_table.setRowCount(0)
            
            self.ledger_table.insertRow(0)
            self.ledger_table.setItem(0, 0, QTableWidgetItem(transactions[0][0] if transactions else "N/A"))
            self.ledger_table.setItem(0, 2, QTableWidgetItem("Opening Balance"))
            self.ledger_table.setItem(0, 5, QTableWidgetItem(f"{balance:,.2f}"))

            for row_num, row_data in enumerate(transactions, 1):
                self.ledger_table.insertRow(row_num)
                balance += row_data[3] - row_data[4]
                self.ledger_table.setItem(row_num, 0, QTableWidgetItem(row_data[0]))
                self.ledger_table.setItem(row_num, 1, QTableWidgetItem(row_data[1]))
                self.ledger_table.setItem(row_num, 2, QTableWidgetItem(row_data[2]))
                self.ledger_table.setItem(row_num, 3, QTableWidgetItem(f"{row_data[3]:,.2f}"))
                self.ledger_table.setItem(row_num, 4, QTableWidgetItem(f"{row_data[4]:,.2f}"))
                balance_item = QTableWidgetItem(f"{balance:,.2f}")
                balance_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.ledger_table.setItem(row_num, 5, balance_item)

        except sqlite3.Error as e:
            msg = f"Failed to load supplier ledger: {e}"
            self._show_message("Database Error", msg)
            
    def _reset_supplier_form(self):
        self.selected_supplier_id = None
        self.company_name_input.clear()
        self.contact_person_input.clear()
        self.phone_input.clear()
        self.address_input.clear()
        self.opening_balance_input.setValue(0)
        self.opening_balance_input.setEnabled(True)
        self.add_btn.setEnabled(True)
        self.update_btn.setEnabled(False)
        self.delete_btn.setEnabled(False)
        self.suppliers_table.clearSelection()
        self.ledger_group.setEnabled(False)
        self.ledger_group.setTitle("Supplier Ledger")
        self.ledger_table.setRowCount(0)
        
    def _add_supplier(self):
        name = self.company_name_input.text().strip()
        if not name:
            self._show_message("Input Error", "Company/Supplier Name is required.")
            return
        
        try:
            with sqlite3.connect(self.DB_FILE) as conn:
                DatabaseManager(connection=conn).add_supplier(
                    name=name,
                    company_name=name,
                    contact_person=self.contact_person_input.text(),
                    phone=self.phone_input.text(),
                    address=self.address_input.text(),
                    opening_balance=self.opening_balance_input.value(),
                )
            self._show_message("Success", "Supplier added successfully.")
            self.load_suppliers()
        except sqlite3.Error as e:
            msg = f"Failed to add supplier: {e}"
            self._show_message("Database Error", msg)
            
    def _update_supplier(self):
        if self.selected_supplier_id is None: return
        name = self.company_name_input.text().strip()
        if not name:
            self._show_message("Input Error", "Company/Supplier Name is required.")
            return
        try:
            with sqlite3.connect(self.DB_FILE) as conn:
                DatabaseManager(connection=conn).update_supplier(
                    self.selected_supplier_id,
                    name=name,
                    company_name=name,
                    contact_person=self.contact_person_input.text(),
                    phone=self.phone_input.text(),
                    address=self.address_input.text(),
                )
            self._show_message("Success", "Supplier updated successfully.")
            self.load_suppliers()
        except sqlite3.Error as e:
            msg = f"Failed to update supplier: {e}"
            self._show_message("Database Error", msg)

    def _delete_supplier(self):
        if self.selected_supplier_id is None: return
        with sqlite3.connect(self.DB_FILE) as conn:
            supplier = conn.execute(
                "SELECT company_name FROM suppliers WHERE id = ?",
                (self.selected_supplier_id,),
            ).fetchone()
        if supplier is None:
            self._show_message("Supplier Not Found", "The selected supplier no longer exists.")
            return
        reply = QMessageBox.warning(self, "Confirm Deletion", 
                                    "Move this supplier and their ledger transactions to the 30-day Recycle Bin?",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.No: return
        with sqlite3.connect(self.DB_FILE) as conn:
            if not require_delete_pin(self, DatabaseManager(connection=conn)):
                return
        
        try:
            with sqlite3.connect(self.DB_FILE) as conn:
                soft_delete(
                    conn,
                    entity_type="Supplier",
                    table="suppliers",
                    record_id=self.selected_supplier_id,
                    summary=str(supplier[0] or ""),
                    child_tables=(("supplier_ledger", "supplier_id"),),
                )
            self._show_message("Success", "Supplier moved to the Recycle Bin.")
            self.load_suppliers()
        except (sqlite3.Error, ValueError, LookupError) as e:
            msg = f"Failed to delete supplier: {e}"
            self._show_message("Database Error", msg)
            
    def _record_purchase(self):
        bill_amount = self.purchase_bill_amount.value()
        if self.selected_supplier_id is None or bill_amount <= 0:
            self._show_message("Input Error", "Select a supplier and enter a valid bill amount.")
            return

        date = self.purchase_date.date().toString("yyyy-MM-dd")
        invoice = self.purchase_invoice_no.text()
        paid = self.purchase_paid_amount.value()

        try:
            with sqlite3.connect(self.DB_FILE) as conn:
                cursor = conn.cursor()
                details = f"Stock purchased on invoice #{invoice}"
                cursor.execute("INSERT INTO supplier_ledger (supplier_id, date, details, invoice_no, credit) VALUES (?, ?, ?, ?, ?)",
                               (self.selected_supplier_id, date, details, invoice, bill_amount))
                if paid > 0:
                    details_paid = f"Payment against invoice #{invoice}"
                    cursor.execute("INSERT INTO supplier_ledger (supplier_id, date, details, invoice_no, debit) VALUES (?, ?, ?, ?, ?)",
                                   (self.selected_supplier_id, date, details_paid, invoice, paid))
                conn.commit()
            self._show_message("Success", "Purchase recorded.")
            self.load_suppliers()
            self._load_ledger_for_supplier()
            self.purchase_invoice_no.clear()
            self.purchase_bill_amount.setValue(0)
            self.purchase_paid_amount.setValue(0)
        except sqlite3.Error as e:
            msg = f"Failed to record purchase: {e}"
            self._show_message("Database Error", msg)

    def _record_payment(self):
        amount = self.payment_amount.value()
        if self.selected_supplier_id is None or amount <= 0:
            self._show_message("Input Error", "Select a supplier and enter a valid payment amount.")
            return

        date = self.payment_date.date().toString("yyyy-MM-dd")
        method = self.payment_method.currentText()
        remarks = self.payment_remarks.text()
        details = f"Payment via {method}. {remarks}"

        try:
            with sqlite3.connect(self.DB_FILE) as conn:
                conn.execute("INSERT INTO supplier_ledger (supplier_id, date, details, debit) VALUES (?, ?, ?, ?)",
                             (self.selected_supplier_id, date, details, amount))
                conn.commit()
            self._show_message("Success", "Payment recorded.")
            self.load_suppliers()
            self._load_ledger_for_supplier()
            self.payment_amount.setValue(0)
            self.payment_remarks.clear()
        except sqlite3.Error as e:
            msg = f"Failed to record payment: {e}"
            self._show_message("Database Error", msg)

    def _export_ledger_pdf(self):
        if self.selected_supplier_id is None: return

        company = self.company_name_input.text()
        filename, _ = QFileDialog.getSaveFileName(self, "Save PDF Statement", f"{company}_Statement.pdf", "PDF Files (*.pdf)")
        if not filename: return
        
        doc = QTextDocument()
        html = f"""
        <h1>Supplier Statement</h1>
        <h2>{company}</h2>
        <p>Date: {datetime.now().strftime('%d-%b-%Y')}</p>
        <table width="100%" border="1" cellspacing="0" cellpadding="5">
            <thead>
                <tr><th>Date</th><th>Invoice #</th><th>Details</th><th>Credit (Purchases)</th><th>Debit (Payments)</th><th>Balance</th></tr>
            </thead>
            <tbody>
        """
        for row in range(self.ledger_table.rowCount()):
            html += "<tr>"
            for col in range(self.ledger_table.columnCount()):
                html += f"<td>{self.ledger_table.item(row, col).text()}</td>"
            html += "</tr>"
        
        html += "</tbody></table>"
        doc.setHtml(html)
        
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(filename)
        doc.print(printer)
        msg = f"Statement saved to {filename}"
        self._show_message("Success", msg)

    def _show_message(self, title, message):
        QMessageBox.information(self, title, message)

if __name__ == '__main__':
    app = QApplication(sys.argv)
    window = SupplierWindow()
    window.show()
    sys.exit(app.exec())
