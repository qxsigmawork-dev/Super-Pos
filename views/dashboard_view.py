"""Clean neon dashboard interface retained as the starting UI."""
from pathlib import Path
import logging
import sqlite3

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget, QMessageBox
import shutil
import json
from datetime import datetime
from views.sales_window import SalesWindow
from views.inventory_window import InventoryWindow
from views.customer_window import CustomerWindow
from views.expense_window import ExpenseWindow
from views.reports_window import ReportsWindow
from views.barcode_generator_dialog import BarcodeGeneratorDialog
from views.user_management_window import UserManagementWindow
from views.system_settings_window import SystemSettingsWindow
from views.db_config_window import DbConfigWindow
from views.messaging_window import MessagingWindow
from views.cashflow_window import CashflowWindow
from views.supplier_window import SupplierWindow
from views.backup_window import BackupWindow
from db_helper import DB_PATH
from utils.db_path_resolver import get_resource_path
from database.db_manager import get_shop_metadata
from utils.module_permissions import (
    DASHBOARD_LABEL_PERMISSIONS,
    ensure_user_permissions_schema,
    get_user_permissions,
    has_module_permission_in_database,
)

LOG = logging.getLogger(__name__)


class DashboardView(QWidget):
    def __init__(self, user_info: dict):
        super().__init__()
        self.setObjectName("LaunchDashboard")
        self.user_info = user_info or {"display_name": "Not signed in", "role": "Unknown"}
        self._module_permissions = frozenset()
        try:
            with sqlite3.connect(str(DB_PATH)) as connection:
                ensure_user_permissions_schema(connection)
                self._module_permissions = get_user_permissions(
                    connection, self.user_info.get("id")
                )
        except sqlite3.Error:
            LOG.exception("Could not load legacy dashboard permissions")
        self.branding = get_shop_metadata()
        self.setStyleSheet("""
            QWidget#LaunchDashboard { background:#F8FAFC; }
            QFrame#TopBar { border: none; background:#FFFFFF; }
            QLabel#Brand { color:#1E293B; font-size:38px; font-weight:900; letter-spacing:2px; }
            QLabel#Place { color:#1E3A8A; font-size:18px; letter-spacing:3px; }
            QPushButton#LaunchTile { background:#FFFFFF; border:2px solid #3B82F6; border-radius:17px; color:#1E3A8A; font-size:13px; font-weight:800; padding:9px; }
            QPushButton#LaunchTile:hover { border:2px solid #1D4ED8; background:#E0EDFF; }
            QPushButton#CloseSessionButton:hover { border:2px solid #1D4ED8; background:#E0EDFF; }
            QFrame#Stats { background:#EFF6FF; border:1px solid #2563EB; border-radius:18px; }
        """)
        root = QVBoxLayout(self); root.setContentsMargins(0, 0, 0, 0); root.setSpacing(0)
        top = QFrame(); top.setObjectName("TopBar"); top.setFixedHeight(155)
        top_layout = QVBoxLayout(top); top_layout.setSpacing(0)
        shop_name = str(self.branding.get("shop_name") or "Business Name").upper()
        city_name = str(self.branding.get("city") or "CITY").upper()
        brand = QLabel(shop_name); brand.setObjectName("Brand"); brand.setAlignment(Qt.AlignCenter)
        place = QLabel(city_name); place.setObjectName("Place"); place.setAlignment(Qt.AlignCenter)
        top_layout.addStretch(); top_layout.addWidget(brand); top_layout.addWidget(place); top_layout.addStretch(); root.addWidget(top)
        body = QHBoxLayout(); body.setContentsMargins(36,30,36,24); body.setSpacing(32)
        host = QWidget(); grid = QGridLayout(host); grid.setHorizontalSpacing(22); grid.setVerticalSpacing(21)
        modules = [("SALES COUNTER","sales.png"),("STOCK MANAGER","stock.png"),("PERFORMANCE\nREPORTS","reports.png"),("CUSTOMER LEDGER","customer.png"),("SUPPLIER KHATA", "customer.png"),("PRODUCT MASTER","product.png"),("EXPENSE TRACKER","expense.png"),("BARCODE GEN","barcode.png"),("CASH FLOW","cash.png"),("DATA BACKUP","backup.png"),("USER MANAGEMENT","user.png"),("SYSTEM SETTINGS","settings.png"),("DB CONFIG","db.png"),("MESSAGING","messaging.png"),("CLOSE SESSION","close.png")]
        self.module_buttons = {}
        self.sales_window = None
        self.inventory_window = None
        self.customer_window = None
        self.expense_window = None
        self.reports_window = None
        self.user_management_window = None
        self.system_settings_window = None
        self.db_config_window = None
        self.messaging_window = None
        self.cashflow_window = None
        self.supplier_window = None
        self.backup_window = None
        for number, (label, image) in enumerate(modules):
            tile = QPushButton(label); tile.setObjectName("LaunchTile"); tile.setMinimumSize(132,132); tile.setIcon(QIcon(str(get_resource_path(f"assets/{image}")))); tile.setIconSize(QSize(76,76)); grid.addWidget(tile, number // 5, number % 5)
            self.module_buttons[label] = tile
            if label == "SALES COUNTER":
                tile.clicked.connect(self.open_sales_counter)
            elif label == "STOCK MANAGER":
                tile.clicked.connect(self.open_inventory_manager)
            elif label == "CUSTOMER LEDGER":
                tile.clicked.connect(self.open_customer_accounts)
            elif label == "EXPENSE TRACKER":
                tile.clicked.connect(self.open_expense_tracker)
            elif label == "PERFORMANCE\nREPORTS":
                tile.clicked.connect(self.open_reports_window)
            elif label == "DATA BACKUP":
                tile.clicked.connect(self.open_backup_window)
            elif label == "BARCODE GEN":
                tile.clicked.connect(self.open_barcode_generator)
            elif label == "USER MANAGEMENT":
                tile.clicked.connect(self.open_user_management)
            elif label == "SYSTEM SETTINGS":
                tile.clicked.connect(self.open_system_settings)
            elif label == "DB CONFIG":
                tile.clicked.connect(self.open_db_config)
            elif label == "MESSAGING":
                tile.clicked.connect(self.open_messaging)
            elif label == "CASH FLOW":
                tile.clicked.connect(self.open_cashflow_window)
            elif label == "SUPPLIER KHATA":
                tile.clicked.connect(self.open_supplier_window)
            elif label == "CLOSE SESSION":
                tile.setText("") # Clear the button's standard text
                tile.setObjectName("CloseSessionButton")
                tile.clicked.connect(self._handle_close_session_flow)
        body.addWidget(host, 4)
        self.stats_panel = QFrame(); self.stats_panel.setObjectName("Stats"); self.stats_panel.setMinimumWidth(265); box = QVBoxLayout(self.stats_panel); box.setContentsMargins(20,18,20,18); box.setSpacing(18)
        for title, value in (("STATISTICS", ""),("Cash In Hand", "Rs 0"),("Today's Sales", "Rs 0"),("Active Stock Alert", "0 Items"),("Cloud Sync Status", "Not configured")):
            label = QLabel(title if not value else f"{title}\n{value}"); label.setStyleSheet("color:#fff; font-size:20px; font-weight:800;" if not value else "color:#f4eef8; font-size:14px;"); box.addWidget(label)
        box.addStretch(); body.addWidget(self.stats_panel, 1); root.addLayout(body, 1)
        
        self.login_status = QLabel()
        self.login_status.setStyleSheet("color:#2563EB; font-weight:700; padding:5px;")
        root.addWidget(self.login_status)
        self.apply_role()

    def apply_role(self) -> None:
        """Show only modules granted to the authenticated user."""
        display_name = self.user_info.get("display_name", "Unknown")
        role = self.user_info.get("role", "Unknown")
        
        self.login_status.setText(f"Logged in as: {role} ({display_name})")
        for label, button in self.module_buttons.items():
            permission_key = DASHBOARD_LABEL_PERMISSIONS.get(label)
            permitted = bool(
                permission_key
                and permission_key in self._module_permissions
            )
            button.setVisible(permitted)
            button.setEnabled(permitted)
        self.stats_panel.setVisible(
            "cash_flow" in self._module_permissions
            or "performance_reports" in self._module_permissions
        )

    def _authorize_module(self, permission_key: str) -> bool:
        try:
            allowed = has_module_permission_in_database(
                DB_PATH,
                self.user_info.get("id"),
                permission_key,
            )
        except sqlite3.Error:
            LOG.exception("Could not verify access to module %s", permission_key)
            allowed = False
        if not allowed:
            QMessageBox.warning(
                self,
                "Access Denied",
                "Your account does not have permission to open this module.",
            )
        return allowed

    def open_sales_counter(self):
        """Open (or bring forward) the working sales/billing counter."""
        if not self._authorize_module("sales_counter"):
            return
        if self.sales_window is None:
            self.sales_window = SalesWindow(user_info=self.user_info)
            self.sales_window.destroyed.connect(lambda: setattr(self, "sales_window", None))
        self.sales_window.showMaximized()
        self.sales_window.raise_()
        self.sales_window.activateWindow()

    def open_inventory_manager(self):
        """Open (or bring forward) the stock manager in the existing Qt app."""
        if not self._authorize_module("stock_manager"):
            return
        if self.inventory_window is None:
            self.inventory_window = InventoryWindow()
            self.inventory_window.destroyed.connect(
                lambda: setattr(self, "inventory_window", None)
            )
        self.inventory_window.showMaximized()
        self.inventory_window.raise_()
        self.inventory_window.activateWindow()

    def open_customer_accounts(self):
        """Open the customer directory and advanced ledger module."""
        if not self._authorize_module("customer_ledger"):
            return
        if self.customer_window is None:
            self.customer_window = CustomerWindow()
            self.customer_window.destroyed.connect(
                lambda: setattr(self, "customer_window", None)
            )
        self.customer_window.showMaximized()
        self.customer_window.raise_()
        self.customer_window.activateWindow()

    def open_expense_tracker(self):
        """Open the expense tracking and daily cash register module."""
        if not self._authorize_module("expense_tracker"):
            return
        if self.expense_window is None:
            self.expense_window = ExpenseWindow()
            self.expense_window.destroyed.connect(
                lambda: setattr(self, "expense_window", None)
            )
        self.expense_window.show()
        self.expense_window.raise_()
        self.expense_window.activateWindow()

    def open_reports_window(self):
        """Open the reports, analytics, and backup module."""
        if not self._authorize_module("performance_reports"):
            return
        if self.reports_window is None:
            self.reports_window = ReportsWindow()
            self.reports_window.destroyed.connect(
                lambda: setattr(self, "reports_window", None)
            )
        self.reports_window.set_active_tab("Reports & Analytics")
        self.reports_window.show()
        self.reports_window.raise_()
        self.reports_window.activateWindow()

    def open_barcode_generator(self):
        """Open the custom barcode generator dialog."""
        if not self._authorize_module("barcode_generator"):
            return
        barcode_dialog = BarcodeGeneratorDialog(self)
        barcode_dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        barcode_dialog.show()
        barcode_dialog.raise_()
        barcode_dialog.activateWindow()
        
    def open_backup_window(self):
        """Open the dedicated backup and restore window."""
        if not self._authorize_module("backup"):
            return
        if self.backup_window is None:
            self.backup_window = BackupWindow(parent=self)
            self.backup_window.destroyed.connect(
                lambda: setattr(self, "backup_window", None)
            )
        self.backup_window.show()
        self.backup_window.raise_()
        self.backup_window.activateWindow()

    def open_user_management(self):
        """Open the user management module."""
        if not self._authorize_module("user_management"):
            return
        if self.user_management_window is None:
            self.user_management_window = UserManagementWindow(user_info=self.user_info)
            self.user_management_window.destroyed.connect(
                lambda: setattr(self, "user_management_window", None)
            )
        self.user_management_window.show()
        self.user_management_window.raise_()
        self.user_management_window.activateWindow()

    def open_system_settings(self):
        """Open the system settings module."""
        if not self._authorize_module("system_settings"):
            return
        if self.system_settings_window is None:
            self.system_settings_window = SystemSettingsWindow()
            self.system_settings_window.settings_saved.connect(
                self._refresh_sales_preferences
            )
            self.system_settings_window.voice_item_add_toggled.connect(
                self._set_sales_voice_item_add_enabled
            )
            self.system_settings_window.destroyed.connect(
                lambda: setattr(self, "system_settings_window", None)
            )
            self.system_settings_window.destroyed.connect(
                lambda *_args: self._refresh_sales_preferences()
            )
        self.system_settings_window.show()
        self.system_settings_window.raise_()
        self.system_settings_window.activateWindow()

    def _set_sales_voice_item_add_enabled(self, enabled: bool) -> None:
        if self.sales_window is not None:
            self.sales_window.set_voice_item_add_enabled(enabled)

    def _refresh_sales_preferences(self) -> None:
        if self.sales_window is not None:
            self.sales_window.refresh_runtime_settings()

    def open_db_config(self):
        """Open the database configuration module."""
        if not self._authorize_module("db_config"):
            return
        if self.db_config_window is None:
            self.db_config_window = DbConfigWindow()
            self.db_config_window.destroyed.connect(
                lambda: setattr(self, "db_config_window", None)
            )
        self.db_config_window.show()
        self.db_config_window.raise_()
        self.db_config_window.activateWindow()

    def open_messaging(self):
        """Open the messaging and WhatsApp module."""
        if not self._authorize_module("messaging"):
            return
        if self.messaging_window is None:
            self.messaging_window = MessagingWindow()
            self.messaging_window.destroyed.connect(
                lambda: setattr(self, "messaging_window", None)
            )
        self.messaging_window.show()
        self.messaging_window.raise_()
        self.messaging_window.activateWindow()

    def open_cashflow_window(self):
        """Open the cashflow and session management module."""
        if not self._authorize_module("cash_flow"):
            return None
        return self._show_cashflow_window()

    def _show_cashflow_window(self):
        if self.cashflow_window is None:
            user_name = self.user_info.get("display_name", "Unknown")
            self.cashflow_window = CashflowWindow(user_name=user_name)
            self.cashflow_window.destroyed.connect(
                lambda: setattr(self, "cashflow_window", None)
            )
        self.cashflow_window.show()
        self.cashflow_window.raise_()
        self.cashflow_window.activateWindow()
        return self.cashflow_window

    def _handle_close_session_flow(self):
        """
        Manages the simplified process of closing a session. It opens the
        cashflow window and, upon its closure, backs up and exits.
        """
        if not self._authorize_module("close_session"):
            return
        cashflow_win = self._show_cashflow_window()
        
        # When the cashflow window is closed, immediately back up and exit.
        def on_cashflow_closed():
            self._perform_auto_backup()
            QApplication.instance().quit()
            
        cashflow_win.destroyed.connect(on_cashflow_closed)
            
    def _perform_auto_backup(self):
        """Silently creates a timestamped backup of the database before exit."""
        db_file = DB_PATH
        config_file = Path(__file__).resolve().parent.parent / "config.json"
        
        backup_dir = db_file.parent / "backups" # Default
        if config_file.exists():
            try:
                with open(config_file, 'r', encoding='utf-8') as f:
                    config = json.load(f)
                backup_dir = Path(config.get("backup_path", backup_dir))
            except (json.JSONDecodeError, IOError):
                pass # Use default path if config is invalid

        backup_dir.mkdir(exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_filepath = backup_dir / f"AutoBackup_OnExit_{timestamp}.db"

        try:
            shutil.copy(db_file, backup_filepath)
            print(f"Auto-backup successful: {backup_filepath}") # Log to console
        except Exception as e:
            print(f"Auto-backup failed: {e}") # Log to console

    def open_supplier_window(self):
        """Open the supplier accounts and ledger module."""
        if not self._authorize_module("supplier_khata"):
            return
        if self.supplier_window is None:
            self.supplier_window = SupplierWindow()
            self.supplier_window.destroyed.connect(
                lambda: setattr(self, "supplier_window", None)
            )
        self.supplier_window.show()
        self.supplier_window.raise_()
        self.supplier_window.activateWindow()
