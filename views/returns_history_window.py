
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from database.db_manager import DatabaseManager
from services.calculator import calculate_cart_payload

from utils.db_path_resolver import get_resource_path
from utils.payment_breakdown import resolve_payment_breakdown
from utils.quantity_units import (
    ensure_garment_unit_schema,
    format_item_quantities,
    format_quantity,
    format_quantity_number,
    format_quantity_totals,
    is_valid_quantity,
    normalize_unit,
)
from db_helper import DB_PATH
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QIcon, QTextDocument, QColor
from PySide6.QtPrintSupport import QPrinter, QPrintDialog
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QFrame,
    QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QSizePolicy, QSpinBox, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget
)

# Define Asset Path
ASSETS = Path(__file__).resolve().parent.parent / "assets"

class ReturnsHistoryWindow(QWidget):
    """
    A module for searching invoice history, processing returns,
    and managing refunds and stock adjustments.
    """
    def __init__(self, user_info: dict, database: str | Path | sqlite3.Connection = None, parent=None):
        super().__init__(parent)
        self.user_info = user_info
        if database is None:
            database = DB_PATH
        self.connection = database if isinstance(database, sqlite3.Connection) else sqlite3.connect(str(database), timeout=30)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA busy_timeout = 3000")
        self.db = DatabaseManager(connection=self.connection)
        self._current_invoice_data = {}

        self._ensure_schema()
        self._build_ui()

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
        """Ensures the necessary tables for returns exist."""
        with self.connection:
            self.connection.execute("""
                CREATE TABLE IF NOT EXISTS sale_returns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sale_item_id INTEGER NOT NULL,
                    sale_id INTEGER NOT NULL,
                    product_id INTEGER,
                    return_quantity REAL NOT NULL,
                    return_amount REAL NOT NULL,
                    return_date TEXT NOT NULL,
                    processed_by TEXT,
                    FOREIGN KEY (sale_item_id) REFERENCES sale_items(id),
                    FOREIGN KEY (sale_id) REFERENCES sales(id),
                    FOREIGN KEY (product_id) REFERENCES products(id)
                );
            """)
            ensure_garment_unit_schema(self.connection)

    def _build_ui(self) -> None:
        """Constructs the user interface as a 2-tab layout.

        Tab 1: Invoice History & Customer Insights (search, customer summary, invoice list, detailed preview)
        Tab 2: Process Return & Refund (search invoice, select items to return)
        """
        from PySide6.QtWidgets import QTabWidget

        self.setWindowTitle("Invoice History & Product Returns")
        self.setMinimumSize(1200, 800)
        self.setStyleSheet(f"""
            QWidget {{
                background-color: #F8FAFC;
                color: #1E293B;
                font-family: 'Segoe UI';
            }}
            QFrame#mainPanel {{
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 12px;
            }}
            QLineEdit {{
                background-color: #FFFFFF;
                border: 1px solid #94A3B8;
                border-radius: 6px;
                padding: 8px;
                font-size: 14px;
                color: #1E293B;
                font-weight: 600;
            }}
            QLineEdit:focus {{ border: 2px solid #2563EB; }}
            QPushButton {{
                background-color: #2563EB;
                color: #FFFFFF;
                border: 1px solid #2563EB;
                border-radius: 6px;
                padding: 10px 16px;
                font-weight: 700;
                font-size: 14px;
            }}
            QPushButton:hover {{
                background-color: #1D4ED8;
            }}
            QTableWidget {{
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                gridline-color: #94A3B8;
                color: #0F172A;
                alternate-background-color: #F1F5F9;
            }}
            QTableWidget::item {{ 
                padding: 8px;
                border: 1px solid #F1F5F9;
            }}
            QTableWidget::item:alternate {{
                background-color: #F1F5F9;
            }}
            QTableWidget::item:selected {{ background-color: #DBEAFE; color: #1E293B; }}
            QTabBar::tab {{
                min-width: 150px;
                padding: 8px 12px;
            }}
            QHeaderView::section {{
                background-color: #1E3A8A;
                color: #FFFFFF;
                padding: 12px;
                border: none;
                font-weight: 700;
                height: 35px;
            }}
            QLabel#headerLabel {{
                font-size: 18px;
                font-weight: 700;
                color: #2563EB;
            }}
            QLabel.summaryLabel {{
                font-size: 13px;
                color: #475569;
            }}
        """)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(12, 12, 12, 12)

        tabs = QTabWidget()
        tabs.setUsesScrollButtons(True)
        tabs.tabBar().setElideMode(Qt.TextElideMode.ElideNone)
        tabs.currentChanged.connect(self._on_history_tab_changed)

        # --- Tab 1: History & Insights ---
        tab1 = QWidget(); tab1_layout = QHBoxLayout(tab1); tab1_layout.setContentsMargins(0, 0, 0, 0)

        # Left sidebar
        left_frame = QFrame(); left_frame.setObjectName("mainPanel"); left_layout = QVBoxLayout(left_frame); left_layout.setSpacing(12)
        search_panel = QFrame(); search_panel.setObjectName("mainPanel")
        search_layout = QHBoxLayout(search_panel); search_layout.setSpacing(8)
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search by Customer Name or Invoice Number...")
        self.search_input.returnPressed.connect(self.search_invoice)
        # Keep references for backwards compatibility
        self.invoice_id_input = self.search_input
        self.customer_input = self.search_input
        search_button = QPushButton("Search")
        search_button.clicked.connect(self.search_invoice)
        search_layout.addWidget(self.search_input)
        search_layout.addWidget(search_button)

        self.customer_summary_widget = QFrame(); self.customer_summary_widget.setObjectName("mainPanel")
        cs_layout = QVBoxLayout(self.customer_summary_widget)
        self.cs_total_purchase = QLabel("Total Lifetime Purchase: Rs. 0.00"); self.cs_total_purchase.setProperty("class", "summaryLabel")
        self.cs_invoice_count = QLabel("Total Invoices: 0"); self.cs_invoice_count.setProperty("class", "summaryLabel")
        self.cs_khata_balance = QLabel("Current Khata Balance: Rs. 0.00"); self.cs_khata_balance.setProperty("class", "summaryLabel")
        cs_layout.addWidget(self.cs_total_purchase); cs_layout.addWidget(self.cs_invoice_count); cs_layout.addWidget(self.cs_khata_balance)

        self.invoice_results_table = QTableWidget(0, 6)
        self.invoice_results_table.setHorizontalHeaderLabels([
            "Invoice Number", "Date & Time", "Customer", "Total Amount", "Paid Amount", "Status"
        ])
        self.invoice_results_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.invoice_results_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.invoice_results_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.invoice_results_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.invoice_results_table.setShowGrid(True)
        self.invoice_results_table.itemSelectionChanged.connect(self._on_invoice_selection_changed)

        left_layout.addWidget(search_panel); left_layout.addWidget(self.customer_summary_widget); left_layout.addWidget(self.invoice_results_table, 1)

        # Right preview
        right_frame = QFrame(); right_frame.setObjectName("mainPanel"); right_layout = QVBoxLayout(right_frame)
        self.invoice_id_label = QLabel("Invoice: N/A"); self.invoice_id_label.setObjectName("headerLabel")
        self.customer_name_label = QLabel("Customer: N/A"); self.customer_name_label.setProperty("class", "summaryLabel")
        self.cashier_name_label = QLabel("Cashier: N/A"); self.cashier_name_label.setProperty("class", "summaryLabel")
        self.bill_amount_label = QLabel("Total Bill: Rs. 0.00"); self.bill_amount_label.setProperty("class", "summaryLabel")
        self.cash_received_label = QLabel("Cash Received: Rs. 0.00"); self.cash_received_label.setProperty("class", "summaryLabel")
        self.khata_added_label = QLabel("Added to Khata: Rs. 0.00"); self.khata_added_label.setProperty("class", "summaryLabel")
        self.payment_status_label = QLabel("Payment Status: FULL CASH"); self.payment_status_label.setProperty("class", "summaryLabel")
        right_layout.addWidget(self.invoice_id_label); right_layout.addWidget(self.customer_name_label); right_layout.addWidget(self.cashier_name_label); right_layout.addWidget(self.bill_amount_label); right_layout.addWidget(self.cash_received_label); right_layout.addWidget(self.khata_added_label); right_layout.addWidget(self.payment_status_label)

        self.preview_items_table = QTableWidget()
        preview_columns = ["Item Name", "Quantity", "Unit Price", "Discount %", "Net Total", "Unit"]
        self.preview_items_table.setColumnCount(len(preview_columns)); self.preview_items_table.setHorizontalHeaderLabels(preview_columns)
        self.preview_items_table.setShowGrid(True)
        self.preview_items_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        right_layout.addWidget(self.preview_items_table, 1)

        print_button = QPushButton("Print Bill Copy"); print_button.clicked.connect(self._print_selected_invoice_copy)
        right_layout.addWidget(print_button)

        tab1_layout.addWidget(left_frame, 3); tab1_layout.addWidget(right_frame, 5)

        # --- Tab 2: Returns & Refunds ---
        tab2 = QWidget(); tab2_layout = QVBoxLayout(tab2); tab2_layout.setContentsMargins(0, 0, 0, 0)
        return_search_layout = QHBoxLayout()
        self.invoice_id_return_input = QLineEdit(); self.invoice_id_return_input.setPlaceholderText("Search Invoice ID to return (exact)")
        return_search_button = QPushButton("Load Invoice"); return_search_button.clicked.connect(self.search_invoice_for_return)
        return_search_layout.addWidget(self.invoice_id_return_input); return_search_layout.addWidget(return_search_button)

        self.return_items_table = QTableWidget()
        self.return_items_table.verticalHeader().setMinimumSectionSize(50)
        self.return_items_table.verticalHeader().setDefaultSectionSize(50)
        self.return_items_table.setStyleSheet("QTableView::item { padding: 0px; margin: 0px; }")
        return_columns = ["Item Name", "Barcode", "Unit Price", "Purchased Qty", "Returned Qty", "Return Qty", "Return Amount", "Unit"]
        self.return_items_table.setColumnCount(len(return_columns)); self.return_items_table.setHorizontalHeaderLabels(return_columns)
        self.return_items_table.setShowGrid(True)
        self.return_items_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.return_quantity_summary_label = QLabel("Invoice quantities: —")

        bottom_panel = QHBoxLayout()
        self.total_return_label = QLabel("Total Return Amount: Rs. 0.00")
        self.total_return_label.setStyleSheet("font-size: 16px; font-weight: 700; color: #00f5d4;")
        process_button = QPushButton("Process Return & Refund"); process_button.clicked.connect(self.process_return)
        bottom_panel.addWidget(self.total_return_label); bottom_panel.addStretch(); bottom_panel.addWidget(process_button)

        tab2_layout.addLayout(return_search_layout)
        tab2_layout.addWidget(self.return_quantity_summary_label)
        tab2_layout.addWidget(self.return_items_table, 1)
        tab2_layout.addLayout(bottom_panel)

        tab3 = QWidget(); tab3_layout = QVBoxLayout(tab3); tab3_layout.setContentsMargins(0, 0, 0, 0)
        self.recent_sales_table = QTableWidget(0, 7)
        self.recent_sales_table.setHorizontalHeaderLabels([
            "Invoice #", "Date & Time", "Customer Name", "Total Amount",
            "Paid Cash", "Payment Status", "Action"
        ])
        self._configure_invoice_action_column(self.recent_sales_table)
        self.recent_sales_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.recent_sales_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.recent_sales_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.recent_sales_table.setShowGrid(True)
        self.recent_sales_table.itemDoubleClicked.connect(self._on_recent_sale_item_double_clicked)
        tab3_layout.addWidget(self.recent_sales_table)

        tabs.addTab(tab1, "Invoice History & Customer Insights"); tabs.addTab(tab2, "Process Return & Refund"); tabs.addTab(tab3, "⚡ Recent Sales Log")
        root_layout.addWidget(tabs)

    @staticmethod
    def _get_item_value(item_data: Any, key: str, default: Any = None) -> Any:
        """Safely reads a value from either a sqlite3.Row or a plain dictionary."""
        if isinstance(item_data, sqlite3.Row):
            return item_data[key] if key in item_data.keys() else default
        if hasattr(item_data, "get"):
            return item_data.get(key, default)
        return default

    @staticmethod
    def _sale_total_from_row(sale_row: sqlite3.Row | dict[str, Any] | None) -> float:
        """Read the immutable sale total from the persisted invoice, never by recalculating from product prices."""
        if sale_row is None:
            return 0.0
        keys = sale_row.keys() if hasattr(sale_row, "keys") else sale_row.keys()
        for key in ("total_amount", "net_total", "grand_total", "amount"):
            if key in keys:
                value = sale_row[key]
                if value is not None:
                    return float(value)
        return 0.0

    def _load_shop_info(self) -> dict[str, str]:
        """Fetches shop metadata from database settings or config.json with safe fallback defaults.
        
        Returns a dictionary containing:
            - shop_name: Business name
            - shop_address: Shop location/address
            - shop_phone: Contact phone number
            - footer_text: Receipt footer text
            - thermal_printer_name: Name of thermal printer
            - a5_printer_name: Name of A5 printer
        
        Falls back to defaults if settings are not found, ensuring invoices and receipts
        never crash due to missing configuration.
        """
        settings: dict[str, Any] = {}
        
        # Try to load from config.json first
        try:
            config_path = Path(get_resource_path("config.json"))
            if config_path.exists():
                with open(config_path, "r", encoding="utf-8") as f:
                    settings = json.load(f) or {}
        except (OSError, json.JSONDecodeError):
            settings = {}
        
        # Try to get additional settings from database if get_setting is available
        if hasattr(self.connection, 'get_setting'):
            settings.setdefault('shop_name', self.connection.get_setting('shop_name', ''))
            settings.setdefault('address', self.connection.get_setting('address', ''))
            settings.setdefault('phone_numbers', self.connection.get_setting('phone_numbers', ''))
            settings.setdefault('receipt_footer', self.connection.get_setting('receipt_footer', ''))
            settings.setdefault('thermal_printer', self.connection.get_setting('thermal_printer', ''))
            settings.setdefault('a5_printer', self.connection.get_setting('a5_printer', ''))
        
        # Return the standardized dictionary with safe fallback defaults
        return {
            "shop_name": str(settings.get("shop_name") or "Business Name").strip() or "Business Name",
            "shop_address": str(settings.get("address") or "").strip() or "",
            "shop_phone": str(settings.get("phone_numbers") or "").strip() or "",
            "footer_text": str(settings.get("receipt_footer") or "").strip() or "",
            "thermal_printer_name": str(settings.get("thermal_printer") or "").strip() or "",
            "a5_printer_name": str(settings.get("a5_printer") or "").strip() or "",
        }

    def _update_return_amount(self, row: int, column: int):
        """Calculates return amount when user edits the 'Return Qty' cell."""
        if column != 5:
            return

        if row < 0:
            return

        return_qty_widget = self.return_items_table.cellWidget(row, 5)
        if not isinstance(return_qty_widget, QDoubleSpinBox):
            return

        return_qty = float(return_qty_widget.value())
        original_item_data = return_qty_widget.property('item_data')
        if not original_item_data:
            return

        purchased_qty = self._get_item_value(original_item_data, 'quantity', 0)
        returned_qty_cell = self.return_items_table.item(row, 4)
        returned_qty = float(returned_qty_cell.text() or 0) if returned_qty_cell is not None else 0.0

        if return_qty < 0:
            return_qty_widget.setValue(0)
            return
        if return_qty > (float(purchased_qty) - returned_qty):
            QMessageBox.warning(self, "Invalid Quantity", "Return quantity cannot exceed purchased quantity.")
            return_qty_widget.setValue(0)
            return

        price_cell = self.return_items_table.item(row, 2)
        if price_cell is None:
            return

        purchased_qty = float(self._get_item_value(original_item_data, "quantity", 0) or 0)
        line_total = float(self._get_item_value(original_item_data, "total", 0) or 0)
        if purchased_qty > 0 and line_total > 0:
            return_amount = round(line_total * return_qty / purchased_qty, 2)
        else:
            price = float(price_cell.text().replace(",", ""))
            discount_percent = float(
                self._get_item_value(original_item_data, "discount_percent", 0) or 0
            )
            return_amount = round(
                return_qty * price * (1.0 - discount_percent / 100.0), 2
            )

        amount_cell = self.return_items_table.item(row, 6)
        if amount_cell is None:
            amount_cell = QTableWidgetItem("0.00")
            self.return_items_table.setItem(row, 6, amount_cell)

        amount_cell.setText(f"{return_amount:,.2f}")
        self._update_total_return_amount()

    def _update_total_return_amount(self):
        """Updates the total refund amount label at the bottom."""
        total_return = 0.0
        for row in range(self.return_items_table.rowCount()):
            try:
                total_return += float(self.return_items_table.item(row, 6).text().replace(",", ""))
            except (ValueError, AttributeError):
                continue
        self.total_return_label.setText(f"Total Return Amount: Rs. {total_return:,.2f}")

    def _on_history_tab_changed(self, index):
        current_tab = self.sender().tabText(index) if self.sender() else ""
        if current_tab == "⚡ Recent Sales Log":
            self._refresh_recent_sales_tab()

    def _refresh_recent_sales_tab(self):
        try:
            with self.connection:
                columns = {row[1] for row in self.connection.execute("PRAGMA table_info(sales)").fetchall()}
                query = (
                    "SELECT "
                    "s.id, "
                    "s.created_at, "
                    "COALESCE(c.name, 'Walk-in Customer') AS customer_name, "
                    "COALESCE(s.total_amount, 0.0) AS grand_total, "
                    "COALESCE(s.total_amount, 0.0) AS total_amount, "
                    "s.paid_amount, "
                    "s.credit_amount "
                    "FROM sales s LEFT JOIN customers c ON s.customer_id = c.id "
                    "ORDER BY s.id DESC LIMIT 50;"
                )
                rows = self.connection.execute(query).fetchall()
            self._populate_recent_sales_tab(rows)
        except sqlite3.Error as e:
            QMessageBox.critical(self, "Database Error", f"Failed to load recent sales: {e}")

    def load_recent_sales(self) -> None:
        """Refresh the recent-sales table after an invoice mutation."""
        self._refresh_recent_sales_tab()

    def load_invoices(self) -> None:
        """Refresh the current invoice search results after an invoice mutation."""
        if self.invoice_id_input.text().strip() or self.customer_input.text().strip():
            self.search_invoice()

    @staticmethod
    def _configure_invoice_action_column(table: QTableWidget) -> None:
        table.verticalHeader().setMinimumSectionSize(50)
        table.verticalHeader().setDefaultSectionSize(50)
        table.setStyleSheet("QTableView::item { padding: 0px; margin: 0px; }")
        header = table.horizontalHeader()
        header.setMinimumSectionSize(115)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        action_col_index = next(
            (
                column
                for column in range(table.columnCount())
                if table.horizontalHeaderItem(column)
                and table.horizontalHeaderItem(column).text().strip().casefold() == "action"
            ),
            None,
        )
        if action_col_index is None:
            return

        for column in range(table.columnCount()):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(action_col_index, QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(action_col_index, 280)

    def _invoice_action_widget(self, sale_id: int) -> QWidget:
        container = QWidget()
        container.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        view_button = QPushButton("View/Print")
        view_button.setMinimumWidth(120)
        view_button.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)
        view_button.clicked.connect(lambda checked=False, selected_id=sale_id: self._open_recent_sale_dialog(selected_id))
        edit_button = QPushButton("✏️ Edit Invoice")
        edit_button.setMinimumWidth(150)
        edit_button.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)
        edit_button.clicked.connect(lambda checked=False, selected_id=sale_id: self._open_edit_invoice_dialog(selected_id))

        layout.addWidget(view_button)
        layout.addWidget(edit_button)
        return container

    def _populate_recent_sales_tab(self, rows):
        self.recent_sales_table.setRowCount(0)
        for row_index, row in enumerate(rows):
            sale_id = int(row['id'])
            created_at = str(row['created_at'] or "N/A")
            customer_name = str(row['customer_name'] or "Walk-in Customer")
            grand_total = float(row['grand_total'] if 'grand_total' in row.keys() else row['total_amount'] or 0.0)
            paid_amount = float(row['paid_amount'] or 0.0)

            if paid_amount >= grand_total and grand_total > 0:
                status_text = "Full Paid"
                status_color = "#22c55e"
            elif paid_amount == 0:
                status_text = "Unpaid / Khata"
                status_color = "#ef4444"
            else:
                status_text = f"Partial (Paid: {paid_amount:,.2f})"
                status_color = "#f97316"

            self.recent_sales_table.insertRow(row_index)
            self.recent_sales_table.setItem(row_index, 0, QTableWidgetItem(str(sale_id)))
            self.recent_sales_table.setItem(row_index, 1, QTableWidgetItem(created_at))
            self.recent_sales_table.setItem(row_index, 2, QTableWidgetItem(customer_name))
            self.recent_sales_table.setItem(row_index, 3, QTableWidgetItem(f"Rs. {grand_total:,.2f}"))
            self.recent_sales_table.setItem(row_index, 4, QTableWidgetItem(f"Rs. {paid_amount:,.2f}"))
            status_item = QTableWidgetItem(status_text)
            status_item.setForeground(QColor(status_color))
            self.recent_sales_table.setItem(row_index, 5, status_item)
            self.recent_sales_table.setCellWidget(row_index, 6, self._invoice_action_widget(sale_id))

    def _on_recent_sale_item_double_clicked(self, item):
        row = item.row()
        sale_id = int(self.recent_sales_table.item(row, 0).text())
        self._open_recent_sale_dialog(sale_id)

    def _open_recent_sale_dialog(self, sale_id: int):
        sale = self.connection.execute("SELECT * FROM sales WHERE id = ?", (sale_id,)).fetchone()
        if sale is None:
            QMessageBox.warning(self, "Not Found", "Selected sale record was not found.")
            return
        sale = dict(sale)
        items = self.connection.execute(
            "SELECT item_name, quantity, unit, unit_price, discount, discount_percent, total FROM sale_items WHERE sale_id = ?",
            (sale_id,),
        ).fetchall()

        dialog = QDialog(self)
        dialog.setWindowTitle(f"Invoice Details - {sale['invoice_no']}")
        dialog.resize(900, 600)

        layout = QVBoxLayout(dialog)
        header = QGridLayout()
        header.addWidget(QLabel(f"Invoice #: {sale['invoice_no']}"), 0, 0)
        header.addWidget(QLabel(f"Date & Time: {sale['created_at']}"), 0, 1)
        header.addWidget(QLabel(f"Customer: {sale['customer_name'] or 'Walk-in Customer'}"), 1, 0)
        header.addWidget(QLabel(f"Paid Amount: Rs. {float(sale.get('paid_amount') or 0):,.2f}"), 1, 1)
        immutable_total = float(sale.get('total_amount') or sale.get('grand_total') or sale.get('net_total') or 0.0)
        header.addWidget(QLabel(f"Grand Total: Rs. {immutable_total:,.2f}"), 2, 0)
        header.addWidget(QLabel(f"Credit Amount: Rs. {float(sale.get('credit_amount') or 0):,.2f}"), 2, 1)
        layout.addLayout(header)
        layout.addWidget(QLabel(f"Total Quantities: {format_quantity_totals(items)}"))

        preview_table = QTableWidget(0, 6)
        preview_table.setHorizontalHeaderLabels(["Item Name", "Quantity / Unit", "Unit Rate", "Discount %", "Discount Rs", "Line Total"])
        preview_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        preview_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        preview_table.setShowGrid(True)
        for row_idx, item in enumerate(items):
            preview_table.insertRow(row_idx)
            preview_table.setItem(row_idx, 0, QTableWidgetItem(item['item_name']))
            preview_table.setItem(row_idx, 1, QTableWidgetItem(format_quantity(item['quantity'], item['unit'])))
            preview_table.setItem(row_idx, 2, QTableWidgetItem(f"Rs. {float(item['unit_price'] or 0):,.2f}"))
            discount_pct = float(self._get_item_value(item, 'discount_percent', 0.0) or 0.0)
            preview_table.setItem(row_idx, 3, QTableWidgetItem(f"{discount_pct:.2f}%"))
            preview_table.setItem(row_idx, 4, QTableWidgetItem(f"Rs. {float(item['discount'] or 0):,.2f}"))
            preview_table.setItem(row_idx, 5, QTableWidgetItem(f"Rs. {float(item['total'] or 0):,.2f}"))
        layout.addWidget(preview_table, 1)

        buttons = QHBoxLayout()
        print_button = QPushButton("Print Copy")
        print_button.clicked.connect(lambda: self._print_recent_sale_copy(sale_id))
        close_button = QPushButton("Close")
        close_button.clicked.connect(dialog.close)
        buttons.addStretch(); buttons.addWidget(print_button); buttons.addWidget(close_button)
        layout.addLayout(buttons)
        dialog.exec()

    def _print_recent_sale_copy(self, sale_id: int):
        sale = self.db.get_sale_by_id(sale_id)
        if sale is None:
            QMessageBox.warning(self, "Print Error", "Selected sale record was not found.")
            return
        try:
            items = sale.get("items") or []
            receipt_data = sale.get("receipt_data") or {}
            sale_data = {
                'invoice_no': str(sale.get('invoice_no') or 'N/A'),
                'customer_name': str(sale.get('customer_name') or 'Walk-in Customer'),
                'invoice_date': str(sale.get('created_at') or '').split(' ', 1)[0],
                'invoice_time': str(sale.get('created_at') or '').split(' ', 1)[1] if ' ' in str(sale.get('created_at') or '') else '',
                'sale_type': str(sale.get('billing_mode') or sale.get('sale_type') or 'Retail').title(),
                'subtotal': float(sale.get('gross_total') or sale.get('net_total') or 0.0),
                'discount_percentage': 0.0,
                'discount_amount': float(sale.get('cart_discount') or sale.get('discount_amount') or 0.0),
                'tax_amount': 0.0,
                'total_amount': float(sale.get('net_total') or sale.get('total_amount') or 0.0),
                'items': [{
                    'name': str(item.get('item_name') or item.get('name') or ''),
                    'qty': float(item.get('quantity') or item.get('qty') or 0),
                    'unit': normalize_unit(item.get('unit')),
                    'price': float(item.get('unit_price') or item.get('price') or 0),
                    'discount': float(item.get('discount') or 0),
                    'discount_percent': float(item.get('discount_percent') or 0.0),
                    'total': float(item.get('total') or 0),
                    'total_price': float(item.get('total') or 0),
                    'unit_price': float(item.get('unit_price') or item.get('price') or 0),
                } for item in items],
                'gross_total': float(sale.get('gross_total') or 0.0),
                'cart_discount': float(sale.get('cart_discount') or sale.get('discount_amount') or 0.0),
                'net_total': float(sale.get('net_total') or sale.get('total_amount') or 0.0),
                'paid_amount': float(sale.get('paid_amount') or 0.0),
                'balance_due': max(0.0, float(sale.get('credit_amount') or 0.0)),
                'credit_amount': float(sale.get('credit_amount') or 0.0),
                'change_amount': 0.0,
                'shop_info': receipt_data.get('shop_info') or {},
                'is_reprint': True,
            }

            format_dialog = QMessageBox(self)
            format_dialog.setWindowTitle("Select Print Format")
            format_dialog.setText("Which layout do you want to use for this reprint?")
            a5_button = format_dialog.addButton("A5 Invoice", QMessageBox.ButtonRole.ActionRole)
            thermal_button = format_dialog.addButton("Thermal Receipt", QMessageBox.ButtonRole.ActionRole)
            format_dialog.addButton(QMessageBox.StandardButton.Cancel)
            format_dialog.exec()

            selected_button = format_dialog.clickedButton()
            if selected_button is a5_button:
                from views.a5_invoice_printer import print_a5_invoice

                success, msg = print_a5_invoice(sale_data)
            elif selected_button is thermal_button:
                from views.thermal_printer import _resolve_printer_name, print_thermal_receipt

                thermal_printer_name = str(
                    self.db.get_setting("thermal_printer_name", "")
                    or self.db.get_setting("thermal_printer", "")
                    or _resolve_printer_name("thermal")
                ).strip()
                thermal_sale_data = {
                    **sale_data,
                    "customer": sale_data["customer_name"],
                    "date": f"{sale_data['invoice_date']} {sale_data['invoice_time']}".strip(),
                    "gross": sale_data["gross_total"],
                    "discount": sale_data["cart_discount"],
                    "net": sale_data["net_total"],
                }
                success, msg = print_thermal_receipt(
                    thermal_sale_data,
                    printer_name=thermal_printer_name,
                )
            else:
                return
            if success:
                QMessageBox.information(self, "Print", msg)
            else:
                QMessageBox.warning(self, "Print Failed", msg)
        except Exception as e:
            QMessageBox.critical(self, "Print Error", f"Failed to print selected invoice: {e}")

    def _apply_new_invoice_item_row(self, table, item_row: dict, row_index: int) -> None:
        # row: [name, price, qty, discount, total, product_id, is_custom, unit]
        table.insertRow(row_index)
        table.setItem(row_index, 0, QTableWidgetItem(str(item_row.get('name') or 'Custom Item')))
        table.setItem(row_index, 1, QTableWidgetItem(format_quantity_number(item_row.get('quantity', 1))))
        table.setItem(row_index, 2, QTableWidgetItem(f"{float(item_row.get('price', 0.0) or 0.0):,.2f}"))
        table.setItem(row_index, 3, QTableWidgetItem(f"{float(item_row.get('discount_percent', 0.0) or 0.0):,.2f}"))
        total = float(item_row.get('price', 0.0) or 0.0) * float(item_row.get('quantity', 1) or 1.0)
        table.setItem(row_index, 4, QTableWidgetItem(f"{total:,.2f}"))
        table.setItem(row_index, 5, QTableWidgetItem(str(item_row.get('product_id') or '')))
        table.setItem(row_index, 6, QTableWidgetItem('1' if item_row.get('is_custom') else '0'))
        unit_item = QTableWidgetItem(normalize_unit(item_row.get("unit")))
        unit_item.setFlags(unit_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        table.setItem(row_index, 7, unit_item)

    def _open_edit_invoice_dialog(self, sale_id: int):
        sale = self.connection.execute("SELECT * FROM sales WHERE id = ?", (sale_id,)).fetchone()
        if sale is None:
            QMessageBox.warning(self, "Not Found", "Selected invoice not found.")
            return

        sale = dict(sale)
        item_rows = self.connection.execute(
            "SELECT id, product_id, barcode, item_name, unit_price, quantity, discount, discount_percent, total, unit FROM sale_items WHERE sale_id = ? ORDER BY id",
            (sale_id,),
        ).fetchall()

        dialog = QDialog(self)
        dialog.setWindowTitle(f"Edit Invoice - {sale['invoice_no']}")
        dialog.resize(1024, 700)
        layout = QVBoxLayout(dialog)

        form = QFormLayout()
        customer_name_input = QLineEdit(str(sale.get('customer_name') or 'Walk-in Customer'))
        customer_id_input = QLineEdit(str(sale.get('customer_id') or ''))
        paid_input = QDoubleSpinBox(); paid_input.setRange(0.0, 9999999.99); paid_input.setDecimals(2); paid_input.setValue(float(sale.get('paid_amount') or 0.0))
        is_khata_invoice = bool(sale.get('is_khata') or sale.get('customer_id'))
        current_net = float(sale.get('net_total') or sale.get('total_amount') or 0.0)
        khata_input = QDoubleSpinBox(); khata_input.setRange(0.0, 9999999.99); khata_input.setDecimals(2); khata_input.setValue(current_net if is_khata_invoice else float(sale.get('credit_amount') or 0.0))
        form.addRow("Customer Name", customer_name_input)
        form.addRow("Customer ID", customer_id_input)
        form.addRow("Paid Cash", paid_input)
        form.addRow("Khata Allocation", khata_input)
        layout.addLayout(form)

        item_table = QTableWidget(0, 8)
        item_table.setHorizontalHeaderLabels(["Item Name", "Qty", "Unit Price", "Discount %", "Total", "Product ID", "Custom?", "Unit"])
        item_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        item_table.setEditTriggers(QTableWidget.EditTrigger.DoubleClicked | QTableWidget.EditTrigger.EditKeyPressed)
        item_table.setShowGrid(True)
        item_table.setAlternatingRowColors(True)

        for item in item_rows:
            row = {
                'name': item['item_name'],
                'quantity': float(item['quantity'] or 0),
                'price': float(item['unit_price'] or 0),
                'discount_percent': float(self._get_item_value(item, 'discount_percent', 0.0) or 0.0),
                'product_id': item['product_id'],
                'is_custom': item['product_id'] is None,
                'unit': item['unit'],
            }
            self._apply_new_invoice_item_row(item_table, row, item_table.rowCount())

        net_total_label = QLabel("Net Payable: Rs. 0.00")
        net_total_label.setStyleSheet("font-weight:700; color:#0F172A;")

        order_discount_input = QDoubleSpinBox()
        order_discount_input.setRange(0.0, 100.0)
        order_discount_input.setDecimals(2)
        order_discount_input.setValue(0.0)
        fixed_discount_input = QDoubleSpinBox()
        fixed_discount_input.setRange(0.0, 9999999.99)
        fixed_discount_input.setDecimals(2)
        fixed_discount_input.setValue(0.0)

        def refresh_invoice_totals() -> None:
            raw_items = []
            for row_idx in range(item_table.rowCount()):
                item_name = item_table.item(row_idx, 0).text().strip() if item_table.item(row_idx, 0) else "Custom Item"
                qty = float((item_table.item(row_idx, 1).text() if item_table.item(row_idx, 1) else '0').strip() or 0.0)
                price = float((item_table.item(row_idx, 2).text() if item_table.item(row_idx, 2) else '0').replace(',', '').replace('Rs.', '').strip() or 0.0)
                discount_pct = float((item_table.item(row_idx, 3).text() if item_table.item(row_idx, 3) else '0').strip() or 0.0)
                raw_items.append({
                    "item_name": item_name,
                    "quantity": qty,
                    "unit_price": price,
                    "discount_percent": discount_pct,
                    "unit": normalize_unit(
                        item_table.item(row_idx, 7).text()
                        if item_table.item(row_idx, 7) else "pcs"
                    ),
                })

            payload = calculate_cart_payload(raw_items, bill_discount=fixed_discount_input.value())
            for row_idx, item in enumerate(payload["items"]):
                total_item = item_table.item(row_idx, 4)
                if total_item is not None and total_item.text() != f"{item['total']:,.2f}":
                    item_table.blockSignals(True)
                    total_item.setText(f"{item['total']:,.2f}")
                    item_table.blockSignals(False)
            net_total_label.setText(f"Net Payable: Rs. {payload['net_payable']:,.2f}")
            if khata_input.value() != payload["net_payable"]:
                khata_input.setValue(payload["net_payable"])
            if hasattr(item_table, 'setCurrentCell'):
                pass

        item_table.itemChanged.connect(lambda _item: refresh_invoice_totals())
        order_discount_input.valueChanged.connect(lambda _value: refresh_invoice_totals())
        fixed_discount_input.valueChanged.connect(lambda _value: refresh_invoice_totals())
        khata_input.valueChanged.connect(lambda _value: refresh_invoice_totals())
        refresh_invoice_totals()

        layout.addWidget(item_table, 1)
        discount_controls = QHBoxLayout()
        discount_controls.addWidget(QLabel("Order Discount %"))
        discount_controls.addWidget(order_discount_input)
        discount_controls.addSpacing(20)
        discount_controls.addWidget(QLabel("Fixed Discount"))
        discount_controls.addWidget(fixed_discount_input)
        discount_controls.addStretch()
        discount_controls.addWidget(net_total_label)
        layout.addLayout(discount_controls)

        buttons_row = QHBoxLayout()
        add_custom_button = QPushButton("➕ Add Custom Item")
        add_inventory_button = QPushButton("＋ Add Inventory Item")
        remove_button = QPushButton("🗑 Remove Selected")
        btn_save = QPushButton("Save Invoice / محفوظ کریں")

        def add_custom_row() -> None:
            row = {'name': 'Custom Item', 'quantity': 1, 'price': 0.0, 'discount_percent': 0.0, 'product_id': None, 'is_custom': True, 'unit': 'pcs'}
            name, ok = QLineEdit().text(), True
            dialog_custom = QDialog(self)
            dialog_custom.setWindowTitle("Custom Item")
            form2 = QFormLayout(dialog_custom)
            item_name = QLineEdit('Loose Paper / Binding Service')
            item_price = QDoubleSpinBox(); item_price.setRange(0.0, 9999999.99); item_price.setDecimals(2); item_price.setValue(0.0)
            item_qty = QDoubleSpinBox(); item_qty.setRange(0.001, 99999); item_qty.setDecimals(0); item_qty.setSingleStep(1.0); item_qty.setValue(1)
            item_unit = QComboBox()
            for unit_key in ("pcs", "meter", "gaz"):
                item_unit.addItem(unit_key, unit_key)
            def update_custom_quantity_unit() -> None:
                unit = normalize_unit(item_unit.currentData())
                item_qty.setDecimals(0 if unit == "pcs" else 3)
                item_qty.setSingleStep(1.0 if unit == "pcs" else 0.1)
                item_qty.setSuffix(f" {unit}")
            item_unit.currentIndexChanged.connect(update_custom_quantity_unit)
            update_custom_quantity_unit()
            form2.addRow("Product Name", item_name)
            form2.addRow("Unit Price", item_price)
            form2.addRow("Quantity", item_qty)
            form2.addRow("Unit", item_unit)
            buttons2 = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            form2.addRow(buttons2)
            buttons2.rejected.connect(dialog_custom.reject)
            def accept_custom() -> None:
                if not item_name.text().strip():
                    QMessageBox.warning(dialog_custom, "Missing Name", "Please enter a custom item name.")
                    return
                unit = normalize_unit(item_unit.currentData())
                if not is_valid_quantity(item_qty.value(), unit):
                    QMessageBox.warning(
                        dialog_custom,
                        "Invalid Quantity",
                        "Piece quantities must be whole numbers; meter and gaz quantities may use up to three decimals.",
                    )
                    return
                row['name'] = item_name.text().strip()
                row['price'] = float(item_price.value())
                row['quantity'] = float(item_qty.value())
                row['unit'] = unit
                self._apply_new_invoice_item_row(item_table, row, item_table.rowCount())
                dialog_custom.accept()
            buttons2.accepted.connect(accept_custom)
            if dialog_custom.exec() == QDialog.DialogCode.Accepted:
                pass

        def add_inventory_row() -> None:
            product_dialog = QDialog(self)
            product_dialog.setWindowTitle("Select Inventory Item")
            product_dialog.resize(500, 350)
            product_layout = QVBoxLayout(product_dialog)
            search_box = QLineEdit(); search_box.setPlaceholderText("Search item name or barcode")
            product_table = QTableWidget(0, 3)
            product_table.setHorizontalHeaderLabels(["Name", "Barcode", "Retail Price"])
            product_table.setShowGrid(True)
            product_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            product_layout.addWidget(search_box)
            product_layout.addWidget(product_table, 1)

            def refresh_products() -> None:
                term = search_box.text().strip().lower()
                sql = "SELECT id, name, barcode, retail_price FROM products WHERE LOWER(name) LIKE ? OR LOWER(COALESCE(barcode, '')) LIKE ? ORDER BY name LIMIT 50"
                params = (f"%{term}%", f"%{term}%") if term else ("%", "%")
                rows = self.connection.execute(sql, params).fetchall()
                product_table.setRowCount(0)
                for idx, row in enumerate(rows):
                    product_table.insertRow(idx)
                    item = QTableWidgetItem(str(row['name']))
                    item.setData(Qt.ItemDataRole.UserRole, row['id'])
                    product_table.setItem(idx, 0, item)
                    product_table.setItem(idx, 1, QTableWidgetItem(str(row['barcode'] or '')))
                    product_table.setItem(idx, 2, QTableWidgetItem(f"Rs. {float(row['retail_price'] or 0):,.2f}"))

            search_box.textChanged.connect(refresh_products)
            refresh_products()
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            product_layout.addWidget(buttons)
            buttons.rejected.connect(product_dialog.reject)
            def select_product() -> None:
                selected = product_table.currentRow()
                if selected < 0:
                    QMessageBox.warning(product_dialog, "Selection Required", "Select an inventory item first.")
                    return
                item = product_table.item(selected, 0)
                if item is None:
                    return
                product_id = item.data(Qt.ItemDataRole.UserRole)
                product = self.connection.execute("SELECT id, name, barcode, retail_price, wholesale_price, category, unit FROM products WHERE id = ?", (product_id,)).fetchone()
                if product is None:
                    return
                unit = normalize_unit(product["unit"])
                quantity_box = QDoubleSpinBox(); quantity_box.setRange(0.001, 99999); quantity_box.setDecimals(0 if unit == "pcs" else 3); quantity_box.setSingleStep(1.0 if unit == "pcs" else 0.1); quantity_box.setSuffix(f" {unit}"); quantity_box.setValue(1)
                price_box = QDoubleSpinBox(); price_box.setRange(0.0, 9999999.99); price_box.setDecimals(2); price_box.setValue(float(product['retail_price'] or 0.0))
                discount_box = QDoubleSpinBox(); discount_box.setRange(0.0, 100.0); discount_box.setDecimals(2); discount_box.setValue(0.0)
                form3 = QFormLayout()
                form3.addRow("Name", QLabel(str(product['name'])))
                form3.addRow("Barcode", QLabel(str(product['barcode'] or '')))
                form3.addRow("Qty", quantity_box)
                form3.addRow("Unit", QLabel(normalize_unit(product["unit"])))
                form3.addRow("Unit Price", price_box)
                form3.addRow("Discount %", discount_box)
                qd = QDialog(product_dialog)
                qd.setWindowTitle("Add Selected item to Invoice")
                qd.setLayout(form3)
                buttons3 = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
                form3.addRow(buttons3)
                buttons3.rejected.connect(qd.reject)
                def commit_inventory() -> None:
                    if not is_valid_quantity(quantity_box.value(), unit):
                        QMessageBox.warning(
                            qd,
                            "Invalid Quantity",
                            "Piece quantities must be whole numbers; meter and gaz quantities may use up to three decimals.",
                        )
                        return
                    self._apply_new_invoice_item_row(item_table, {
                        'name': product['name'],
                        'quantity': float(quantity_box.value()),
                        'price': float(price_box.value()),
                        'discount_percent': float(discount_box.value()),
                        'product_id': product['id'],
                        'is_custom': False,
                        'unit': unit,
                    }, item_table.rowCount())
                    qd.accept()
                buttons3.accepted.connect(commit_inventory)
                if qd.exec() == QDialog.DialogCode.Accepted:
                    product_dialog.accept()
            buttons.accepted.connect(select_product)
            if product_dialog.exec() == QDialog.DialogCode.Accepted:
                pass

        def remove_selected_rows() -> None:
            selected_rows = sorted({idx.row() for idx in item_table.selectedIndexes()})
            for row in reversed(selected_rows):
                item_table.removeRow(row)

        def save_invoice() -> None:
            try:
                raw_items = []
                for row_idx in range(item_table.rowCount()):
                    item_name = item_table.item(row_idx, 0).text().strip() if item_table.item(row_idx, 0) else "Custom Item"
                    quantity = float((item_table.item(row_idx, 1).text() if item_table.item(row_idx, 1) else "0").strip() or 0.0)
                    price = float((item_table.item(row_idx, 2).text() if item_table.item(row_idx, 2) else "0").replace(",", "").replace("Rs.", "").strip() or 0.0)
                    discount_pct = float((item_table.item(row_idx, 3).text() if item_table.item(row_idx, 3) else "0").strip() or 0.0)
                    product_id_text = item_table.item(row_idx, 5).text().strip() if item_table.item(row_idx, 5) else ""
                    is_custom = (item_table.item(row_idx, 6).text().strip() if item_table.item(row_idx, 6) else "0") == "1"
                    unit = normalize_unit(
                        item_table.item(row_idx, 7).text()
                        if item_table.item(row_idx, 7) else "pcs"
                    )
                    if quantity <= 0 or not item_name:
                        continue
                    if not is_valid_quantity(quantity, unit):
                        QMessageBox.warning(
                            dialog,
                            "Invalid Quantity",
                            f"{item_name}: piece quantities must be whole numbers; meter and gaz quantities may use up to three decimals.",
                        )
                        return
                    raw_items.append({
                        "item_name": item_name,
                        "quantity": quantity,
                        "unit_price": price,
                        "discount_percent": discount_pct,
                        "product_id": None if is_custom or not product_id_text else int(product_id_text),
                        "unit": unit,
                    })

                payload = calculate_cart_payload(raw_items, bill_discount=fixed_discount_input.value())
                success, net_total = self.db.update_invoice_complete_atomic(
                    sale_id=sale_id,
                    invoice_id=sale.get("invoice_no"),
                    customer_id=sale.get("customer_id"),
                    items_list=payload["items"],
                    discount_amount=payload["bill_discount"],
                )
                if not success:
                    QMessageBox.critical(dialog, "Update Failed", "Invoice update could not be committed.")
                    return

                self.load_recent_sales()
                self.load_invoices()
                reply = QMessageBox.question(
                    dialog,
                    "Print Receipt?",
                    "Invoice khate aur database mein update ho gayi hai.\n\nKya aap iska print nikalna chahte hain?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if reply == QMessageBox.StandardButton.Yes:
                    fresh_data = self.db.get_sale_complete_snapshot(sale_id, sale.get("invoice_no"))
                    if fresh_data is None:
                        QMessageBox.critical(dialog, "Print Failed", "Updated invoice could not be loaded for printing.")
                    else:
                        fresh_data["shop_info"] = self._load_shop_info()
                        from views.a5_invoice_printer import print_a5_invoice
                        success, message = print_a5_invoice(fresh_data)
                        if not success:
                            QMessageBox.warning(dialog, "Print Failed", message)
                dialog.accept()
                return

                with self.connection:
                    sale_row = self.connection.execute("SELECT * FROM sales WHERE id = ?", (sale_id,)).fetchone()
                    if sale_row is None:
                        raise ValueError("Invoice not found.")

                    original_items = self.connection.execute("SELECT * FROM sale_items WHERE sale_id = ?", (sale_id,)).fetchall()
                    old_customer_id = sale_row['customer_id']
                    old_invoice_no = sale_row['invoice_no']
                    old_credit = float(sale_row['credit_amount'] or 0.0)

                    for old_item in original_items:
                        if old_item['product_id'] is not None:
                            self.connection.execute("UPDATE products SET stock = stock + ? WHERE id = ?", (float(old_item['quantity'] or 0), int(old_item['product_id'])))

                    if old_customer_id is not None and old_credit > 0:
                        db_manager = DatabaseManager(connection=self.connection)
                        db_manager.get_customer_real_balance(old_customer_id)

                    self.connection.execute("DELETE FROM sale_items WHERE sale_id = ?", (sale_id,))

                    gross_total = 0.0
                    line_discount_total = 0.0
                    item_entries = []
                    for row_idx in range(item_table.rowCount()):
                        item_name = item_table.item(row_idx, 0).text().strip() if item_table.item(row_idx, 0) else "Custom Item"
                        quantity = float((item_table.item(row_idx, 1).text() if item_table.item(row_idx, 1) else '0').strip() or 0)
                        price = float((item_table.item(row_idx, 2).text() if item_table.item(row_idx, 2) else '0').replace(',', '').replace('Rs.', '').strip() or 0)
                        discount_pct = float((item_table.item(row_idx, 3).text() if item_table.item(row_idx, 3) else '0').strip() or 0)
                        product_id = item_table.item(row_idx, 5).text().strip() if item_table.item(row_idx, 5) else ''
                        is_custom = (item_table.item(row_idx, 6).text().strip() if item_table.item(row_idx, 6) else '0') == '1'
                        if quantity <= 0 or not item_name:
                            continue

                        # RATE-DRIVEN MATH: unit_price is already effective, discount_percent is visual-only
                        row_net = quantity * price  # line total = unit_price * quantity, no discount multiplication
                        gross_total += row_net
                        item_entries.append((
                            sale_id,
                            None if is_custom or product_id == '' else int(product_id),
                            None,
                            item_name,
                            price,
                            quantity,
                            0.0,  # discount is cosmetic: store as 0 in database
                            discount_pct,
                            row_net,
                            0.0,
                        ))

                    percent_discount = gross_total * (order_discount_input.value() / 100.0)
                    fixed_discount = float(fixed_discount_input.value())
                    net_total = max(0.0, gross_total - percent_discount - fixed_discount)
                    cart_discount = max(0.0, gross_total - net_total)
                    new_paid = float(paid_input.value())
                    new_credit = float(khata_input.value())

                    for item in item_entries:
                        self.connection.execute(
                            "INSERT INTO sale_items(sale_id, product_id, barcode, item_name, unit_price, quantity, discount, discount_percent, total, cost_price) VALUES(?,?,?,?,?,?,?,?,?,?)",
                            item,
                        )

                    sales_columns = {row[1] for row in self.connection.execute("PRAGMA table_info(sales)").fetchall()}
                    if "receipt_data_json" not in sales_columns:
                        self.connection.execute("ALTER TABLE sales ADD COLUMN receipt_data_json TEXT")
                    if "total_amount" not in sales_columns:
                        self.connection.execute("ALTER TABLE sales ADD COLUMN total_amount REAL NOT NULL DEFAULT 0")
                    if "gross_total" not in sales_columns:
                        self.connection.execute("ALTER TABLE sales ADD COLUMN gross_total REAL NOT NULL DEFAULT 0")
                    if "net_total" not in sales_columns:
                        self.connection.execute("ALTER TABLE sales ADD COLUMN net_total REAL NOT NULL DEFAULT 0")

                    receipt_payload = {
                        "invoice_no": sale_row['invoice_no'],
                        "customer_name": customer_name_input.text().strip() or "Walk-in Customer",
                        "items": [
                            {
                                "item_name": item_name,
                                "quantity": quantity,
                                "unit_price": price,
                                "discount_percent": discount_pct,
                                "total": row_net,
                            }
                            for item_name, quantity, price, discount_pct, row_net in [
                                (
                                    entry[3],
                                    float(entry[5] or 0.0),
                                    float(entry[4] or 0.0),
                                    float(entry[7] or 0.0),
                                    float(entry[8] or 0.0),
                                )
                                for entry in item_entries
                            ]
                        ],
                        "gross_total": float(gross_total),
                        "discount_total": float(cart_discount),
                        "net_total": float(net_total),
                        "paid_amount": float(new_paid),
                        "credit_amount": float(new_credit),
                    }

                    self.connection.execute(
                        "UPDATE sales SET customer_name = ?, paid_amount = ?, credit_amount = ?, gross_total = ?, cart_discount = ?, net_total = ?, total_amount = ?, receipt_data_json = ? WHERE id = ?",
                        (
                            customer_name_input.text().strip() or 'Walk-in Customer',
                            new_paid,
                            new_credit,
                            gross_total,
                            cart_discount,
                            net_total,
                            net_total,
                            json.dumps(receipt_payload, default=str),
                            sale_id,
                        ),
                    )

                    for item in item_entries:
                        product_id = item[1]
                        if product_id is not None:
                            self.connection.execute("UPDATE products SET stock = stock - ? WHERE id = ?", (float(item[5] or 0), int(product_id)))

                    if old_customer_id is not None:
                        closing_ledger = self.connection.execute(
                            "SELECT * FROM customer_ledger WHERE invoice_no = ? AND customer_id = ? ORDER BY id DESC LIMIT 1",
                            (old_invoice_no, old_customer_id),
                        ).fetchone()
                        paid_cash = min(new_paid, net_total)
                        if closing_ledger is None:
                            self.connection.execute(
                                "INSERT INTO customer_ledger(customer_id, transaction_date, invoice_no, debit, credit, note, description) VALUES(?,?,?,?,?,?,?)",
                                (
                                    old_customer_id,
                                    datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                                    old_invoice_no,
                                    net_total,
                                    paid_cash,
                                    f"Updated invoice {old_invoice_no}",
                                    f"Updated invoice {old_invoice_no}",
                                ),
                            )
                        else:
                            self.connection.execute(
                                "UPDATE customer_ledger SET debit = ?, credit = ?, note = ?, description = ?, transaction_date = ? WHERE id = ?",
                                (
                                    net_total,
                                    paid_cash,
                                    f"Updated invoice {old_invoice_no}",
                                    f"Updated invoice {old_invoice_no}",
                                    datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                                    closing_ledger['id'],
                                ),
                            )

                        db_manager = DatabaseManager(connection=self.connection)
                        db_manager.get_customer_real_balance(old_customer_id)

                    from utils.invoice_snapshot import create_invoice_snapshot
                    create_invoice_snapshot(self.connection, sale_id, shop_info=self._load_shop_info())

                dialog.accept()
                self._refresh_recent_sales_tab()
                QMessageBox.information(self, "Updated", "Invoice updated and reprint triggered.")
                self._print_recent_sale_copy(sale_id)
            except Exception as exc:
                QMessageBox.critical(self, "Update Failed", f"Could not update invoice: {exc}")

        add_custom_button.clicked.connect(add_custom_row)
        add_inventory_button.clicked.connect(add_inventory_row)
        remove_button.clicked.connect(remove_selected_rows)
        btn_save.clicked.connect(save_invoice)

        buttons_row.addWidget(add_custom_button); buttons_row.addWidget(add_inventory_button); buttons_row.addWidget(remove_button); buttons_row.addStretch(); buttons_row.addWidget(btn_save)
        layout.addLayout(buttons_row)
        dialog.exec()

    def _populate_invoice_results(self, invoice_rows: list[dict]):
        self.invoice_results_table.setColumnCount(7)
        self.invoice_results_table.setHorizontalHeaderLabels([
            "Invoice Number", "Date & Time", "Customer", "Total Amount", "Paid Amount", "Status", "Action"
        ])
        self._configure_invoice_action_column(self.invoice_results_table)
        self.invoice_results_table.setRowCount(0)
        for invoice in invoice_rows:
            grand_total = float(invoice.get('grand_total') or invoice.get('net_total') or 0.0)
            paid_amount = float(invoice.get('paid_amount') or 0.0)
            if paid_amount == 0 and invoice.get('is_khata'):
                paid_amount = float(self.connection.execute(
                    "SELECT COALESCE(SUM(credit),0) FROM customer_ledger WHERE invoice_no=?",
                    (invoice['invoice_no'],)
                ).fetchone()[0] or 0.0)

            payment_summary = resolve_payment_breakdown(grand_total, paid_amount, None)
            status = payment_summary["payment_status"]
            row = self.invoice_results_table.rowCount()
            self.invoice_results_table.insertRow(row)
            values = [
                invoice['invoice_no'],
                invoice['created_at'],
                invoice['customer_name'] or "N/A",
                f"Rs {float(invoice.get('net_total') or 0):,.2f}",
                f"Rs {paid_amount:,.2f}",
                status,
                "",
            ]
            for col, value in enumerate(values[:-1]):
                item = QTableWidgetItem(value)
                if col in {3, 4, 5}:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                item.setData(Qt.ItemDataRole.UserRole, invoice if col == 0 else None)
                self.invoice_results_table.setItem(row, col, item)
            self.invoice_results_table.setCellWidget(row, 6, self._invoice_action_widget(int(invoice['id'])))

    def search_invoice(self):
        """Fetches invoice details from the database based on search criteria (Customer Name or Invoice Number)."""
        search_term = ""
        if hasattr(self, "search_input") and self.search_input is not None:
            search_term = self.search_input.text().strip()

        invoice_id_crit = self.invoice_id_input.text().strip() if hasattr(self, "invoice_id_input") else ""
        customer_crit = self.customer_input.text().strip() if hasattr(self, "customer_input") else ""

        # Determine effective search term
        term = search_term or invoice_id_crit or customer_crit
        if not term:
            QMessageBox.warning(self, "Search Error", "Please enter a Customer Name or an Invoice Number to search.")
            return

        # Dynamically determine the total column present in sales table
        try:
            cols = {r[1] for r in self.connection.execute("PRAGMA table_info(sales)").fetchall()}
            total_col = "net_total" if "net_total" in cols else ("total_amount" if "total_amount" in cols else "0")
        except sqlite3.Error:
            total_col = "net_total"

        query = (
            f"SELECT id, customer_id, invoice_no, customer_name, cashier_username, "
            f"COALESCE({total_col}, 0) AS total_amount, "
            f"COALESCE({total_col}, 0) AS net_total, "
            f"paid_amount, created_at, is_khata "
            f"FROM sales WHERE "
        )

        # Match either exact/partial invoice_no OR customer_name
        query += "(invoice_no LIKE ? OR LOWER(customer_name) LIKE ?) ORDER BY id DESC"
        params = [f"%{term}%", f"%{term.lower()}%"]

        try:
            results = self.connection.execute(query, params).fetchall()
            if not results:
                QMessageBox.information(self, "Not Found", f"No invoices found for '{term}'.")
                self.invoice_results_table.setVisible(False)
                self.customer_summary_widget.setVisible(False)
                self.preview_items_table.setRowCount(0)
                return

            invoice_rows = [dict(row) for row in results]
            self._populate_invoice_results(invoice_rows)
            self.invoice_results_table.setVisible(True)

            if len(invoice_rows) == 1:
                self.invoice_results_table.selectRow(0)
            else:
                # If multiple invoices found for a customer, show the customer summary
                try:
                    # Find first customer_id that is valid
                    cust_id = next((r.get('customer_id') for r in invoice_rows if r.get('customer_id')), None)
                    if cust_id:
                        self._populate_customer_summary(cust_id)
                    else:
                        self.customer_summary_widget.setVisible(False)
                except sqlite3.Error:
                    self.customer_summary_widget.setVisible(False)
        except sqlite3.Error as e:
            QMessageBox.critical(self, "Database Error", f"Failed to search invoices: {e}")

    def _populate_customer_summary(self, customer_id: int):
        """Query DB for lifetime purchase, invoice count, and khata balance and update labels."""
        total_purchase = 0.0
        invoice_count = 0
        khata_balance = 0.0

        try:
            cols = {r[1] for r in self.connection.execute("PRAGMA table_info(sales)").fetchall()}
            total_col = "net_total" if "net_total" in cols else ("total_amount" if "total_amount" in cols else "0")
        except sqlite3.Error:
            total_col = "net_total"

        cur = self.connection.cursor()
        try:
            row = cur.execute(f"SELECT COALESCE(SUM({total_col}), 0) as total, COUNT(*) as cnt FROM sales WHERE customer_id=?", (customer_id,)).fetchone()
            if row:
                try:
                    total_purchase = float(row['total'] or 0)
                except Exception:
                    total_purchase = float(row[0] or 0)
                try:
                    invoice_count = int(row['cnt'] or 0)
                except Exception:
                    invoice_count = int(row[1] or 0)

            row2 = cur.execute("SELECT COALESCE(SUM(credit),0) as c, COALESCE(SUM(debit),0) as d FROM customer_ledger WHERE customer_id=?", (customer_id,)).fetchone()
            if row2:
                try:
                    khata_balance = float((row2['c'] or 0) - (row2['d'] or 0))
                except Exception:
                    khata_balance = float((row2[0] or 0) - (row2[1] or 0))
        finally:
            cur.close()

        self.cs_total_purchase.setText(f"Total Lifetime Purchase: Rs. {total_purchase:,.2f}")
        self.cs_invoice_count.setText(f"Total Invoices: {invoice_count}")
        self.cs_khata_balance.setText(f"Current Khata Balance: Rs. {khata_balance:,.2f}")
        self.customer_summary_widget.setVisible(True)

    def _load_invoice_items(self, sale_id: int):
        """Populate the preview and return tables for a given sale id."""
        query = """
            SELECT si.id, si.sale_id, si.item_name, si.barcode, si.unit_price, si.quantity,
                   si.discount_percent, si.total, si.product_id, si.unit,
                   (SELECT COALESCE(SUM(sr.return_quantity), 0) 
                    FROM sale_returns sr 
                    WHERE sr.sale_item_id = si.id) as total_returned
            FROM sale_items si
            WHERE si.sale_id = ?
        """
        items = self.connection.execute(query, (sale_id,)).fetchall()

        # Preview (read-only)
        self.preview_items_table.setRowCount(len(items))
        # Return table (editable qty)
        self.return_items_table.setRowCount(len(items))
        self.return_quantity_summary_label.setText(
            f"Invoice quantities: {format_quantity_totals(items)}"
        )

        for row_idx, item in enumerate(items):
            unit = normalize_unit(item["unit"])
            # Preview
            self.preview_items_table.setItem(row_idx, 0, QTableWidgetItem(item['item_name']))
            self.preview_items_table.setItem(row_idx, 1, QTableWidgetItem(format_quantity(item['quantity'], unit)))
            self.preview_items_table.setItem(row_idx, 2, QTableWidgetItem(f"{item['unit_price']:,.2f}"))
            self.preview_items_table.setItem(row_idx, 3, QTableWidgetItem("0"))
            net_total = float(item["total"] or 0.0)
            self.preview_items_table.setItem(row_idx, 4, QTableWidgetItem(f"{net_total:,.2f}"))
            self.preview_items_table.setItem(
                row_idx, 5, QTableWidgetItem(normalize_unit(item["unit"]))
            )

            # Return table
            self.return_items_table.setItem(row_idx, 0, QTableWidgetItem(item['item_name']))
            self.return_items_table.setItem(row_idx, 1, QTableWidgetItem(item['barcode']))
            self.return_items_table.setItem(row_idx, 2, QTableWidgetItem(f"{item['unit_price']:,.2f}"))
            self.return_items_table.setItem(row_idx, 3, QTableWidgetItem(format_quantity(item['quantity'], unit)))
            self.return_items_table.setItem(row_idx, 4, QTableWidgetItem(format_quantity(item['total_returned'], unit)))

            # Return Qty input
            return_qty_widget = QDoubleSpinBox()
            return_qty_widget.setDecimals(0 if unit == "pcs" else 3)
            return_qty_widget.setSingleStep(1.0 if unit == "pcs" else 0.1)
            return_qty_widget.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)
            remaining_qty = max(
                0.0, float(item["quantity"]) - float(item["total_returned"])
            )
            return_qty_widget.setRange(0.0, remaining_qty)
            return_qty_widget.setValue(0)
            return_qty_widget.setSuffix(f" {unit}")
            return_qty_widget.setSpecialValueText("0")
            return_qty_widget.setProperty('item_data', item)
            return_qty_widget.valueChanged.connect(lambda value, row=row_idx: self._update_return_amount(row, 5))
            self.return_items_table.setCellWidget(row_idx, 5, return_qty_widget)

            # Return Amount
            self.return_items_table.setItem(row_idx, 6, QTableWidgetItem("0.00"))
            self.return_items_table.setItem(row_idx, 7, QTableWidgetItem(unit))

        self.preview_items_table.resizeColumnsToContents()
        self.return_items_table.resizeColumnsToContents()

    def _load_selected_invoice(self, invoice: dict) -> None:
        self._current_invoice_data = invoice
        try:
            created_dt = datetime.strptime(invoice['created_at'], '%Y-%m-%d %H:%M:%S')
        except ValueError:
            created_dt = datetime.fromisoformat(invoice['created_at'])
        self.invoice_id_label.setText(f"Invoice: {invoice['invoice_no']} ({created_dt.strftime('%d-%b-%y %I:%M %p')})")
        self.customer_name_label.setText(f"Customer: {invoice['customer_name'] or 'N/A'}")
        self.cashier_name_label.setText(f"Cashier: {invoice['cashier_username'] or 'N/A'}")
        payment_summary = resolve_payment_breakdown(
            invoice.get('grand_total') or invoice.get('net_total') or 0.0,
            invoice.get('paid_amount') or 0.0,
            invoice.get('credit_amount') or None,
        )
        final_total = float(invoice.get('total_amount') or invoice.get('grand_total') or invoice.get('net_total') or 0.0)
        payment_summary = resolve_payment_breakdown(final_total, invoice.get('paid_amount') or 0.0, invoice.get('credit_amount') or None)
        self.bill_amount_label.setText(f"Total Bill: Rs. {payment_summary['grand_total']:,.2f}")
        self.cash_received_label.setText(f"Cash Received: Rs. {payment_summary['paid_amount']:,.2f}")
        self.khata_added_label.setText(f"Added to Khata: Rs. {payment_summary['credit_amount']:,.2f}")
        self.payment_status_label.setText(f"Payment Status: {payment_summary['payment_status']}")
        # Populate customer summary (totals, invoice count, khata balance)
        try:
            cust_id = invoice.get('customer_id')
            if cust_id:
                self._populate_customer_summary(cust_id)
        except sqlite3.Error:
            self.customer_summary_widget.setVisible(False)

        self._load_invoice_items(invoice['id'])

    def search_invoice_for_return(self):
        crit = self.invoice_id_return_input.text().strip()
        if not crit:
            QMessageBox.information(self, "Input Needed", "Please enter an Invoice ID to load.")
            return
        # Try exact invoice_no match first, then numeric id
        row = None
        try:
            row = self.connection.execute("SELECT * FROM sales WHERE invoice_no=?", (crit,)).fetchone()
            if row is None and crit.isnumeric():
                row = self.connection.execute("SELECT * FROM sales WHERE id=?", (int(crit),)).fetchone()

            if not row:
                QMessageBox.information(self, "Not Found", "Invoice not found for return processing.")
                return

            invoice = dict(row)
            self._current_invoice_data = invoice
            # populate both preview and return tables
            self._load_invoice_items(invoice['id'])
            self.invoice_id_label.setText(f"Invoice: {invoice['invoice_no']}")
            self.customer_name_label.setText(f"Customer: {invoice.get('customer_name') or 'N/A'}")
            payment_summary = resolve_payment_breakdown(
                invoice.get('grand_total') or invoice.get('net_total') or 0.0,
                invoice.get('paid_amount') or 0.0,
                invoice.get('credit_amount') or None,
            )
            self.bill_amount_label.setText(f"Total Bill: Rs. {payment_summary['grand_total']:,.2f}")
            self.cash_received_label.setText(f"Cash Received: Rs. {payment_summary['paid_amount']:,.2f}")
            self.khata_added_label.setText(f"Added to Khata: Rs. {payment_summary['credit_amount']:,.2f}")
            self.payment_status_label.setText(f"Payment Status: {payment_summary['payment_status']}")
        except sqlite3.Error as e:
            QMessageBox.critical(self, "Database Error", f"Failed to load invoice: {e}")

    def _print_selected_invoice_copy(self):
        if not self._current_invoice_data:
            QMessageBox.information(self, "No Invoice", "Please select an invoice to print.")
            return
        self._print_recent_sale_copy(int(self._current_invoice_data["id"]))

    def _on_invoice_selection_changed(self):
        selected_rows = self.invoice_results_table.selectionModel().selectedRows()
        if not selected_rows:
            return
        row = selected_rows[0].row()
        item = self.invoice_results_table.item(row, 0)
        if item is None:
            return
        invoice = item.data(Qt.ItemDataRole.UserRole)
        if not invoice:
            return
        self._load_selected_invoice(invoice)

    def process_return(self):
        """Processes the return, updates tables, and prepares a receipt."""
        total_refund = float(self.total_return_label.text().split('Rs.')[-1].replace(",", ""))
        if total_refund <= 0:
            QMessageBox.information(self, "No Items to Return", "Please enter a quantity for at least one item to return.")
            return

        reply = QMessageBox.question(self, "Confirm Return", 
                                     f"You are about to process a return of Rs. {total_refund:,.2f}. Continue?",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.No: return

        try:
            returned_items = []
            with self.connection:
                for row in range(self.return_items_table.rowCount()):
                    return_qty_widget = self.return_items_table.cellWidget(row, 5)
                    if not isinstance(return_qty_widget, QDoubleSpinBox):
                        continue

                    return_qty = float(return_qty_widget.value())
                    if return_qty <= 0:
                        continue

                    item_data = return_qty_widget.property('item_data')
                    if not item_data:
                        continue
                    unit = normalize_unit(self._get_item_value(item_data, "unit"))
                    if not is_valid_quantity(return_qty, unit):
                        raise ValueError(
                            "Piece returns must be whole quantities; meter and gaz returns "
                            "can use up to three decimal places."
                        )

                    sale_item_id = self._get_item_value(item_data, "id")
                    purchased_qty = float(
                        self._get_item_value(item_data, "quantity", 0) or 0
                    )
                    returned_qty = float(
                        self.connection.execute(
                            "SELECT COALESCE(SUM(return_quantity), 0) "
                            "FROM sale_returns WHERE sale_item_id = ?",
                            (sale_item_id,),
                        ).fetchone()[0]
                        or 0
                    )
                    if return_qty > purchased_qty - returned_qty:
                        raise ValueError(
                            "Return quantity exceeds the remaining quantity on this invoice."
                        )
                    line_total = float(
                        self._get_item_value(item_data, "total", 0) or 0
                    )
                    if purchased_qty <= 0:
                        raise ValueError("The original invoice quantity is invalid.")
                    return_amount = round(line_total * return_qty / purchased_qty, 2)
                    returned_items.append({
                        "item_name": self._get_item_value(item_data, "item_name", "Item"),
                        "quantity": return_qty,
                        "unit": unit,
                    })

                    self.connection.execute("""
                        INSERT INTO sale_returns (sale_item_id, sale_id, product_id, return_quantity, return_amount, return_date, processed_by, unit)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        sale_item_id,
                        self._get_item_value(item_data, 'sale_id'),
                        self._get_item_value(item_data, 'product_id'),
                        return_qty,
                        return_amount,
                        datetime.now().isoformat(),
                        self.user_info.get('username'),
                        unit,
                    ))

                    if self._get_item_value(item_data, 'product_id'):
                        self.connection.execute("UPDATE products SET stock = stock + ? WHERE id = ?", (return_qty, self._get_item_value(item_data, 'product_id')))

                if self._current_invoice_data.get('is_khata'):
                    return_details = format_item_quantities(returned_items)
                    self.connection.execute("""
                        INSERT INTO customer_ledger(
                            customer_id, transaction_date, invoice_no, credit, note, description
                        )
                        VALUES (?, ?, ?, ?, ?, ?)
                    """, (
                        self._current_invoice_data['customer_id'], datetime.now().isoformat(),
                        self._current_invoice_data['invoice_no'], total_refund, "Item Return",
                        f"Returned: {return_details}" if return_details else "Item Return",
                    ))
                else:
                    self.connection.execute("""
                        INSERT INTO expenses (date, category, amount, description) VALUES (?, ?, ?, ?)
                    """, (
                        datetime.now().date().isoformat(), "Customer Refund", total_refund,
                        f"Refund for invoice {self._current_invoice_data['invoice_no']}"
                    ))

            QMessageBox.information(self, "Success", "Return processed successfully.")
            self._load_invoice_items(self._current_invoice_data['id'])

        except (sqlite3.Error, ValueError) as e:
            QMessageBox.critical(self, "Processing Failed", f"An error occurred: {e}")

if __name__ == '__main__':
    app = QApplication([])
    # Mock user_info for standalone testing
    mock_user = {'id': 1, 'username': 'testadmin', 'role': 'Admin', 'full_name': 'Test Admin'}
    window = ReturnsHistoryWindow(user_info=mock_user)
    window.show()
    app.exec()
