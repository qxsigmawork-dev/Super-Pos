
import sys
import sqlite3
import os
import shutil
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path

from utils.db_path_resolver import get_resource_path
from db_helper import DB_PATH
from utils.quantity_units import format_quantity, format_quantity_totals, normalize_unit
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QGroupBox,
    QLabel, QPushButton, QTableWidget, QTableWidgetItem, QHeaderView,
    QDateEdit, QMessageBox, QFileDialog, QCheckBox, QTabWidget, QDialog,
    QDialogButtonBox, QAbstractItemView
)
from PySide6.QtGui import QFont, QPainter, QColor
from PySide6.QtCore import Qt, QDate
from PySide6.QtPrintSupport import QPrinter, QPrintDialog

class ReportsWindow(QWidget):
    """
    A comprehensive module for financial analytics, profit reporting, and database management,
    updated to use the application's live database schema and a consistent theme.
    """
    DB_PATH = str(DB_PATH)
    DB_FILE = Path(DB_PATH)
    BACKUP_DIR = Path("backups").resolve()

    def __init__(self, db_path=None, parent=None):
        super().__init__(parent)
        self.db_path = str(db_path) if db_path is not None else str(DB_PATH)
        self.DB_PATH = self.db_path
        self.BACKUP_DIR.mkdir(exist_ok=True)
        
        self._init_ui()
        self._connect_signals()
        
        self._filter_month()

    def _init_ui(self):
        """Initializes the user interface of the window with a tabbed layout."""
        self.setWindowTitle("Reports & System Utilities")
        self.setGeometry(100, 100, 1400, 900)
        
        main_layout = QVBoxLayout(self)
        self.tab_widget = QTabWidget()
        main_layout.addWidget(self.tab_widget)

        reports_page = self._create_reports_tab()
        self.tab_widget.addTab(reports_page, "Reports & Analytics")

        self._apply_stylesheet()
    
    def _create_reports_tab(self):
        reports_page = QWidget()
        layout = QVBoxLayout(reports_page)
        layout.addWidget(self._create_date_filter_panel())
        layout.addWidget(self._create_summary_panel())
        layout.addWidget(self._create_top_items_panel())
        layout.addWidget(self._create_export_panel())
        return reports_page

    def set_active_tab(self, tab_name: str):
        for i in range(self.tab_widget.count()):
            if self.tab_widget.tabText(i) == tab_name:
                self.tab_widget.setCurrentIndex(i)
                break
    
    def _create_date_filter_panel(self):
        group = QGroupBox("Select Date Range for Analytics")
        layout = QHBoxLayout(group)
        self.today_button = QPushButton("Today")
        self.week_button = QPushButton("This Week")
        self.month_button = QPushButton("This Month")
        self.start_date_edit = QDateEdit(calendarPopup=True, date=QDate.currentDate())
        self.end_date_edit = QDateEdit(calendarPopup=True, date=QDate.currentDate())
        self.custom_range_button = QPushButton("Apply Custom Range")
        layout.addWidget(self.today_button); layout.addWidget(self.week_button); layout.addWidget(self.month_button)
        layout.addStretch()
        layout.addWidget(QLabel("From:")); layout.addWidget(self.start_date_edit)
        layout.addWidget(QLabel("To:")); layout.addWidget(self.end_date_edit)
        layout.addWidget(self.custom_range_button)
        return group
    
    def _create_summary_panel(self):
        group = QGroupBox("Financial & Profit Analytics")
        layout = QGridLayout(group)
        self.revenue_card = self._create_card("Total Revenue", "Rs. 0.00")
        self.profit_card = self._create_card("Estimated Net Profit", "Rs. 0.00")
        self.khata_card = self._create_card("Outstanding Khata", "Rs. 0.00")
        self.inventory_card = self._create_card("Total Inventory Value", "Rs. 0.00")
        layout.addWidget(self.revenue_card, 0, 0); layout.addWidget(self.profit_card, 0, 1)
        layout.addWidget(self.khata_card, 0, 2); layout.addWidget(self.inventory_card, 0, 3)
        return group

    def _create_card(self, title, initial_value):
        card = QGroupBox(title)
        card.setObjectName("SummaryCard")
        layout = QVBoxLayout(card)
        value_label = QLabel(initial_value)
        value_label.setObjectName("CardValue")
        value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(value_label)
        return card

    def _create_top_items_panel(self):
        group = QGroupBox("Top Performing & Fast Moving Items")
        layout = QVBoxLayout(group)
        self.top_items_table = QTableWidget()
        self.top_items_table.setColumnCount(5)
        self.top_items_table.setHorizontalHeaderLabels(["Item Name", "Quantity Sold", "Unit", "Total Revenue", "Contribution %"])
        self.top_items_table.setShowGrid(True)
        self.top_items_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.top_items_table)
        return group
    
    def _create_export_panel(self):
        group = QGroupBox("Executive Print & Export")
        layout = QHBoxLayout(group)
        self.export_pdf_button = QPushButton("Export Profit Report to PDF")
        layout.addWidget(self.export_pdf_button)
        layout.addStretch()
        return group

    def _apply_stylesheet(self):
        self.setStyleSheet("""
            QWidget {
                background-color: #F8FAFC;
                color: #1E293B;
                font-family: 'Segoe UI';
                font-size: 14px;
            }
            QTabWidget::pane {
                border-top: 2px solid #2563EB;
                background: #FFFFFF;
            }
            QTabBar::tab {
                background: #F8FAFC;
                color: #475569;
                border: 2px solid #E2E8F0;
                border-bottom-color: #E2E8F0;
                border-top-left-radius: 6px;
                border-top-right-radius: 6px;
                min-width: 180px;
                padding: 12px;
                font-weight: 700;
                font-size: 14px;
            }
            QTabBar::tab:selected {
                background: #FFFFFF;
                border-color: #2563EB;
                border-bottom-color: #FFFFFF;
                color: #2563EB;
            }
            QTabBar::tab:!selected:hover {
                background: #E0EDFF;
                border-color: #1D4ED8;
            }
            QGroupBox {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 12px;
                margin-top: 10px;
                padding-top: 25px; /* Spacing for the title */
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top left;
                padding: 5px 15px;
                background-color: #F8FAFC;
                border-radius: 6px;
                color: #1E293B;
                font-weight: 700;
            }
            QGroupBox#SummaryCard {
                background-color: #FFFFFF;
                border: 1px solid #2563EB;
            }
            QLabel#CardValue {
                font-size: 28px;
                font-weight: 700;
                color: #1E293B;
                padding: 10px 0;
            }
            QLabel {
                background-color: transparent;
            }
            QPushButton {
                background-color: #2563EB;
                color: #FFFFFF;
                border: 1px solid #2563EB;
                border-radius: 6px;
                padding: 10px 20px;
                font-weight: 700;
            }
            QPushButton:hover {
                background-color: #1D4ED8;
            }
            QPushButton#RestoreButton {
                background-color: #2563EB;
            }
            QPushButton#RestoreButton:hover {
                background-color: #1D4ED8;
            }
            QDateEdit {
                background-color: #FFFFFF;
                border: 1px solid #94A3B8;
                border-radius: 5px;
                padding: 8px;
                font-weight: 600;
            }
            QDateEdit:focus {
                border: 2px solid #2563EB;
            }
            QDateEdit::drop-down {
                border: none;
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
                color: #1E293B;
            }
            QHeaderView::section {
                background-color: #1E3A8A;
                color: #FFFFFF;
                padding: 12px;
                border: none;
                font-weight: bold;
                height: 35px;
            }
        """)

    def _connect_signals(self):
        self.today_button.clicked.connect(self._filter_today)
        self.week_button.clicked.connect(self._filter_week)
        self.month_button.clicked.connect(self._filter_month)
        self.custom_range_button.clicked.connect(self._filter_custom)
        self.export_pdf_button.clicked.connect(self._export_report_pdf)
        self.tab_widget.currentChanged.connect(self._on_tab_change)

    def _on_tab_change(self, index):
        if self.tab_widget.tabText(index) == "Reports & Analytics":
            self._filter_custom()

    def _refresh_analytics(self, start_date, end_date):
        self._update_summary_cards(start_date, end_date)
        self._update_top_items(start_date, end_date)

    def _get_table_columns(self, cursor, table_name):
        try:
            cursor.execute(f"PRAGMA table_info({table_name})")
            return [row[1] for row in cursor.fetchall()]
        except sqlite3.Error:
            return []

    def _return_table_columns(self, cursor):
        try:
            exists = cursor.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sale_returns'"
            ).fetchone()
            return self._get_table_columns(cursor, "sale_returns") if exists else []
        except sqlite3.Error:
            return []

    def _period_return_total(self, cursor, return_columns, start_date, end_date):
        if not {"return_amount", "return_date"}.issubset(return_columns):
            return 0.0
        cursor.execute(
            """
            SELECT COALESCE(SUM(return_amount), 0)
            FROM sale_returns
            WHERE DATE(return_date) BETWEEN ? AND ?
            """,
            (start_date, end_date),
        )
        return float(cursor.fetchone()[0] or 0.0)

    def _update_summary_cards(self, start_date, end_date):
        try:
            with sqlite3.connect(self.DB_PATH) as conn:
                cursor = conn.cursor()

                sales_table = 'sales_invoices' if 'sales_invoices' in [row[0] for row in cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")] else 'sales'
                sales_cols = self._get_table_columns(cursor, sales_table)
                net_total_col = 'net_total' if 'net_total' in sales_cols else 'amount' if 'amount' in sales_cols else None
                date_col = 'created_at' if 'created_at' in sales_cols else 'date' if 'date' in sales_cols else None
                return_columns = self._return_table_columns(cursor)

                sale_items_table = 'sales_invoice_items' if 'sales_invoice_items' in [row[0] for row in cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")] else 'sale_items'
                sale_items_cols = self._get_table_columns(cursor, sale_items_table)
                cost_price_col = 'cost_price' if 'cost_price' in sale_items_cols else 'buy_price' if 'buy_price' in sale_items_cols else None
                sale_id_col = 'sale_id' if 'sale_id' in sale_items_cols else 'invoice_id' if 'invoice_id' in sale_items_cols else None
                can_join_return_cost = (
                    sales_table == "sales"
                    and sale_items_table == "sale_items"
                    and "id" in sale_items_cols
                    and {"sale_item_id", "return_quantity", "return_date"}.issubset(return_columns)
                )

                total_revenue = 0.0
                if net_total_col and date_col:
                    cursor.execute(f"SELECT COALESCE(SUM({net_total_col}), 0) FROM {sales_table} WHERE DATE({date_col}) BETWEEN ? AND ?", (start_date, end_date))
                    gross_revenue = float(cursor.fetchone()[0] or 0)
                    total_revenue = gross_revenue - self._period_return_total(
                        cursor, return_columns, start_date, end_date
                    )

                cogs = 0.0
                if cost_price_col and sale_id_col and 'quantity' in sale_items_cols:
                    try:
                        cursor.execute(f"""
                            SELECT COALESCE(SUM(si.quantity * si.{cost_price_col}), 0)
                            FROM {sale_items_table} si
                            JOIN {sales_table} s ON si.{sale_id_col} = s.id
                            WHERE DATE(s.{date_col}) BETWEEN ? AND ?
                        """, (start_date, end_date))
                        cogs = float(cursor.fetchone()[0] or 0)
                        if can_join_return_cost and cost_price_col:
                            cursor.execute(f"""
                                SELECT COALESCE(SUM(sr.return_quantity * si.{cost_price_col}), 0)
                                FROM sale_returns sr
                                JOIN sale_items si ON si.id = sr.sale_item_id
                                WHERE DATE(sr.return_date) BETWEEN ? AND ?
                            """, (start_date, end_date))
                            cogs -= float(cursor.fetchone()[0] or 0)
                    except Exception:
                        cogs = 0.0

                total_expenses = 0.0
                try:
                    cursor.execute("SELECT COALESCE(SUM(amount), 0) FROM expenses WHERE DATE(date) BETWEEN ? AND ?", (start_date, end_date))
                    total_expenses = float(cursor.fetchone()[0] or 0)
                except Exception:
                    total_expenses = 0.0

                net_profit = total_revenue - cogs - total_expenses

                outstanding_khata = 0.0
                try:
                    cursor.execute("SELECT COALESCE(SUM(debit), 0) - COALESCE(SUM(credit), 0) FROM customer_ledger")
                    outstanding_khata = float(cursor.fetchone()[0] or 0)
                except Exception:
                    outstanding_khata = 0.0

                inventory_value = 0.0
                try:
                    product_cols = self._get_table_columns(cursor, 'products')
                    stock_col = next((col for col in ['stock', 'quantity', 'current_stock'] if col in product_cols), None)
                    price_col = next((col for col in ['buy_price', 'cost_price', 'purchase_price', 'retail_price', 'selling_price', 'price'] if col in product_cols), None)

                    if stock_col and price_col:
                        cursor.execute(
                            f"SELECT COALESCE(SUM(CAST({stock_col} AS REAL) * CAST({price_col} AS REAL)), 0) FROM products"
                        )
                        inventory_value = float(cursor.fetchone()[0] or 0)
                    elif stock_col:
                        cursor.execute(f"SELECT COALESCE(SUM(CAST({stock_col} AS REAL)), 0) FROM products")
                        inventory_value = float(cursor.fetchone()[0] or 0)
                    else:
                        inventory_value = 0.0
                except Exception:
                    inventory_value = 0.0

                self.revenue_card.findChild(QLabel).setText(f"Rs. {total_revenue:,.2f}")
                self.profit_card.findChild(QLabel).setText(f"Rs. {net_profit:,.2f}")
                self.khata_card.findChild(QLabel).setText(f"Rs. {outstanding_khata:,.2f}")
                self.inventory_card.findChild(QLabel).setText(f"Rs. {inventory_value:,.2f}")

        except Exception as e:
            self._show_message("Database Error", f"Failed to calculate summary analytics: {e}", "critical")


    def _update_top_items(self, start_date, end_date):
        try:
            with sqlite3.connect(self.DB_PATH) as conn:
                cursor = conn.cursor()

                sales_table = 'sales_invoices' if 'sales_invoices' in [row[0] for row in cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")] else 'sales'
                sales_cols = self._get_table_columns(cursor, sales_table)
                net_total_col = 'net_total' if 'net_total' in sales_cols else 'amount' if 'amount' in sales_cols else None
                date_col = 'created_at' if 'created_at' in sales_cols else 'date' if 'date' in sales_cols else None
                return_columns = self._return_table_columns(cursor)

                sale_items_table = 'sales_invoice_items' if 'sales_invoice_items' in [row[0] for row in cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")] else 'sale_items'
                sale_items_cols = self._get_table_columns(cursor, sale_items_table)
                sale_id_col = 'sale_id' if 'sale_id' in sale_items_cols else 'invoice_id' if 'invoice_id' in sale_items_cols else None
                unit_expr = "si.unit" if "unit" in sale_items_cols else "'pcs'"
                can_join_return_items = (
                    sales_table == "sales"
                    and sale_items_table == "sale_items"
                    and {"id", "item_name", "quantity", "total"}.issubset(sale_items_cols)
                    and {"sale_item_id", "return_quantity", "return_amount", "return_date"}.issubset(return_columns)
                )

                total_period_revenue = 1.0
                if net_total_col and date_col:
                    cursor.execute(f"SELECT COALESCE(SUM({net_total_col}), 0) FROM {sales_table} WHERE DATE({date_col}) BETWEEN ? AND ?", (start_date, end_date))
                    period_sales = float(cursor.fetchone()[0] or 0)
                    period_net_revenue = period_sales - self._period_return_total(
                        cursor, return_columns, start_date, end_date
                    )
                    total_period_revenue = period_net_revenue if period_net_revenue > 0 else 0.0

                if sale_id_col and date_col and 'quantity' in sale_items_cols and 'total' in sale_items_cols:
                    if can_join_return_items:
                        cursor.execute(f"""
                            WITH item_activity AS (
                                SELECT si.item_name AS item_name,
                                       SUM(si.quantity) AS qty,
                                       SUM(si.total) AS rev,
                                       {unit_expr} AS unit
                                FROM {sale_items_table} si
                                JOIN {sales_table} s ON si.{sale_id_col} = s.id
                                WHERE DATE(s.{date_col}) BETWEEN ? AND ?
                                GROUP BY si.item_name, unit
                                UNION ALL
                                SELECT si.item_name AS item_name,
                                       -SUM(sr.return_quantity) AS qty,
                                       -SUM(sr.return_amount) AS rev,
                                       {unit_expr} AS unit
                                FROM sale_returns sr
                                JOIN sale_items si ON si.id = sr.sale_item_id
                                WHERE DATE(sr.return_date) BETWEEN ? AND ?
                                GROUP BY si.item_name, unit
                            )
                            SELECT item_name, SUM(qty) AS qty, SUM(rev) AS rev, unit
                            FROM item_activity
                            GROUP BY item_name, unit
                            ORDER BY rev DESC
                            LIMIT 10
                        """, (start_date, end_date, start_date, end_date))
                    else:
                        cursor.execute(f"""
                            SELECT si.item_name, SUM(si.quantity) as qty, SUM(si.total) as rev,
                                   {unit_expr} AS unit
                            FROM {sale_items_table} si
                            JOIN {sales_table} s ON si.{sale_id_col} = s.id
                            WHERE DATE(s.{date_col}) BETWEEN ? AND ?
                            GROUP BY si.item_name, unit ORDER BY rev DESC LIMIT 10
                        """, (start_date, end_date))
                    top_items = cursor.fetchall()
                else:
                    top_items = []

                self.top_items_table.setRowCount(0)
                for row, item_data in enumerate(top_items):
                    self.top_items_table.insertRow(row)
                    name, qty, revenue, unit = item_data
                    contribution = (
                        (float(revenue or 0) / total_period_revenue) * 100
                        if total_period_revenue > 0
                        else 0.0
                    )
                    self.top_items_table.setItem(row, 0, QTableWidgetItem(name or "N/A"))
                    self.top_items_table.setItem(
                        row, 1, QTableWidgetItem(f"{float(qty or 0):,.3f}".rstrip("0").rstrip("."))
                    )
                    self.top_items_table.setItem(row, 2, QTableWidgetItem(normalize_unit(unit)))
                    self.top_items_table.setItem(row, 3, QTableWidgetItem(f"Rs. {float(revenue or 0):,.2f}"))
                    self.top_items_table.setItem(row, 4, QTableWidgetItem(f"{contribution:.2f}%"))
        except Exception as e:
            self._show_message("Database Error", f"Failed to load top items: {e}", "critical")

    def _load_recent_sales(self):
        try:
            with sqlite3.connect(DB_PATH) as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                sales_columns = {row[1] for row in cursor.execute("PRAGMA table_info(sales)").fetchall()}
                total_col = "grand_total" if "grand_total" in sales_columns else "net_total" if "net_total" in sales_columns else "amount"
                paid_col = "paid_amount" if "paid_amount" in sales_columns else "0"
                credit_col = "credit_amount" if "credit_amount" in sales_columns else "0"

                query = f"""
                    SELECT s.id, s.invoice_no, s.created_at,
                           COALESCE(c.name, s.customer_name, 'Walk-in Customer') AS customer_name,
                           COALESCE(s.{total_col}, 0) AS grand_total,
                           COALESCE(s.{paid_col}, 0) AS paid_amount,
                           COALESCE(s.{credit_col}, 0) AS credit_amount
                    FROM sales s
                    LEFT JOIN customers c ON s.customer_id = c.id
                    ORDER BY s.id DESC LIMIT 50
                """
                cursor.execute(query)
                rows = cursor.fetchall()
            self._populate_recent_sales(rows)
        except Exception as e:
            self._show_message("Database Error", f"Unable to fetch recent sales: {e}", "critical")

    def _populate_recent_sales(self, rows):
        self.recent_sales_table.setRowCount(0)
        for row_index, row in enumerate(rows):
            self.recent_sales_table.insertRow(row_index)
            invoice_no = str(row['invoice_no'] or f"#{row['id']}")
            created_at = str(row['created_at'] or "N/A")
            customer_name = str(row['customer_name'] or "Walk-in Customer")
            grand_total = float(row['grand_total'] or 0.0)
            paid_amount = float(row['paid_amount'] or 0.0)
            credit_amount = float(row['credit_amount'] or 0.0)

            if paid_amount >= grand_total and grand_total > 0:
                status_text = "Full Paid"
                status_color = QColor("#22c55e")
            elif paid_amount == 0:
                status_text = "Unpaid / Khata"
                status_color = QColor("#ef4444")
            else:
                status_text = f"Partial (Paid: {paid_amount:,.2f})"
                status_color = QColor("#f97316")

            cells = [
                invoice_no,
                created_at,
                customer_name,
                f"Rs. {grand_total:,.2f}",
                f"Rs. {paid_amount:,.2f}",
                status_text,
            ]
            for col, value in enumerate(cells):
                item = QTableWidgetItem(value)
                if col in {3, 4, 5}:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if col == 5:
                    item.setForeground(status_color)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, int(row['id']))
                self.recent_sales_table.setItem(row_index, col, item)

            print_button = QPushButton("Re-print")
            print_button.setProperty("sale_id", int(row['id']))
            print_button.clicked.connect(partial(self._on_recent_sale_reprint, int(row['id'])))
            print_button.setStyleSheet("padding:4px 8px; font-size:12px;")
            self.recent_sales_table.setCellWidget(row_index, 6, print_button)

    def _on_recent_sale_clicked(self, item):
        row = item.row()
        invoice_item = self.recent_sales_table.item(row, 0)
        if invoice_item is None:
            return
        sale_id = invoice_item.data(Qt.ItemDataRole.UserRole)
        if sale_id is not None:
            self._show_sale_preview(sale_id)

    def _on_recent_sale_double_clicked(self, row, column):
        invoice_item = self.recent_sales_table.item(row, 0)
        if invoice_item is None:
            return
        sale_id = invoice_item.data(Qt.ItemDataRole.UserRole)
        if sale_id is not None:
            self._show_sale_preview(sale_id)

    def _on_recent_sale_reprint(self, sale_id: int):
        try:
            sale = self._fetch_sale_by_id(sale_id)
            if sale is None:
                self._show_message("Print Error", "Sale record not found.", "warning")
                return
            self._print_sale_copy(sale)
        except Exception as e:
            self._show_message("Print Error", f"Unable to print sale copy: {e}", "critical")

    def _fetch_sale_by_id(self, sale_id: int):
        with sqlite3.connect(self.DB_PATH) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM sales WHERE id=?", (sale_id,))
            return cursor.fetchone()

    def _fetch_sale_items(self, sale_id: int):
        with sqlite3.connect(self.DB_PATH) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            columns = self._get_table_columns(cursor, "sale_items")
            unit_column = "unit" if "unit" in columns else "'pcs'"
            cursor.execute(
                f"SELECT item_name, quantity, unit_price, discount, discount_percent, total, "
                f"{unit_column} AS unit FROM sale_items WHERE sale_id=?",
                (sale_id,),
            )
            return cursor.fetchall()

    def _show_sale_preview(self, sale_id: int):
        sale = self._fetch_sale_by_id(sale_id)
        if sale is None:
            self._show_message("Not Found", "Selected sale record was not found.", "warning")
            return

        items = self._fetch_sale_items(sale_id)
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Invoice Details - {sale['invoice_no']}")
        dialog.setMinimumSize(900, 600)
        layout = QVBoxLayout(dialog)

        header_layout = QGridLayout()
        header_layout.addWidget(QLabel(f"Invoice #: {sale['invoice_no']}"), 0, 0)
        header_layout.addWidget(QLabel(f"Date & Time: {sale['created_at']}"), 0, 1)
        header_layout.addWidget(QLabel(f"Customer: {sale['customer_name'] or 'Walk-in Customer'}"), 1, 0)
        header_layout.addWidget(QLabel(f"Paid Cash: Rs. {float(sale['paid_amount'] or 0):,.2f}"), 1, 1)
        header_layout.addWidget(QLabel(f"Grand Total: Rs. {float(sale.get('grand_total') or sale.get('net_total') or sale.get('amount') or 0):,.2f}"), 2, 0)
        header_layout.addWidget(QLabel(f"Credit Amount: Rs. {float(sale.get('credit_amount') or 0):,.2f}"), 2, 1)
        layout.addLayout(header_layout)
        layout.addWidget(QLabel(f"Total Quantities: {format_quantity_totals(items)}"))

        preview_table = QTableWidget(0, 7)
        preview_table.setHorizontalHeaderLabels(["Item Name", "Quantity / Unit", "Unit Rate", "Discount %", "Discount Rs", "Line Total", "Unit"])
        preview_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        preview_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        preview_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        preview_table.setShowGrid(True)
        for row_idx, item in enumerate(items):
            preview_table.insertRow(row_idx)
            preview_table.setItem(row_idx, 0, QTableWidgetItem(str(item['item_name'])))
            preview_table.setItem(row_idx, 1, QTableWidgetItem(format_quantity(item['quantity'], item['unit'])))
            preview_table.setItem(row_idx, 2, QTableWidgetItem(f"Rs. {float(item['unit_price'] or 0):,.2f}"))
            discount_pct = float(item.get('discount_percent') or 0.0)
            preview_table.setItem(row_idx, 3, QTableWidgetItem(f"{discount_pct:.2f}%"))
            preview_table.setItem(row_idx, 4, QTableWidgetItem(f"Rs. {float(item['discount'] or 0):,.2f}"))
            preview_table.setItem(row_idx, 5, QTableWidgetItem(f"Rs. {float(item['total'] or 0):,.2f}"))
            preview_table.setItem(row_idx, 6, QTableWidgetItem(normalize_unit(item["unit"])))
        layout.addWidget(preview_table, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _print_sale_copy(self, sale):
        sale_id = int(sale['id'])
        try:
            from utils.invoice_snapshot import get_invoice_snapshot_for_reprint
            snapshot = get_invoice_snapshot_for_reprint(sqlite3.connect(self.DB_PATH), sale_id)
            sale_data = {
                'invoice_no': str(snapshot.get('invoice_no') or sale['invoice_no']),
                'customer_name': str(snapshot.get('customer_name') or sale.get('customer_name') or 'Walk-in Customer'),
                'invoice_date': str(snapshot.get('created_at', sale['created_at'] or '')).split(' ', 1)[0],
                'invoice_time': str(snapshot.get('created_at', sale['created_at'] or '')).split(' ', 1)[1] if ' ' in str(snapshot.get('created_at', sale['created_at'] or '')) else '',
                'sale_type': str(snapshot.get('billing_mode') or sale.get('sale_type') or sale.get('billing_mode') or 'Retail').title(),
                'subtotal': float(snapshot.get('gross_total') or 0.0),
                'discount_percentage': 0.0,
                'discount_amount': float(snapshot.get('cart_discount') or 0.0),
                'tax_amount': 0.0,
                'total_amount': float(snapshot.get('net_total') or snapshot.get('gross_total') or 0.0),
                'items': [{
                    'name': str(item.get('name') or ''),
                    'qty': float(item.get('quantity') or item.get('qty') or 0),
                    'unit': normalize_unit(item.get('unit')),
                    'price': float(item.get('unit_price') or item.get('price') or 0),
                    'discount': float(item.get('discount') or 0),
                    'discount_percent': float(item.get('discount_percent') or 0.0),
                    'total': float(item.get('total') or 0),
                    'total_price': float(item.get('total') or 0),
                    'unit_price': float(item.get('unit_price') or item.get('price') or 0),
                    'item_category': str(item.get('category') or ''),
                } for item in snapshot.get('items') or []],
                'gross_total': float(snapshot.get('gross_total') or 0.0),
                'cart_discount': float(snapshot.get('cart_discount') or 0.0),
                'net_total': float(snapshot.get('net_total') or 0.0),
                'paid_amount': float(snapshot.get('paid_amount') or 0.0),
                'balance_due': max(0.0, float(snapshot.get('credit_amount') or 0.0)),
                'credit_amount': float(snapshot.get('credit_amount') or 0.0),
                'change_amount': 0.0,
                'shop_info': snapshot.get('shop_info') or {},
                'is_reprint': True,
            }
            from views.a5_invoice_printer import print_a5_invoice
            success, message = print_a5_invoice(sale_data)
            if success:
                self._show_message("Print", message, "information")
            else:
                self._show_message("Print Failed", message, "warning")
        except Exception as e:
            self._show_message("Print Error", f"Failed to print sale copy: {e}", "critical")

    def _filter_today(self):
        today = datetime.now().strftime("%Y-%m-%d")
        self.start_date_edit.setDate(QDate.currentDate())
        self.end_date_edit.setDate(QDate.currentDate())
        self._refresh_analytics(today, today)

    def _filter_week(self):
        today = datetime.now()
        start_of_week = today - timedelta(days=today.weekday())
        end_of_week = start_of_week + timedelta(days=6)
        self.start_date_edit.setDate(QDate.fromString(start_of_week.strftime("%Y-%m-%d"), "yyyy-MM-dd"))
        self.end_date_edit.setDate(QDate.fromString(end_of_week.strftime("%Y-%m-%d"), "yyyy-MM-dd"))
        self._refresh_analytics(start_of_week.strftime("%Y-%m-%d"), end_of_week.strftime("%Y-%m-%d"))

    def _filter_month(self):
        today = datetime.now()
        start_of_month = today.replace(day=1)
        next_month = (start_of_month.replace(day=28) + timedelta(days=4))
        end_of_month = next_month - timedelta(days=next_month.day)
        self.start_date_edit.setDate(QDate.fromString(start_of_month.strftime("%Y-%m-%d"), "yyyy-MM-dd"))
        self.end_date_edit.setDate(QDate.fromString(end_of_month.strftime("%Y-%m-%d"), "yyyy-MM-dd"))
        self._refresh_analytics(start_of_month.strftime("%Y-%m-%d"), end_of_month.strftime("%Y-%m-%d"))
        
    def _filter_custom(self):
        start_date = self.start_date_edit.date().toString("yyyy-MM-dd")
        end_date = self.end_date_edit.date().toString("yyyy-MM-dd")
        self._refresh_analytics(start_date, end_date)

    def _export_report_pdf(self):
        pass

    def _show_message(self, title, message, icon="information"):
        msg_box = QMessageBox(self)
        msg_box.setWindowTitle(title)
        msg_box.setText(message)
        icon_map = {"critical": QMessageBox.Icon.Critical, "warning": QMessageBox.Icon.Warning}
        msg_box.setIcon(icon_map.get(icon, QMessageBox.Icon.Information))
        msg_box.exec()

if __name__ == '__main__':
    app = QApplication(sys.argv)
    window = ReportsWindow()
    window.show()
    sys.exit(app.exec())
