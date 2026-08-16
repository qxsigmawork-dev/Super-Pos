
import sys
import sqlite3
from datetime import datetime, time
from pathlib import Path

from utils.db_path_resolver import get_resource_path
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QGroupBox, QMessageBox, QGridLayout, QTableWidget,
    QTableWidgetItem, QHeaderView, QDialog, QDialogButtonBox,
    QFormLayout, QDoubleSpinBox, QTabWidget, QDateEdit
)
from PySide6.QtCore import Qt, Signal, QDate
from PySide6.QtGui import QFont, QIcon, QTextDocument, QPainter
from PySide6.QtPrintSupport import QPrinter, QPrintDialog
from utils.auto_select_inputs import enable_auto_select, install_numeric_input_auto_select

class CashflowWindow(QWidget):
    """
    Manages cashflow, session closing, and Z-Reports for Super Stationers & Sports.
    """
    DB_FILE = get_resource_path("super_pos.db")
    session_closed = Signal()

    def __init__(self, user_name="Admin", parent=None):
        super().__init__(parent)
        install_numeric_input_auto_select()
        self.user_name = user_name
        self.active_session_id = None
        self._init_db()
        self._init_ui()
        self._check_for_active_session()

    def _init_db(self):
        """Initializes the database and creates necessary tables."""
        try:
            with sqlite3.connect(self.DB_FILE) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS sessions (
                        session_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_name TEXT NOT NULL,
                        start_time TEXT NOT NULL,
                        end_time TEXT,
                        opening_balance REAL NOT NULL,
                        expected_cash REAL,
                        actual_cash REAL,
                        variance REAL
                    )
                """)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS cash_flow (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id INTEGER NOT NULL,
                        timestamp TEXT NOT NULL,
                        type TEXT NOT NULL CHECK(type IN ('Cash In', 'Cash Out')),
                        amount REAL NOT NULL,
                        notes TEXT,
                        FOREIGN KEY(session_id) REFERENCES sessions(session_id)
                    )
                """)
                conn.commit()
        except sqlite3.Error as e:
            msg = f"An error occurred during DB initialization: {e}"
            self._show_message("Database Error", msg)

    def _init_ui(self):
        """Initializes the user interface."""
        self.setWindowTitle("Cashflow & Close Session (Z-Report)")
        self.setWindowIcon(QIcon(str(get_resource_path("assets/cash.png"))))
        self.setMinimumSize(1000, 700)

        main_layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._create_session_tab(), "Current Session")
        self.tabs.addTab(self._create_history_tab(), "Session History & Audit Log")
        main_layout.addWidget(self.tabs)
        
        self._apply_stylesheet()
    
    def _create_session_tab(self):
        """Creates the main tab for the current session management."""
        widget = QWidget()
        layout = QHBoxLayout(widget)

        # Left Panel: Reconciliation Dashboard
        dashboard_group = QGroupBox("Real-Time Cash Reconciliation")
        dashboard_layout = QFormLayout(dashboard_group)
        self.opening_balance_label = self._create_summary_label()
        self.cash_sales_label = self._create_summary_label()
        self.khata_recoveries_label = self._create_summary_label()
        self.cash_in_label = self._create_summary_label()
        self.total_expenses_label = self._create_summary_label(is_negative=True)
        self.cash_out_label = self._create_summary_label(is_negative=True)
        self.expected_cash_label = self._create_summary_label(is_total=True)
        
        dashboard_layout.addRow("[+] Opening Balance:", self.opening_balance_label)
        dashboard_layout.addRow("[+] Total Cash Sales:", self.cash_sales_label)
        dashboard_layout.addRow("[+] Khata Cash Recoveries:", self.khata_recoveries_label)
        dashboard_layout.addRow("[+] Manual Cash In:", self.cash_in_label)
        dashboard_layout.addRow("[-] Total Cash Expenses:", self.total_expenses_label)
        dashboard_layout.addRow("[-] Manual Cash Out:", self.cash_out_label)
        dashboard_layout.addRow("[=] Expected Cash in Drawer:", self.expected_cash_label)

        # Right Panel: Actions
        actions_layout = QVBoxLayout()
        actions_layout.addWidget(self._create_cash_actions_group())
        actions_layout.addWidget(self._create_closing_group())
        actions_layout.addStretch()
        
        layout.addWidget(dashboard_group, 2)
        layout.addLayout(actions_layout, 1)
        return widget

    def _create_history_tab(self):
        """Creates the tab for viewing past session history."""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        
        filter_group = QGroupBox("Filter History")
        filter_layout = QHBoxLayout(filter_group)
        self.start_date_filter = QDateEdit(calendarPopup=True, date=QDate.currentDate().addMonths(-1))
        self.end_date_filter = QDateEdit(calendarPopup=True, date=QDate.currentDate())
        filter_btn = QPushButton("Load History")
        filter_btn.clicked.connect(self.load_session_history)
        filter_layout.addWidget(QLabel("From:"))
        filter_layout.addWidget(self.start_date_filter)
        filter_layout.addWidget(QLabel("To:"))
        filter_layout.addWidget(self.end_date_filter)
        filter_layout.addWidget(filter_btn)
        
        self.history_table = QTableWidget()
        self.history_table.setColumnCount(7)
        self.history_table.setHorizontalHeaderLabels(["Session ID", "User", "Start Time", "End Time", "Expected", "Actual", "Variance"])
        self.history_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        
        layout.addWidget(filter_group)
        layout.addWidget(self.history_table)
        return widget
        
    def _create_summary_label(self, is_negative=False, is_total=False):
        lbl = QLabel("Rs. 0.00")
        if is_total: lbl.setObjectName("TotalLabel")
        elif is_negative: lbl.setObjectName("NegativeLabel")
        else: lbl.setObjectName("PositiveLabel")
        return lbl

    def _create_cash_actions_group(self):
        group = QGroupBox("Cash Drawer Actions")
        layout = QVBoxLayout(group)
        cash_in_btn = QPushButton("Add Cash In (Float)")
        cash_out_btn = QPushButton("Record Cash Out (Drop)")
        cash_in_btn.clicked.connect(lambda: self._show_cash_movement_dialog("Cash In"))
        cash_out_btn.clicked.connect(lambda: self._show_cash_movement_dialog("Cash Out"))
        layout.addWidget(cash_in_btn)
        layout.addWidget(cash_out_btn)
        return group

    def _create_closing_group(self):
        group = QGroupBox("Shift Closing / Z-Report")
        layout = QFormLayout(group)
        self.physical_cash_input = enable_auto_select(QLineEdit("0.00"))
        self.difference_label = QLabel("Rs. 0.00")
        close_btn = QPushButton("Close Session & Print Z-Report")
        self.physical_cash_input.textChanged.connect(self._calculate_difference)
        close_btn.clicked.connect(self._close_session)
        layout.addRow("Physical Cash in Drawer:", self.physical_cash_input)
        layout.addRow("Difference (Short/Over):", self.difference_label)
        layout.addRow(close_btn)
        return group

    # ... Stylesheet and other methods ...
    def _apply_stylesheet(self):
        stylesheet = """
            CashflowWindow { background-color: #F8FAFC; color: #1E293B; }
            QTabWidget::pane { border: 1px solid #E2E8F0; background-color: #FFFFFF; }
            QTabBar::tab { background: #F8FAFC; border: 1px solid #E2E8F0; border-bottom: none; padding: 10px 20px; font-weight: bold; color: #475569; }
            QTabBar::tab:selected { background: #FFFFFF; color: #2563EB; }
            QGroupBox { background-color: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 8px; margin-top: 10px; padding: 15px; }
            QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top center; padding: 0 10px; font-weight: bold; color: #1E293B; }
            QLabel { font-weight: bold; font-size: 14px; color: #1E293B; }
            QLineEdit, QDateEdit { background-color: #FFFFFF; border: 1px solid #94A3B8; padding: 8px; color: #1E293B; font-weight: 600; }
            QLineEdit:focus, QDateEdit:focus { border: 2px solid #2563EB; }
            QPushButton { background-color: #2563EB; color: #FFFFFF; border: none; padding: 8px; border-radius: 4px; font-weight: bold; }
            QPushButton:hover { background-color: #1D4ED8; }
            QPushButton:pressed { background-color: #1E40AF; }
            #PositiveLabel { color: #047857; font-size: 16px; }
            #NegativeLabel { color: #B91C1C; font-size: 16px; }
            #TotalLabel { color: #2563EB; font-size: 20px; font-weight: bold; }
        """
        self.setStyleSheet(stylesheet)
    
    def _check_for_active_session(self):
        with sqlite3.connect(self.DB_FILE) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT session_id FROM sessions WHERE end_time IS NULL")
            session = cursor.fetchone()
        if session:
            self.active_session_id = session[0]
            self.tabs.setTabEnabled(0, True)
            self._update_reconciliation_dashboard()
        else:
            self.active_session_id = None
            self.tabs.setTabEnabled(0, False)
            self._prompt_to_start_session()
            
    def _prompt_to_start_session(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Start New Session")
        form = QFormLayout(dialog)
        amount_input = QDoubleSpinBox()
        amount_input.setRange(0, 999999)
        amount_input.setPrefix("Rs. ")
        form.addRow("Opening Cash Float:", amount_input)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(dialog.accept)
        form.addRow(buttons)
        
        if dialog.exec() == QDialog.DialogCode.Accepted:
            opening_balance = amount_input.value()
            try:
                with sqlite3.connect(self.DB_FILE) as conn:
                    cursor = conn.cursor()
                    cursor.execute("INSERT INTO sessions (user_name, start_time, opening_balance) VALUES (?, ?, ?)",
                                   (self.user_name, datetime.now().isoformat(), opening_balance))
                    self.active_session_id = cursor.lastrowid
                    conn.commit()
                self.tabs.setTabEnabled(0, True)
                self.tabs.setCurrentIndex(0)
                self._update_reconciliation_dashboard()
            except sqlite3.Error as e:
                self._show_message("Error", f"Could not start new session: {e}")

    def _update_reconciliation_dashboard(self):
        if not self.active_session_id: return
        
        with sqlite3.connect(self.DB_FILE) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT start_time, opening_balance FROM sessions WHERE session_id=?", (self.active_session_id,))
            session_data = cursor.fetchone()
            start_time, opening_balance = session_data[0], session_data[1]

            # Cash Sales
            cursor.execute("SELECT SUM(net_total) FROM sales WHERE is_khata = 0 AND created_at >= ?", (start_time,))
            cash_sales = cursor.fetchone()[0] or 0.0
            cursor.execute("SELECT SUM(COALESCE(paid_amount, 0)) FROM sales WHERE is_khata = 1 AND created_at >= ?", (start_time,))
            cash_sales += cursor.fetchone()[0] or 0.0
            
            # Khata Recoveries (cash only)
            cursor.execute("SELECT SUM(credit) FROM customer_ledger WHERE note LIKE '%Cash recovery%' AND transaction_date >= ?", (start_time,))
            khata_recoveries = cursor.fetchone()[0] or 0.0

            # Cash In/Out
            cursor.execute("SELECT type, SUM(amount) FROM cash_flow WHERE session_id=? GROUP BY type", (self.active_session_id,))
            cash_movements = dict(cursor.fetchall())
            cash_in = cash_movements.get('Cash In', 0.0)
            cash_out = cash_movements.get('Cash Out', 0.0)
            
            # Expenses
            start_date_only = datetime.fromisoformat(start_time).strftime('%Y-%m-%d')
            cursor.execute("SELECT SUM(amount) FROM expenses WHERE date >= ?", (start_date_only,))
            expenses = cursor.fetchone()[0] or 0.0
            
        expected = (opening_balance + cash_sales + khata_recoveries + cash_in) - (expenses + cash_out)
        
        self.opening_balance_label.setText(f"Rs. {opening_balance:,.2f}")
        self.cash_sales_label.setText(f"Rs. {cash_sales:,.2f}")
        self.khata_recoveries_label.setText(f"Rs. {khata_recoveries:,.2f}")
        self.cash_in_label.setText(f"Rs. {cash_in:,.2f}")
        self.total_expenses_label.setText(f"Rs. {expenses:,.2f}")
        self.cash_out_label.setText(f"Rs. {cash_out:,.2f}")
        self.expected_cash_label.setText(f"Rs. {expected:,.2f}")
        self._calculate_difference()

    def _show_cash_movement_dialog(self, move_type):
        dialog = QDialog(self)
        dialog.setWindowTitle(move_type)
        form = QFormLayout(dialog)
        amount_input = QDoubleSpinBox(); amount_input.setRange(0.01, 999999); amount_input.setPrefix("Rs. ")
        notes_input = QLineEdit(); notes_input.setPlaceholderText("e.g., Bank Deposit, Owner, Vendor payout")
        form.addRow("Amount:", amount_input); form.addRow("Notes:", notes_input)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept); buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        
        if dialog.exec() == QDialog.DialogCode.Accepted:
            with sqlite3.connect(self.DB_FILE) as conn:
                conn.execute("INSERT INTO cash_flow (session_id, timestamp, type, amount, notes) VALUES (?, ?, ?, ?, ?)",
                             (self.active_session_id, datetime.now().isoformat(), move_type, amount_input.value(), notes_input.text()))
                conn.commit()
            self._update_reconciliation_dashboard()

    def _calculate_difference(self):
        try:
            physical = float(self.physical_cash_input.text())
            expected_str = self.expected_cash_label.text().replace("Rs. ", "").replace(",", "")
            expected = float(expected_str)
            diff = physical - expected
            self.difference_label.setText(f"Rs. {diff:,.2f}")
            if diff < 0: self.difference_label.setStyleSheet("color: #ff4d4d;") # Red for short
            else: self.difference_label.setStyleSheet("color: #39ff14;") # Green for over/exact
        except ValueError:
            self.difference_label.setText("Invalid Input")
            self.difference_label.setStyleSheet("color: #ff9900;")

    def _close_session(self):
        reply = QMessageBox.question(self, "Confirm Close Session", "Are you sure you want to finalize this session? This action cannot be undone.",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.No: return
        
        physical = float(self.physical_cash_input.text())
        expected = float(self.expected_cash_label.text().replace("Rs. ", "").replace(",", ""))
        variance = physical - expected
        end_time = datetime.now().isoformat()
        
        with sqlite3.connect(self.DB_FILE) as conn:
            conn.execute("UPDATE sessions SET end_time=?, expected_cash=?, actual_cash=?, variance=? WHERE session_id=?",
                         (end_time, expected, physical, variance, self.active_session_id))
            conn.commit()
        
        self._print_z_report()
        self.session_closed.emit()
        self._show_message("Session Closed", "The session has been finalized. You can start a new session now.")
        self._check_for_active_session()
        self.load_session_history()

    def _print_z_report(self):
        # Simplified HTML report generation
        doc = QTextDocument()
        html = f"""
        <h3>Z-Report (Session #{self.active_session_id})</h3>
        <p><b>User:</b> {self.user_name}<br><b>Closed at:</b> {datetime.now().strftime('%Y-%m-%d %H:%M')}</p>
        <hr>
        <p><b>[+] Opening Balance:</b> {self.opening_balance_label.text()}</p>
        <p><b>[+] Cash Sales:</b> {self.cash_sales_label.text()}</p>
        <p><b>[+] Khata Recoveries:</b> {self.khata_recoveries_label.text()}</p>
        <p><b>[+] Manual Cash In:</b> {self.cash_in_label.text()}</p>
        <p><b>[-] Expenses:</b> {self.total_expenses_label.text()}</p>
        <p><b>[-] Manual Cash Out:</b> {self.cash_out_label.text()}</p>
        <hr>
        <p><b>Expected in Drawer:</b> {self.expected_cash_label.text()}</p>
        <p><b>Actual Physical Cash:</b> Rs. {float(self.physical_cash_input.text()):,.2f}</p>
        <p><b>DIFFERENCE:</b> {self.difference_label.text()}</p>
        """
        doc.setHtml(html)
        
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        dialog = QPrintDialog(printer, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            doc.print(printer)

    def load_session_history(self):
        start = self.start_date_filter.date().toString("yyyy-MM-dd 00:00:00")
        end = self.end_date_filter.date().toString("yyyy-MM-dd 23:59:59")
        with sqlite3.connect(self.DB_FILE) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT session_id, user_name, start_time, end_time, expected_cash, actual_cash, variance FROM sessions "
                           "WHERE start_time BETWEEN ? AND ? ORDER BY start_time DESC", (start, end))
            rows = cursor.fetchall()
        
        self.history_table.setRowCount(0)
        for row_data in rows:
            row = self.history_table.rowCount()
            self.history_table.insertRow(row)
            for i, data in enumerate(row_data):
                item = str(data) if i < 4 else f"Rs. {data or 0:,.2f}"
                self.history_table.setItem(row, i, QTableWidgetItem(item))

    def _show_message(self, title, message):
        QMessageBox.information(self, title, message)

if __name__ == '__main__':
    app = QApplication(sys.argv)
    window = CashflowWindow()
    window.show()
    sys.exit(app.exec())
