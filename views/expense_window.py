
import sys
import sqlite3
from datetime import datetime, timedelta
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QGroupBox,
    QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
    QHeaderView, QComboBox, QDateEdit, QMessageBox, QDialog,
    QTextEdit
)
from PySide6.QtGui import QFont, QIcon, QPainter, QColor
from PySide6.QtCore import Qt, QDate
from PySide6.QtPrintSupport import QPrinter, QPrintDialog
from db_helper import DB_PATH
from utils.auto_select_inputs import enable_auto_select, install_numeric_input_auto_select
from utils.db_path_resolver import get_resource_path
from database.db_manager import get_shop_metadata
from database.db_manager import DatabaseManager
from services.recycle_bin import soft_delete
from utils.delete_protection import require_delete_pin

class ExpenseWindow(QWidget):
    """
    An advanced module for tracking expenses and providing a daily cash register summary (Roznamcha).
    It features expense management, date-based filtering, and a real-time profit/loss summary.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        install_numeric_input_auto_select()
        self.db_path = DB_PATH
        self.selected_expense_id = None
        self._init_db()
        self._init_ui()
        self._connect_signals()
        self._filter_today() # Load today's data by default

    def _init_db(self):
        """
        Initializes the database and creates necessary tables if they don't exist.
        This now includes 'expenses', 'sales', and 'customer_payments'.
        """
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                # Expense table (original)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS expenses (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        date TEXT NOT NULL,
                        category TEXT NOT NULL,
                        description TEXT,
                        amount REAL NOT NULL
                    )
                """)
                # Sales table (for summary)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS sales (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        date TEXT NOT NULL,
                        payment_type TEXT NOT NULL,
                        grand_total REAL NOT NULL
                    )
                """)
                # Customer payments table (for summary)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS customer_payments (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        date TEXT NOT NULL,
                        customer_id INTEGER,
                        amount_received REAL NOT NULL
                    )
                """)
                conn.commit()
        except sqlite3.Error as e:
            self._show_message("Database Error", f"An error occurred during database initialization: {e}", "critical")

    def _init_ui(self):
        """Initializes the user interface of the window."""
        self.setWindowTitle("Expense Tracker & Daily Cash Register")
        self.setGeometry(100, 100, 1200, 800)
        
        main_layout = QHBoxLayout(self)
        
        # --- Left Panel (Inputs and Table) ---
        left_panel_layout = QVBoxLayout()
        left_panel_layout.addWidget(self._create_filter_panel())
        left_panel_layout.addWidget(self._create_expense_form())
        left_panel_layout.addWidget(self._create_expense_table())
        
        # --- Right Panel (Summary) ---
        right_panel_layout = QVBoxLayout()
        right_panel_layout.addWidget(self._create_summary_panel())
        right_panel_layout.addStretch()

        main_layout.addLayout(left_panel_layout, 7) # 70% width
        main_layout.addLayout(right_panel_layout, 3) # 30% width

        self._apply_stylesheet()

    def _create_summary_panel(self):
        """Creates the 'Roznamcha' or daily cash summary panel."""
        summary_group = QGroupBox("Daily Cash Register (Roznamcha)")
        summary_group.setObjectName("SummaryPanel")
        layout = QGridLayout(summary_group)
        
        self.summary_date_label = QLabel(f"Summary for: {datetime.now().strftime('%d-%b-%Y')}")
        self.summary_date_label.setObjectName("SummaryDateLabel")

        self.total_sales_label = QLabel("Rs. 0.00")
        self.khata_recovery_label = QLabel("Rs. 0.00")
        self.total_expenses_label = QLabel("Rs. 0.00")
        self.net_cash_label = QLabel("Rs. 0.00")
        self.net_cash_label.setObjectName("NetCashLabel")

        layout.addWidget(self.summary_date_label, 0, 0, 1, 2, Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(QLabel("Total Gross Sales:"), 1, 0)
        layout.addWidget(self.total_sales_label, 1, 1, Qt.AlignmentFlag.AlignRight)
        layout.addWidget(QLabel("Khata Recoveries:"), 2, 0)
        layout.addWidget(self.khata_recovery_label, 2, 1, Qt.AlignmentFlag.AlignRight)
        layout.addWidget(QLabel("Total Shop Expenses:"), 3, 0)
        layout.addWidget(self.total_expenses_label, 3, 1, Qt.AlignmentFlag.AlignRight)
        
        separator = QWidget()
        separator.setFixedHeight(2)
        separator.setStyleSheet("background-color: #E2E8F0;")
        layout.addWidget(separator, 4, 0, 1, 2)

        layout.addWidget(QLabel("Net Cash in Hand:"), 5, 0)
        layout.addWidget(self.net_cash_label, 5, 1, Qt.AlignmentFlag.AlignRight)

        self.print_sheet_button = QPushButton("Print Daily Cash Sheet")
        self.print_sheet_button.setObjectName("PrintButton")
        layout.addWidget(self.print_sheet_button, 6, 0, 1, 2)
        
        return summary_group

    def _create_filter_panel(self):
        """Creates the panel with date filtering options."""
        filter_group = QGroupBox("Smart Date Filtering & Search")
        layout = QHBoxLayout(filter_group)

        self.today_button = QPushButton("Today")
        self.week_button = QPushButton("This Week")
        self.month_button = QPushButton("This Month")
        
        self.start_date_edit = QDateEdit(calendarPopup=True)
        self.start_date_edit.setDate(QDate.currentDate())
        self.end_date_edit = QDateEdit(calendarPopup=True)
        self.end_date_edit.setDate(QDate.currentDate())

        self.custom_range_button = QPushButton("Filter Custom Range")
        
        layout.addWidget(self.today_button)
        layout.addWidget(self.week_button)
        layout.addWidget(self.month_button)
        layout.addStretch()
        layout.addWidget(QLabel("From:"))
        layout.addWidget(self.start_date_edit)
        layout.addWidget(QLabel("To:"))
        layout.addWidget(self.end_date_edit)
        layout.addWidget(self.custom_range_button)
        
        return filter_group

    def _create_expense_form(self):
        """Creates the form for adding and editing expenses."""
        form_group = QGroupBox("Expense Management")
        layout = QGridLayout(form_group)

        # Inputs
        self.amount_input = enable_auto_select(QLineEdit())
        self.amount_input.setPlaceholderText("Expense Amount in Rs.")
        self.category_input = QComboBox()
        self.category_input.addItems([
            "Tea/Refreshment", "Electricity/Utility Bill", "Rent", "Staff Salary", 
            "Maintenance", "Packing Material", "Other"
        ])
        self.description_input = QLineEdit()
        self.description_input.setPlaceholderText("Description or notes for the expense")
        self.date_input = QDateEdit(calendarPopup=True)
        self.date_input.setDate(QDate.currentDate())
        
        # Action Buttons
        self.add_button = QPushButton("Add Expense")
        self.edit_button = QPushButton("Edit Selected")
        self.delete_button = QPushButton("Delete Selected")
        self.reset_button = QPushButton("Reset Form")

        layout.addWidget(QLabel("Date:"), 0, 0)
        layout.addWidget(self.date_input, 0, 1)
        layout.addWidget(QLabel("Category:"), 0, 2)
        layout.addWidget(self.category_input, 0, 3)
        layout.addWidget(QLabel("Amount (Rs.):"), 1, 0)
        layout.addWidget(self.amount_input, 1, 1)
        layout.addWidget(QLabel("Description:"), 1, 2)
        layout.addWidget(self.description_input, 1, 3)
        
        button_layout = QHBoxLayout()
        button_layout.addWidget(self.add_button)
        button_layout.addWidget(self.edit_button)
        button_layout.addWidget(self.delete_button)
        button_layout.addWidget(self.reset_button)
        layout.addLayout(button_layout, 2, 0, 1, 4)

        return form_group

    def _create_expense_table(self):
        """Creates the table to display expense history."""
        table_group = QGroupBox("Expense History")
        layout = QVBoxLayout(table_group)
        
        self.expense_table = QTableWidget()
        self.expense_table.setColumnCount(5) # id, Date, Category, Description, Amount
        self.expense_table.setHorizontalHeaderLabels(["ID", "Date", "Category", "Description", "Amount (Rs.)"])
        self.expense_table.setColumnHidden(0, True) # Hide the ID column
        self.expense_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.expense_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.expense_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.expense_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.expense_table.setShowGrid(True)
        
        self.total_expense_display = QLabel("Total Expenses in Table: Rs. 0.00")
        self.total_expense_display.setObjectName("TotalLabel")
        self.total_expense_display.setAlignment(Qt.AlignmentFlag.AlignRight)

        layout.addWidget(self.expense_table)
        layout.addWidget(self.total_expense_display)
        
        return table_group

    def _apply_stylesheet(self):
        """Applies the light modern theme stylesheet."""
        stylesheet = """
            QWidget {
                background-color: #F8FAFC;
                color: #1E293B;
                font-family: 'Segoe UI';
                font-size: 14px;
            }
            QGroupBox {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 8px;
                margin-top: 10px;
                padding: 10px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top center;
                padding: 0 10px;
                color: #1E293B;
                font-weight: bold;
            }
            QLabel {
                background-color: transparent;
                color: #1E293B;
            }
            QLineEdit, QComboBox, QDateEdit {
                background-color: #FFFFFF;
                border: 1px solid #94A3B8;
                border-radius: 6px;
                padding: 8px;
                color: #1E293B;
                font-weight: 600;
            }
            QLineEdit:focus, QComboBox:focus, QDateEdit:focus {
                border: 2px solid #2563EB;
            }
            QPushButton {
                background-color: #2563EB;
                color: #FFFFFF;
                border: none;
                padding: 8px 16px;
                border-radius: 4px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #1D4ED8;
            }
            QPushButton:pressed {
                background-color: #1E40AF;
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
            QHeaderView::section {
                background-color: #1E3A8A;
                color: #FFFFFF;
                padding: 12px;
                border: none;
                font-weight: bold;
                height: 35px;
            }
            QTableWidget::item:selected {
                background-color: #DBEAFE;
                color: #1E293B;
            }
            #TotalLabel {
                font-size: 16px;
                font-weight: bold;
                color: #2563EB;
                padding: 5px;
            }
            #SummaryPanel QLabel {
                font-size: 16px;
            }
            #NetCashLabel {
                font-size: 20px;
                font-weight: bold;
                color: #047857;
            }
            #SummaryDateLabel {
                font-style: italic;
                color: #475569;
                padding-bottom: 10px;
            }
            #PrintButton {
                background-color: #2563EB;
                margin-top: 15px;
            }
            #PrintButton:hover {
                background-color: #1D4ED8;
            }
        """
        self.setStyleSheet(stylesheet)
    
    # --- Signal Connections ---
    def _connect_signals(self):
        """Connects widget signals to appropriate slots."""
        self.add_button.clicked.connect(self._add_or_update_expense)
        self.edit_button.clicked.connect(self._edit_expense)
        self.delete_button.clicked.connect(self._delete_expense)
        self.reset_button.clicked.connect(self._reset_form)
        self.today_button.clicked.connect(self._filter_today)
        self.week_button.clicked.connect(self._filter_week)
        self.month_button.clicked.connect(self._filter_month)
        self.custom_range_button.clicked.connect(self._filter_custom)
        self.print_sheet_button.clicked.connect(self._print_daily_sheet)

    # --- Core Logic & Slots ---
    def _load_data_for_range(self, start_date_str, end_date_str):
        """Loads all expenses and summary data for a given date range."""
        self._load_expenses(start_date_str, end_date_str)
        self._update_summary_panel(start_date_str, end_date_str)
        
        if start_date_str == end_date_str:
            self.summary_date_label.setText(f"Summary for: {datetime.strptime(start_date_str, '%Y-%m-%d').strftime('%d-%b-%Y')}")
        else:
            start = datetime.strptime(start_date_str, '%Y-%m-%d').strftime('%d-%b')
            end = datetime.strptime(end_date_str, '%Y-%m-%d').strftime('%d-%b, %Y')
            self.summary_date_label.setText(f"Summary: {start} to {end}")


    def _load_expenses(self, start_date, end_date):
        """Fetches and displays expenses from the database within a date range."""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT id, date, category, description, amount FROM expenses WHERE date BETWEEN ? AND ? ORDER BY date DESC",
                    (start_date, end_date)
                )
                expenses = cursor.fetchall()
            
            self.expense_table.setRowCount(0)
            total_amount = 0
            for row_num, row_data in enumerate(expenses):
                self.expense_table.insertRow(row_num)
                total_amount += row_data[4]
                for col_num, data in enumerate(row_data):
                    item = QTableWidgetItem(str(data))
                    if col_num == 4: # Amount
                        item.setText(f"{data:,.2f}")
                        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    self.expense_table.setItem(row_num, col_num, item)
            
            self.total_expense_display.setText(f"Total Expenses in Table: Rs. {total_amount:,.2f}")
        except sqlite3.Error as e:
            self._show_message("Database Error", f"Failed to load expenses: {e}", "critical")
    
    def _update_summary_panel(self, start_date, end_date):
        """Updates the Roznamcha panel with data from all relevant tables."""
        total_sales = 0
        khata_recovery = 0
        total_expenses = 0
        
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                # 1. Get Total Gross Sales (Cash Only)
                try:
                    cursor.execute("""
                        SELECT SUM(grand_total) FROM sales 
                        WHERE date BETWEEN ? AND ? AND payment_type = 'Cash'
                    """, (start_date, end_date))
                    result = cursor.fetchone()[0]
                    total_sales = result if result else 0
                except sqlite3.OperationalError: # Table might not exist yet
                    total_sales = 0
                
                # 2. Get Total Customer Khata Recoveries
                try:
                    cursor.execute("""
                        SELECT SUM(amount_received) FROM customer_payments 
                        WHERE date BETWEEN ? AND ?
                    """, (start_date, end_date))
                    result = cursor.fetchone()[0]
                    khata_recovery = result if result else 0
                except sqlite3.OperationalError: # Table might not exist yet
                    khata_recovery = 0

                # 3. Get Total Shop Expenses
                cursor.execute("SELECT SUM(amount) FROM expenses WHERE date BETWEEN ? AND ?", (start_date, end_date))
                result = cursor.fetchone()[0]
                total_expenses = result if result else 0
        
        except sqlite3.Error as e:
            self._show_message("Database Error", f"Failed to calculate summary: {e}", "critical")

        net_cash = (total_sales + khata_recovery) - total_expenses
        
        self.total_sales_label.setText(f"Rs. {total_sales:,.2f}")
        self.khata_recovery_label.setText(f"Rs. {khata_recovery:,.2f}")
        self.total_expenses_label.setText(f"Rs. {total_expenses:,.2f}")
        self.net_cash_label.setText(f"Rs. {net_cash:,.2f}")

    def _add_or_update_expense(self):
        """Handles both adding a new expense and updating an existing one."""
        try:
            amount = float(self.amount_input.text())
            if amount <= 0:
                self._show_message("Invalid Input", "Amount must be a positive number.", "warning")
                return
        except ValueError:
            self._show_message("Invalid Input", "Please enter a valid number for the amount.", "warning")
            return
            
        category = self.category_input.currentText()
        description = self.description_input.text().strip()
        date = self.date_input.date().toString("yyyy-MM-dd")
        
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                if self.selected_expense_id is None: # Add new
                    cursor.execute("""
                        INSERT INTO expenses (date, category, description, amount)
                        VALUES (?, ?, ?, ?)
                    """, (date, category, description, amount))
                    self._show_message("Success", "Expense added successfully.", "information")
                else: # Update existing
                    cursor.execute("""
                        UPDATE expenses SET date = ?, category = ?, description = ?, amount = ?
                        WHERE id = ?
                    """, (date, category, description, amount, self.selected_expense_id))
                    self._show_message("Success", "Expense updated successfully.", "information")
                conn.commit()
        except sqlite3.Error as e:
            self._show_message("Database Error", f"Failed to save expense: {e}", "critical")
        
        self._reset_form()
        self._filter_custom() # Refresh view with current date range

    def _edit_expense(self):
        """Populates the form with data from the selected table row for editing."""
        selected_rows = self.expense_table.selectionModel().selectedRows()
        if not selected_rows:
            self._show_message("Selection Error", "Please select an expense from the table to edit.", "warning")
            return
            
        row = selected_rows[0].row()
        self.selected_expense_id = int(self.expense_table.item(row, 0).text())
        
        date_str = self.expense_table.item(row, 1).text()
        category = self.expense_table.item(row, 2).text()
        description = self.expense_table.item(row, 3).text()
        amount_str = self.expense_table.item(row, 4).text().replace(",", "")
        
        self.date_input.setDate(QDate.fromString(date_str, "yyyy-MM-dd"))
        self.category_input.setCurrentText(category)
        self.description_input.setText(description)
        self.amount_input.setText(amount_str)
        self.add_button.setText("Update Expense")
        self.add_button.setStyleSheet("background-color: #e67e22;") # Visually indicate update mode

    def _delete_expense(self):
        """Deletes the selected expense from the database after confirmation."""
        selected_rows = self.expense_table.selectionModel().selectedRows()
        if not selected_rows:
            self._show_message("Selection Error", "Please select an expense from the table to delete.", "warning")
            return
            
        row = selected_rows[0].row()
        expense_id = int(self.expense_table.item(row, 0).text())
        desc = self.expense_table.item(row, 3).text()
        
        reply = QMessageBox.question(self, 'Confirm Deletion',
            f"""Move this expense to the 30-day Recycle Bin?

'{desc}'""",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No)
            
        if reply == QMessageBox.Yes:
            try:
                with sqlite3.connect(self.db_path) as conn:
                    if not require_delete_pin(self, DatabaseManager(connection=conn)):
                        return
                    soft_delete(
                        conn,
                        entity_type="Expense",
                        table="expenses",
                        record_id=expense_id,
                        summary=desc,
                    )
                self._show_message("Success", "Expense moved to the Recycle Bin.", "information")
                self._filter_custom() # Refresh view
            except (sqlite3.Error, ValueError, LookupError) as e:
                self._show_message("Database Error", f"Failed to delete expense: {e}", "critical")

    def _reset_form(self):
        """Resets the input form to its default state."""
        self.selected_expense_id = None
        self.amount_input.clear()
        self.description_input.clear()
        self.category_input.setCurrentIndex(0)
        self.date_input.setDate(QDate.currentDate())
        self.add_button.setText("Add Expense")
        self.add_button.setStyleSheet("") # Reset style
        self.expense_table.clearSelection()

    # --- Filter Slots ---
    def _filter_today(self):
        today = datetime.now().strftime("%Y-%m-%d")
        self.start_date_edit.setDate(QDate.currentDate())
        self.end_date_edit.setDate(QDate.currentDate())
        self._load_data_for_range(today, today)

    def _filter_week(self):
        today = datetime.now()
        start_of_week = today - timedelta(days=today.weekday())
        end_of_week = start_of_week + timedelta(days=6)
        self.start_date_edit.setDate(QDate.fromString(start_of_week.strftime("%Y-%m-%d"), "yyyy-MM-dd"))
        self.end_date_edit.setDate(QDate.fromString(end_of_week.strftime("%Y-%m-%d"), "yyyy-MM-dd"))
        self._load_data_for_range(start_of_week.strftime("%Y-%m-%d"), end_of_week.strftime("%Y-%m-%d"))

    def _filter_month(self):
        today = datetime.now()
        start_of_month = today.replace(day=1)
        # Find the last day of the month
        next_month = start_of_month.replace(day=28) + timedelta(days=4)
        end_of_month = next_month - timedelta(days=next_month.day)
        self.start_date_edit.setDate(QDate.fromString(start_of_month.strftime("%Y-%m-%d"), "yyyy-MM-dd"))
        self.end_date_edit.setDate(QDate.fromString(end_of_month.strftime("%Y-%m-%d"), "yyyy-MM-dd"))
        self._load_data_for_range(start_of_month.strftime("%Y-%m-%d"), end_of_month.strftime("%Y-%m-%d"))
        
    def _filter_custom(self):
        start_date = self.start_date_edit.date().toString("yyyy-MM-dd")
        end_date = self.end_date_edit.date().toString("yyyy-MM-dd")
        if start_date > end_date:
            self._show_message("Date Error", "Start date cannot be after the end date.", "warning")
            return
        self._load_data_for_range(start_date, end_date)

    # --- Utility Methods ---
    def _show_message(self, title, message, icon="information"):
        msg_box = QMessageBox(self)
        msg_box.setWindowTitle(title)
        msg_box.setText(message)
        if icon == "critical":
            msg_box.setIcon(QMessageBox.Icon.Critical)
        elif icon == "warning":
            msg_box.setIcon(QMessageBox.Icon.Warning)
        else:
            msg_box.setIcon(QMessageBox.Icon.Information)
        msg_box.exec()
        
    def _print_daily_sheet(self):
        """Generates a summary report and opens a print dialog."""
        dialog = QPrintDialog()
        if dialog.exec() == QDialog.Accepted:
            printer = dialog.printer()
            painter = QPainter()
            painter.begin(printer)
            
            # Define fonts and layout
            font_h1 = QFont("Segoe UI", 14, QFont.Weight.Bold)
            font_h2 = QFont("Segoe UI", 12, QFont.Weight.Bold)
            font_body = QFont("Segoe UI", 10)
            font_body_bold = QFont("Segoe UI", 10, QFont.Weight.Bold)
            
            margin = 50
            y_pos = margin
            
            # --- Header ---
            painter.setFont(font_h1)
            painter.drawText(margin, y_pos, f"{get_shop_metadata().get('shop_name') or 'Business Name'} - Daily Cash Sheet")
            y_pos += 40
            
            painter.setFont(font_h2)
            painter.drawText(margin, y_pos, self.summary_date_label.text())
            y_pos += 40

            # --- Summary Section ---
            painter.setFont(font_body_bold)
            painter.drawText(margin, y_pos, "Cash Summary")
            y_pos += 25
            painter.setFont(font_body)
            painter.drawText(margin, y_pos, f"Total Gross Sales: {self.total_sales_label.text()}")
            painter.drawText(400, y_pos, f"Total Khata Recoveries: {self.khata_recovery_label.text()}")
            y_pos += 25
            painter.drawText(margin, y_pos, f"Total Shop Expenses: {self.total_expenses_label.text()}")
            y_pos += 35
            
            painter.setFont(font_body_bold)
            painter.drawText(margin, y_pos, f"Net Cash in Hand: {self.net_cash_label.text()}")
            y_pos += 50
            
            # --- Expense Details ---
            painter.setFont(font_h2)
            painter.drawText(margin, y_pos, "Expense Details for the Period")
            y_pos += 30
            
            painter.setFont(font_body_bold)
            painter.drawText(margin, y_pos, "Date")
            painter.drawText(margin + 100, y_pos, "Category")
            painter.drawText(margin + 300, y_pos, "Description")
            painter.drawText(margin + 550, y_pos, "Amount")
            y_pos += 15
            painter.drawLine(margin, y_pos, int(printer.pageRect().width()) - margin, y_pos)
            y_pos += 15
            
            painter.setFont(font_body)
            for row in range(self.expense_table.rowCount()):
                date = self.expense_table.item(row, 1).text()
                category = self.expense_table.item(row, 2).text()
                desc = self.expense_table.item(row, 3).text()
                amount = self.expense_table.item(row, 4).text()
                
                painter.drawText(margin, y_pos, date)
                painter.drawText(margin + 100, y_pos, category)
                painter.drawText(margin + 300, y_pos, desc)
                painter.drawText(margin + 550, y_pos, amount)
                y_pos += 20
                if y_pos > printer.pageRect().height() - margin:
                    printer.newPage()
                    y_pos = margin

            painter.end()
            self._show_message("Print", "Report sent to printer.", "information")


if __name__ == '__main__':
    app = QApplication(sys.argv)
    window = ExpenseWindow()
    window.show()
    sys.exit(app.exec())
