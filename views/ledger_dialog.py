"""Unified Ledger Dialog combining Customer and Supplier Ledgers in tabs."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QVBoxLayout, QTabWidget, QWidget

from db_helper import DB_PATH
from utils.db_path_resolver import get_resource_path
from views.customer_window import CustomerWindow
from views.supplier_window import SupplierWindow


class LedgerDialog(QDialog):
    """A tabbed dialog combining Customer and Supplier Ledgers."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ledger Management")
        self.setMinimumSize(1400, 800)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowState(Qt.WindowState.WindowMaximized)

        # Create layout
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Create tab widget
        self.tab_widget = QTabWidget()
        self.tab_widget.setStyleSheet("""
            QTabWidget::pane { border: 1px solid #E2E8F0; }
            QTabBar::tab { background: #F8FAFC; color: #475569; border: 1px solid #E2E8F0; padding: 10px 16px; }
            QTabBar::tab:selected { background: #FFFFFF; color: #2563EB; font-weight: 800; }
        """)

        # Create Customer Ledger tab (embed CustomerWindow UI without wrapping in a separate window)
        self.customer_ledger = CustomerWindow(database=DB_PATH, parent=self)
        self.tab_widget.addTab(self.customer_ledger, "Customer Ledger")

        # Create Supplier Ledger tab (embed SupplierWindow UI)
        self.supplier_ledger = SupplierWindow(parent=self)
        self.tab_widget.addTab(self.supplier_ledger, "Supplier Ledger")

        layout.addWidget(self.tab_widget)
        self.setLayout(layout)

    def apply_assistant_action(self, action: dict) -> None:
        if action.get("action") != "search_customer":
            return
        target = str(action.get("target", "") or "").strip()
        if not target:
            return
        self.tab_widget.setCurrentWidget(self.customer_ledger)
        self.customer_ledger.search_input.setText(target)
        self.customer_ledger.search_input.setFocus()

    def closeEvent(self, event):
        """Close both embedded windows when the dialog closes."""
        if hasattr(self, "customer_ledger") and self.customer_ledger:
            try:
                if hasattr(self.customer_ledger, "connection"):
                    conn = self.customer_ledger.connection
                    if conn and isinstance(conn, sqlite3.Connection):
                        try:
                            conn.close()
                        except sqlite3.Error:
                            pass
            except Exception:
                pass

        if hasattr(self, "supplier_ledger") and self.supplier_ledger:
            try:
                self.supplier_ledger.close()
            except Exception:
                pass

        super().closeEvent(event)
        self.deleteLater()
