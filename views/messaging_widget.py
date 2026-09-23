"""
WhatsApp Messaging Hub and Silent Background Dispatch Engine.
Provides a 2-tab interface for bulk khata reminders and direct messaging.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QSize, Signal, QThread
from PySide6.QtGui import QFont, QIcon, QColor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTabWidget, QLabel, QPushButton,
    QCheckBox, QTableWidget, QTableWidgetItem, QTextEdit, QLineEdit,
    QProgressBar, QTextBrowser, QMessageBox, QHeaderView, QAbstractItemView,
    QFormLayout, QGroupBox, QFrame, QSplitter, QRadioButton
)

from utils.db_path_resolver import get_resource_path
from services.whatsapp_service import WhatsAppDispatchWorker, WhatsAppSessionManager, format_pakistan_phone
from database.db_manager import DatabaseManager, get_shop_metadata


class WhatsAppSessionWorker(QThread):
    """Run session actions outside the UI thread; QR login can take minutes."""

    completed = Signal(bool, str)

    def __init__(self, manager: WhatsAppSessionManager, action: str):
        super().__init__()
        self.manager = manager
        self.action = action

    def run(self):
        try:
            if self.action == "login":
                result = self.manager.login_with_qr()
            elif self.action == "logout":
                result = self.manager.logout()
            else:
                result = self.manager.check_status()
            self.completed.emit(*result)
        except Exception as exc:
            self.completed.emit(False, str(exc))


class MessagingWidget(QWidget):
    """Main WhatsApp Messaging Hub with bulk khata reminders and direct messaging."""
    back_requested = Signal()

    def __init__(self, db: sqlite3.Connection | None = None, parent=None):
        super().__init__(parent)
        self.db = db
        if self.db is not None:
            DatabaseManager(self.db).ensure_customer_balance_columns()
        self.setWindowTitle("📱 WhatsApp Messaging Hub")
        self.setWindowIcon(QIcon(str(get_resource_path("assets/messaging.png"))))
        self.resize(1000, 700)

        # === Force Opaque Solid Background ===
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAutoFillBackground(True)
        self.setStyleSheet("""
            MessagingWidget {
                background-color: #F8FAFC;
                color: #0F172A;
            }
        """)

        self.dispatch_worker = None
        self.dispatch_thread = None
        self.session_manager = WhatsAppSessionManager()
        self.session_worker = None

        self._init_ui()
        self._load_customers()
        self._apply_stylesheet()

    def _init_ui(self):
        """Initialize the tabbed messaging interface."""
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # === TOP HEADER BAR ===
        header_frame = QFrame()
        header_frame.setStyleSheet("""
            QFrame {
                background-color: #FFFFFF;
                border-bottom: 2px solid #00D2FF;
            }
        """)
        header_frame.setFixedHeight(60)
        header_layout = QHBoxLayout(header_frame)
        header_layout.setContentsMargins(16, 8, 16, 8)
        header_layout.setSpacing(12)

        self.back_button = QPushButton("⬅ Back to Dashboard")
        self.back_button.setFixedWidth(160)
        self.back_button.setFixedHeight(44)
        self.back_button.setStyleSheet("""
            QPushButton {
                background-color: #3B82F6;
                color: #FFFFFF;
                font-weight: 700;
                border: none;
                border-radius: 6px;
                padding: 8px 12px;
                font-size: 11px;
            }
            QPushButton:hover { background-color: #2563EB; }
            QPushButton:pressed { background-color: #1D4ED8; }
        """)
        self.back_button.clicked.connect(self._on_back_clicked)
        header_layout.addWidget(self.back_button)

        title_label = QLabel("📱 WhatsApp Messaging & Khata Reminders")
        title_label.setStyleSheet("""
            QLabel {
                color: #0F172A;
                font-weight: 700;
                font-size: 14px;
                background-color: transparent;
                border: none;
            }
        """)
        header_layout.addWidget(title_label)
        header_layout.addStretch()

        main_layout.addWidget(header_frame)

        # === CONTENT AREA ===
        content_frame = QFrame()
        content_frame.setStyleSheet("""
            QFrame {
                background-color: #F8FAFC;
                border: none;
            }
        """)
        content_layout = QVBoxLayout(content_frame)
        content_layout.setContentsMargins(16, 16, 16, 16)
        content_layout.setSpacing(12)

        # === TAB WIDGET ===
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet("""
            QTabWidget {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 6px;
            }
            QTabBar {
                background-color: #F1F5F9;
            }
            QTabBar::tab {
                padding: 8px 16px;
                font-weight: 600;
                background-color: #E2E8F0;
                color: #475569;
                border: none;
                margin-right: 2px;
            }
            QTabBar::tab:selected {
                background-color: #00D2FF;
                color: #FFFFFF;
            }
            QTabBar::tab:hover:!selected {
                background-color: #CBD5E1;
            }
            QTabWidget::pane {
                border: none;
                background-color: #FFFFFF;
            }
        """)

        # Tab 1: Bulk Khata Reminders
        tab1 = self._build_bulk_khata_tab()
        self.tabs.addTab(tab1, "📋 Bulk Khata Reminders & Statements")

        # Tab 2: Direct Message
        tab2 = self._build_direct_message_tab()
        self.tabs.addTab(tab2, "💬 Single Direct Message")

        tab3 = self._build_whatsapp_session_tab()
        self.tabs.addTab(tab3, "🔐 WhatsApp Web Login / Session")

        content_layout.addWidget(self.tabs)

        # === STATUS LOG CONSOLE ===
        console_label = QLabel("📊 Real-Time Dispatch Log")
        console_label.setStyleSheet("font-weight: 700; font-size: 12px; color: #0F172A;")
        content_layout.addWidget(console_label)

        self.log_console = QTextBrowser()
        self.log_console.setMaximumHeight(120)
        self.log_console.setFont(QFont("Courier New", 9))
        self.log_console.setStyleSheet("""
            QTextBrowser {
                background-color: #1E293B;
                color: #00FF00;
                border: 2px solid #334155;
                border-radius: 4px;
                padding: 8px;
            }
        """)
        content_layout.addWidget(self.log_console)

        main_layout.addWidget(content_frame, 1)

    def _build_whatsapp_session_tab(self) -> QWidget:
        """Build persistent WhatsApp Web login/session controls."""
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(28, 28, 28, 28)
        layout.setSpacing(18)

        heading = QLabel("WhatsApp Web Session")
        heading.setStyleSheet("font-size:18px; font-weight:700; color:#0F172A;")
        layout.addWidget(heading)
        description = QLabel(
            "Link WhatsApp once by scanning its QR code. Future messages use the "
            "saved local session silently in the background."
        )
        description.setWordWrap(True)
        description.setStyleSheet("color:#475569; font-size:12px;")
        layout.addWidget(description)

        self.session_status_badge = QLabel("🔴 Not Logged In")
        self.session_status_badge.setStyleSheet(
            "background:#FEE2E2; color:#991B1B; border-radius:8px; padding:12px; font-weight:700; font-size:14px;"
        )
        layout.addWidget(self.session_status_badge)

        self.link_session_button = QPushButton("📲 Scan QR Code / Link Device")
        self.check_session_button = QPushButton("🔄 Check Status")
        self.logout_session_button = QPushButton("🚪 Disconnect / Logout")
        for button in (self.link_session_button, self.check_session_button, self.logout_session_button):
            button.setMinimumHeight(44)
        self.link_session_button.setStyleSheet("background:#16A34A; color:white; font-weight:700; border:0; border-radius:6px;")
        self.check_session_button.setStyleSheet("background:#2563EB; color:white; font-weight:700; border:0; border-radius:6px;")
        self.logout_session_button.setStyleSheet("background:#DC2626; color:white; font-weight:700; border:0; border-radius:6px;")
        self.link_session_button.clicked.connect(lambda: self._run_session_action("login"))
        self.check_session_button.clicked.connect(lambda: self._run_session_action("status"))
        self.logout_session_button.clicked.connect(lambda: self._run_session_action("logout"))
        layout.addWidget(self.link_session_button)
        layout.addWidget(self.check_session_button)
        layout.addWidget(self.logout_session_button)
        layout.addStretch()

        return container

    def _run_session_action(self, action: str) -> None:
        # SAFE THREAD RUNNING CHECK: Protect against RuntimeError if C++ object already deleted
        worker_is_running = False
        if self.session_worker is not None:
            try:
                worker_is_running = self.session_worker.isRunning()
            except RuntimeError:
                # C++ object has been deleted by deleteLater(), clean up the reference
                self.session_worker = None
        
        if worker_is_running:
            QMessageBox.information(self, "WhatsApp Session", "A session action is already running.")
            return
        if action == "logout":
            answer = QMessageBox.question(self, "Disconnect WhatsApp", "Remove this PC's saved WhatsApp session?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.link_session_button.setEnabled(False)
        self.check_session_button.setEnabled(False)
        self.logout_session_button.setEnabled(False)
        self.session_status_badge.setText("Checking WhatsApp session...")
        self.session_worker = WhatsAppSessionWorker(self.session_manager, action)
        self.session_worker.completed.connect(self._on_session_action_completed)
        # CLEANUP HOOK: Reset worker reference when thread finishes to prevent stale references
        self.session_worker.finished.connect(lambda: self._cleanup_session_worker())
        self.session_worker.finished.connect(self.session_worker.deleteLater)
        self.session_worker.start()

    def _on_session_action_completed(self, active: bool, message: str) -> None:
        self.link_session_button.setEnabled(True)
        self.check_session_button.setEnabled(True)
        self.logout_session_button.setEnabled(True)
        if active:
            self.session_status_badge.setText("🟢 Active Session")
            self.session_status_badge.setStyleSheet("background:#DCFCE7; color:#166534; border-radius:8px; padding:12px; font-weight:700; font-size:14px;")
        else:
            self.session_status_badge.setText("🔴 Not Logged In")
            self.session_status_badge.setStyleSheet("background:#FEE2E2; color:#991B1B; border-radius:8px; padding:12px; font-weight:700; font-size:14px;")
        self._log(message)

    def _cleanup_session_worker(self) -> None:
        """Cleanup handler called when session_worker thread finishes.
        
        Resets the worker reference to None to prevent accessing a deleted C++ object
        on subsequent calls to _run_session_action().
        """
        try:
            self.session_worker = None
        except Exception:
            pass

    def _build_bulk_khata_tab(self) -> QWidget:
        """Build Tab 1: Bulk Khata Reminders & Statements."""
        container = QWidget()
        container.setStyleSheet("""
            QWidget {
                background-color: #FFFFFF;
            }
        """)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)

        # --- Top Control Bar ---
        top_bar_frame = QFrame()
        top_bar_frame.setStyleSheet("""
            QFrame {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 4px;
            }
        """)
        top_bar = QHBoxLayout(top_bar_frame)
        top_bar.setContentsMargins(8, 6, 8, 6)
        top_bar.setSpacing(8)

        self.select_all_checkbox = QCheckBox("Select All")
        self.select_all_checkbox.setStyleSheet("""
            QCheckBox {
                background-color: transparent;
                color: #0F172A;
                font-weight: 600;
            }
        """)
        self.select_all_checkbox.stateChanged.connect(self._on_select_all_toggled)
        top_bar.addWidget(self.select_all_checkbox)

        self.customer_filter_balanced = QRadioButton("Sirf Udhar/Khata wale (Balance > 0)")
        self.customer_filter_balanced.setChecked(True)
        self.customer_filter_balanced.toggled.connect(self._load_customers)
        top_bar.addWidget(self.customer_filter_balanced)

        self.customer_filter_all = QRadioButton("Tamam Customers (All)")
        self.customer_filter_all.toggled.connect(self._load_customers)
        top_bar.addWidget(self.customer_filter_all)

        refresh_btn = QPushButton("🔄 Refresh List")
        refresh_btn.setFixedWidth(140)
        refresh_btn.setFixedHeight(36)
        refresh_btn.setStyleSheet("""
            QPushButton {
                background-color: #06B6D4;
                color: #FFFFFF;
                font-weight: 600;
                border: none;
                border-radius: 4px;
                padding: 6px;
            }
            QPushButton:hover { background-color: #0891B2; }
        """)
        refresh_btn.clicked.connect(self._load_customers)
        top_bar.addWidget(refresh_btn)

        top_bar.addStretch()

        self.customer_count_badge = QLabel("0 Customers")
        self.customer_count_badge.setStyleSheet("""
            background: #06B6D4; color: #FFFFFF; padding: 4px 12px;
            border-radius: 12px; font-weight: 700; font-size: 11px;
        """)
        top_bar.addWidget(self.customer_count_badge)

        self.total_balance_badge = QLabel("Rs. 0.00")
        self.total_balance_badge.setStyleSheet("""
            background: #EC4899; color: #FFFFFF; padding: 4px 12px;
            border-radius: 12px; font-weight: 700; font-size: 11px;
        """)
        top_bar.addWidget(self.total_balance_badge)

        layout.addWidget(top_bar_frame)

        # --- Customer Table ---
        self.khata_table = QTableWidget()
        self.khata_table.setColumnCount(5)
        self.khata_table.setHorizontalHeaderLabels([
            "✓", "Customer Name", "Phone Number", "Khata Balance", "Status"
        ])
        self.khata_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.khata_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.khata_table.setAlternatingRowColors(True)
        self.khata_table.setStyleSheet("""
            QTableWidget {
                background-color: #FFFFFF;
                gridline-color: #E2E8F0;
                border: 1px solid #E2E8F0;
                border-radius: 4px;
            }
            QTableWidget::item:selected { background-color: #E0F2FE; }
            QHeaderView::section { background-color: #F1F5F9; padding: 6px; font-weight: 700; }
        """)
        layout.addWidget(self.khata_table)

        # --- Message Template Box ---
        template_group = QGroupBox("📝 Message Template")
        template_group.setStyleSheet("""
            QGroupBox {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 6px;
                font-weight: 700;
                padding-top: 12px;
                color: #0F172A;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 3px 0 3px;
            }
        """)
        template_layout = QVBoxLayout(template_group)
        template_layout.setContentsMargins(12, 8, 12, 12)

        shop_name = str(get_shop_metadata().get("shop_name") or "Business Name")
        self.template_edit = QTextEdit()
        self.template_edit.setPlaceholderText(
            f"Assalam-o-Alaikum {{name}}, {shop_name} ki taraf se aapka baqaya jaat balance "
            "Rs. {balance} hai. Barah-e-karam jald ada karein. Shukriya!"
        )
        self.template_edit.setText(
            f"Assalam-o-Alaikum {{name}}, {shop_name} ki taraf se aapka baqaya jaat balance "
            "Rs. {balance} hai. Barah-e-karam jald ada karein. Shukriya!"
        )
        self.template_edit.setMaximumHeight(80)
        self.template_edit.setStyleSheet("""
            QTextEdit {
                background-color: #FFFFFF;
                border: 1px solid #CBD5E1;
                border-radius: 4px;
                padding: 8px;
                color: #0F172A;
            }
            QTextEdit:focus {
                border: 2px solid #06B6D4;
                background-color: #ECFEFF;
            }
        """)
        template_layout.addWidget(self.template_edit)

        template_note = QLabel("💡 Variables: {name}, {balance}")
        template_note.setStyleSheet("font-size: 10px; color: #64748B; background-color: transparent;")
        template_layout.addWidget(template_note)

        layout.addWidget(template_group)

        # --- Bottom Send Bar ---
        bottom_bar_frame = QFrame()
        bottom_bar_frame.setStyleSheet("""
            QFrame {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 4px;
            }
        """)
        bottom_bar = QHBoxLayout(bottom_bar_frame)
        bottom_bar.setContentsMargins(12, 12, 12, 12)
        bottom_bar.setSpacing(12)

        self.send_bulk_btn = QPushButton("🚀 Send WhatsApp Statements (Silent Background)")
        self.send_bulk_btn.setMinimumHeight(42)
        self.send_bulk_btn.setStyleSheet("""
            QPushButton {
                background-color: #10B981; color: #FFFFFF; font-weight: 700;
                border: none; border-radius: 6px; padding: 10px;
            }
            QPushButton:hover { background-color: #059669; }
            QPushButton:pressed { background-color: #047857; }
        """)
        self.send_bulk_btn.clicked.connect(self._send_bulk_khata)
        bottom_bar.addWidget(self.send_bulk_btn)

        self.progress_bar = QProgressBar()
        self.progress_bar.setMaximumWidth(250)
        self.progress_bar.setStyleSheet("""
            QProgressBar {
                background-color: #E2E8F0; border: 1px solid #CBD5E1; border-radius: 4px;
            }
            QProgressBar::chunk { background-color: #06B6D4; }
        """)
        bottom_bar.addWidget(self.progress_bar)

        self.status_label = QLabel("Ready")
        self.status_label.setStyleSheet("color: #475569; font-weight: 600; background-color: transparent;")
        bottom_bar.addWidget(self.status_label)

        layout.addWidget(bottom_bar_frame)

        return container

    def _build_direct_message_tab(self) -> QWidget:
        """Build Tab 2: Single Direct Message."""
        container = QWidget()
        container.setStyleSheet("""
            QWidget {
                background-color: #FFFFFF;
            }
        """)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)

        # --- Phone Number Input ---
        phone_group = QGroupBox("📞 Recipient Phone Number")
        phone_group.setStyleSheet("""
            QGroupBox {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 6px;
                font-weight: 700;
                padding-top: 12px;
                color: #0F172A;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 3px 0 3px;
            }
        """)
        phone_layout = QFormLayout(phone_group)
        phone_layout.setContentsMargins(12, 8, 12, 12)

        self.direct_phone_input = QLineEdit()
        self.direct_phone_input.setPlaceholderText("+923001234567 or 03001234567")
        self.direct_phone_input.setStyleSheet("""
            QLineEdit {
                background-color: #FFFFFF;
                border: 1px solid #CBD5E1;
                border-radius: 4px;
                padding: 8px;
                color: #0F172A;
            }
            QLineEdit:focus {
                border: 2px solid #06B6D4;
                background-color: #ECFEFF;
            }
        """)
        phone_layout.addRow("Mobile Number:", self.direct_phone_input)

        layout.addWidget(phone_group)

        # --- Message Box ---
        msg_group = QGroupBox("💬 Custom Message")
        msg_group.setStyleSheet("""
            QGroupBox {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 6px;
                font-weight: 700;
                padding-top: 12px;
                color: #0F172A;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 3px 0 3px;
            }
        """)
        msg_layout = QVBoxLayout(msg_group)
        msg_layout.setContentsMargins(12, 8, 12, 12)

        self.direct_message_edit = QTextEdit()
        self.direct_message_edit.setPlaceholderText("Type your custom WhatsApp message here...")
        self.direct_message_edit.setStyleSheet("""
            QTextEdit {
                background-color: #FFFFFF;
                border: 1px solid #CBD5E1;
                border-radius: 4px;
                padding: 8px;
                color: #0F172A;
            }
            QTextEdit:focus {
                border: 2px solid #06B6D4;
                background-color: #ECFEFF;
            }
        """)
        msg_layout.addWidget(self.direct_message_edit)

        layout.addWidget(msg_group)

        # --- Send Button ---
        bottom_bar_frame = QFrame()
        bottom_bar_frame.setStyleSheet("""
            QFrame {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 4px;
            }
        """)
        bottom_bar = QHBoxLayout(bottom_bar_frame)
        bottom_bar.setContentsMargins(12, 12, 12, 12)
        bottom_bar.setSpacing(12)
        bottom_bar.addStretch()

        self.send_direct_btn = QPushButton("📤 Send Now")
        self.send_direct_btn.setMinimumHeight(42)
        self.send_direct_btn.setFixedWidth(200)
        self.send_direct_btn.setStyleSheet("""
            QPushButton {
                background-color: #3B82F6; color: #FFFFFF; font-weight: 700;
                border: none; border-radius: 6px; padding: 10px;
            }
            QPushButton:hover { background-color: #2563EB; }
            QPushButton:pressed { background-color: #1D4ED8; }
        """)
        self.send_direct_btn.clicked.connect(self._send_direct_message)
        bottom_bar.addWidget(self.send_direct_btn)

        layout.addWidget(bottom_bar_frame)
        layout.addStretch()

        return container

    def _on_back_clicked(self):
        """Handle back button click."""
        self.back_requested.emit()

    def get_customers_for_messaging(self, only_credit_customers: bool = True) -> list[dict[str, Any]]:
        """Return customer rows for bulk messaging without any hardcoded LIMIT."""
        if self.db is None:
            return []

        query = (
            """
            SELECT c.id, c.name, c.phone,
                   COALESCE(c.opening_balance, 0) + COALESCE(SUM(l.debit), 0) - COALESCE(SUM(l.credit), 0) AS balance
            FROM customers c
            LEFT JOIN customer_ledger l ON l.customer_id = c.id
            WHERE c.phone IS NOT NULL AND TRIM(c.phone) != ''
            GROUP BY c.id, c.name, c.phone, c.opening_balance
            """
        )
        params: list[Any] = []

        if only_credit_customers:
            query += " HAVING balance > 0"

        query += " ORDER BY balance DESC, c.name ASC"

        rows = self.db.execute(query, params).fetchall()
        customers: list[dict[str, Any]] = []
        for customer_id, name, phone, balance in rows:
            customers.append({
                "id": customer_id,
                "name": str(name or "").strip(),
                "phone": str(phone or "").strip(),
                "balance": float(balance or 0.0),
            })
        return customers

    def _load_customers(self):
        """Load customers into the bulk reminder table with optional debt-only filtering."""
        if self.db is None:
            return

        only_credit_customers = self.customer_filter_balanced.isChecked()
        customers = self.get_customers_for_messaging(only_credit_customers)

        self.khata_table.setRowCount(0)
        self.khata_table.setRowCount(len(customers))

        total_khata = 0.0
        for row_idx, customer in enumerate(customers):
            customer_id = customer["id"]
            name = customer["name"]
            phone = customer["phone"]
            balance = customer["balance"]
            total_khata += balance

            checkbox = QCheckBox()
            cell_widget = QWidget()
            cell_layout = QHBoxLayout(cell_widget)
            cell_layout.setContentsMargins(0, 0, 0, 0)
            cell_layout.addWidget(checkbox, alignment=Qt.AlignCenter)
            self.khata_table.setCellWidget(row_idx, 0, cell_widget)

            name_item = QTableWidgetItem(str(name or ""))
            name_item.setData(Qt.UserRole, customer_id)
            self.khata_table.setItem(row_idx, 1, name_item)

            phone_item = QTableWidgetItem(str(phone or ""))
            self.khata_table.setItem(row_idx, 2, phone_item)

            balance_item = QTableWidgetItem(f"Rs. {balance:,.2f}")
            balance_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.khata_table.setItem(row_idx, 3, balance_item)

            status = "Outstanding" if balance > 0 else "Current"
            status_item = QTableWidgetItem(status)
            status_item.setTextAlignment(Qt.AlignCenter)
            self.khata_table.setItem(row_idx, 4, status_item)

        self.customer_count_badge.setText(f"Total Customers: {len(customers)}")
        self.total_balance_badge.setText(f"Rs. {total_khata:,.2f}")

    def _on_select_all_toggled(self):
        """Toggle all customer checkboxes."""
        is_checked = self.select_all_checkbox.isChecked()
        for row_idx in range(self.khata_table.rowCount()):
            checkbox = self.khata_table.cellWidget(row_idx, 0).findChild(QCheckBox)
            if checkbox:
                checkbox.setChecked(is_checked)

    def _send_bulk_khata(self):
        """Send khata reminders to all selected customers in the background."""
        checked_rows = 0
        skipped_missing_phone = 0
        skipped_invalid_phone = 0
        targets = []

        for row_idx in range(self.khata_table.rowCount()):
            checkbox = self.khata_table.cellWidget(row_idx, 0).findChild(QCheckBox)
            if checkbox is None:
                continue

            is_checked = checkbox.checkState() == Qt.CheckState.Checked
            if not is_checked:
                continue

            checked_rows += 1

            name_item = self.khata_table.item(row_idx, 1)
            phone_item = self.khata_table.item(row_idx, 2)
            balance_item = self.khata_table.item(row_idx, 3)

            name = name_item.text().strip() if name_item is not None else "Customer"
            phone = phone_item.text().strip() if phone_item is not None else ""
            balance_text = balance_item.text() if balance_item is not None else ""

            try:
                balance = float(balance_text.replace("Rs. ", "").replace(",", "").replace(" ", "")) if balance_text else 0.0
            except (TypeError, ValueError):
                balance = 0.0

            normalized_phone = format_pakistan_phone(phone)
            if not normalized_phone:
                raw_phone = str(phone).strip()
                if not raw_phone or raw_phone.lower() == "n/a":
                    skipped_missing_phone += 1
                else:
                    skipped_invalid_phone += 1
                self._log(
                    f"⚠️ Row {row_idx + 1} skipped for {name}: invalid phone '{phone}'"
                )
                continue

            targets.append({"name": name, "phone": normalized_phone, "balance": balance})

        if not targets:
            QMessageBox.warning(
                self,
                "No Valid WhatsApp Recipients",
                (
                    f"{checked_rows} row(s) were checked, but no valid customer phone numbers were found.\n\n"
                    f"- Missing/blank phone numbers: {skipped_missing_phone}\n"
                    f"- Invalid/short phone numbers: {skipped_invalid_phone}\n\n"
                    "Please add a valid mobile number for the customer before sending the WhatsApp reminder."
                ),
            )
            self._log(
                f"⚠️ Dispatch aborted: {checked_rows} checked row(s), {len(targets)} valid target(s), "
                f"{skipped_missing_phone} missing, {skipped_invalid_phone} invalid."
            )
            return

        template = self.template_edit.toPlainText().strip()
        if not template:
            QMessageBox.warning(self, "No Template", "Please enter a message template.")
            return

        payloads = []
        for row in targets:
            message = template.format(name=row["name"], balance=f"{row['balance']:,.2f}")
            payloads.append({"name": row["name"], "phone": row["phone"], "message": message})

        self._log(f"✅ {len(payloads)} valid target(s) selected for dispatch.")
        self._start_dispatch_worker(payloads)

    def _send_direct_message(self):
        """Send a direct WhatsApp message."""
        phone = self.direct_phone_input.text().strip()
        message = self.direct_message_edit.toPlainText().strip()

        if not phone or not message:
            QMessageBox.warning(self, "Missing Input", "Please enter a phone number and message.")
            return

        # Single message payload
        payloads = [{"name": "Recipient", "phone": phone, "message": message}]
        self._start_dispatch_worker(payloads)

    def _send_single_message(self):
        """Compatibility entry point for the direct-message tab."""
        self._send_direct_message()

    def _start_dispatch_worker(self, payloads: list[dict]):
        """Start the background WhatsApp dispatch worker."""
        if self.dispatch_worker is not None and self.dispatch_worker.isRunning():
            QMessageBox.warning(self, "Busy", "A dispatch is already in progress.")
            return

        self.send_bulk_btn.setEnabled(False)
        self.send_direct_btn.setEnabled(False)
        self.progress_bar.setValue(0)
        self.status_label.setText("Dispatching...")
        self.log_console.clear()

        self.dispatch_worker = WhatsAppDispatchWorker(payloads)
        self.dispatch_worker.progress.connect(self._on_dispatch_progress)
        self.dispatch_worker.log_emitted.connect(self._on_dispatch_log)
        self.dispatch_worker.dispatch_finished.connect(self._on_dispatch_finished)
        self.dispatch_worker.finished.connect(self.dispatch_worker.deleteLater)
        self.dispatch_worker.start()

    def _on_dispatch_progress(self, current: int, total: int):
        """Update progress bar."""
        self.progress_bar.setMaximum(total)
        self.progress_bar.setValue(current)

    def _on_dispatch_log(self, message: str):
        """Append log message to console."""
        self._log(message)

    def _on_dispatch_finished(self, total_sent: int):
        """Handle dispatch completion."""
        self.send_bulk_btn.setEnabled(True)
        self.send_direct_btn.setEnabled(True)
        self.status_label.setText(f"✅ Completed: {total_sent} message(s) sent")
        self._log(f"✅ Dispatch Complete: {total_sent} message(s) sent successfully")
        QMessageBox.information(self, "Success", f"{total_sent} message(s) were sent successfully!")
        self.dispatch_worker = None
        self.dispatch_thread = None

    def _log(self, message: str):
        """Append a timestamped log message to the console."""
        timestamp = datetime.now().strftime("%H:%M:%S")
        formatted = f"<span style='color: #00FF00;'>[{timestamp}]</span> {message}"
        self.log_console.append(formatted)

    def _apply_stylesheet(self):
        """Apply modern light theme."""
        self.setStyleSheet("""
            MessagingWidget {
                background-color: #F8FAFC;
                color: #0F172A;
            }
            QGroupBox {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 6px;
                padding: 12px;
                font-weight: 700;
            }
            QLineEdit, QTextEdit {
                background-color: #FFFFFF;
                border: 1px solid #CBD5E1;
                border-radius: 4px;
                padding: 6px;
                color: #0F172A;
            }
            QLineEdit:focus, QTextEdit:focus {
                border: 2px solid #06B6D4;
                background-color: #ECFEFF;
            }
        """)
