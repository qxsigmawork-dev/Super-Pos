import sqlite3
import os
import shutil
import json
import traceback
import logging
import threading
from collections import Counter
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QPoint, QSize, QThread, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QColor, QFont, QFontDatabase, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QComboBox, QFrame, QGraphicsDropShadowEffect,
    QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPlainTextEdit, QPushButton, QStackedLayout, QStackedWidget, QTextEdit,
    QVBoxLayout, QWidget,
)

from utils.db_path_resolver import get_resource_path
from database.db_manager import DatabaseManager
from views.sales_window import SalesWindow
from views.inventory_window import InventoryWindow
from views.customer_window import CustomerWindow
from views.expense_window import ExpenseWindow
from views.reports_window import ReportsWindow
from views.barcode_generator_dialog import BarcodeGeneratorDialog
from views.user_management_window import UserManagementWindow
from views.system_settings_window import SystemSettingsWindow
from views.db_config_window import DbConfigWindow
from views.backup_window import BackupWindow
from views.database_hub_widget import DatabaseHubWidget
from views.ai_assistant_widget import AIAssistantWidget
from views.supplier_window import SupplierWindow
from views.messaging_window import MessagingWindow
from views.messaging_widget import MessagingWidget
from views.internal_accounts_window import InternalAccountsWindow
from services.recycle_bin import ensure_recycle_bin_schema, purge_expired
from views.ledger_dialog import LedgerDialog
from views.dahua_camera_widget import DahuaCameraWidget
from services.voice_service import VoiceCommandThread
from services.khata_reminder_service import KhataReminderScheduler
from utils.module_permissions import (
    DASHBOARD_LABEL_PERMISSIONS,
    LAUNCH_KEY_PERMISSIONS,
    ensure_user_permissions_schema,
    has_module_permission,
)
from utils.ai_agent import SuperPOSAgent
from utils.floating_avatar import AssistantCommandThread, AssistantSpeechThread, FloatingAvatar

# Define Asset Path
DB_PATH = get_resource_path("super_pos.db")
LOG = logging.getLogger(__name__)

# --- Main Dashboard View (Consolidated for direct control) ---

from views.returns_history_window import ReturnsHistoryWindow


# --- Main Dashboard View (Consolidated for direct control) ---

class MainDashboardView(QWidget):
    """A self-contained dashboard with an integrated, live statistics panel."""
    logout_requested = Signal()
    fullscreen_requested = Signal()
    
    def __init__(self, user_info: dict, db_manager: DatabaseManager | None = None):
        super().__init__()
        self.setObjectName("LaunchDashboard")
        self.user_info = user_info or {"display_name": "Not signed in", "role": "Unknown"}
        self.db = db_manager or DatabaseManager(sqlite3.connect(str(DB_PATH)))
        ensure_recycle_bin_schema(self.db.connection)
        ensure_user_permissions_schema(self.db.connection)
        logged_in_username = self.user_info.get("username") or self.user_info.get("display_name", "")
        self.ai_agent = SuperPOSAgent(
            db_manager=self.db,
            parent=self,
            logged_in_username=logged_in_username,
        )
        self.ai_agent.module_requested.connect(self._open_assistant_module)
        self.ai_agent.signal_sales_action.connect(self._handle_sales_action)
        self.ai_agent.signal_ledger_action.connect(self._handle_ledger_action)
        self.ai_agent.signal_settings_action.connect(self._handle_settings_action)
        self.ai_agent.signal_inventory_action.connect(self._handle_inventory_action)
        self._assistant_voice_qthread = None
        self._assistant_voice_worker = None
        self._assistant_command_thread = None
        self._assistant_speech_thread = None
        self._assistant_speech_queue = []

        # --- Window & Font Setup ---
        configured_shop_name = str(self.db.get_setting("shop_name", "SuperPOS") or "SuperPOS").strip()
        self.setWindowTitle(f"{configured_shop_name} | POS System")
        QFontDatabase.addApplicationFont(str(get_resource_path("assets/fonts/Oswald-Regular.ttf")))
        
        # --- Main Layout & Styling ---
        self.setStyleSheet("""
            QWidget#LaunchDashboard { background:#F8FAFC; }
            QFrame#topHeaderBanner { background:qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0f172a, stop:0.25 #1e3a8a, stop:0.5 #2563eb, stop:0.75 #1e3a8a, stop:1 #0f172a); border:1px solid rgba(56, 189, 248, 0.4); border-radius:12px; }
            QLabel#Brand { border:none; background:transparent; color:#ffffff; font-family:'Oswald'; font-size:28px; font-weight:900; letter-spacing:2.5px; }
            QLabel#Place { color:#FFFFFF; font-family:'Oswald'; font-size:12px; font-weight:800; letter-spacing:4px; border:1px solid #38bdf8; border-radius:12px; padding:4px 26px; background-color:rgba(56, 189, 248, 0.25); }
            QLabel#LogoMark { border:none; background:transparent; color:transparent; }
            QFrame#ModuleCard { background:#FFFFFF; border:2px solid #00D2FF; border-radius:14px; }
            QFrame#ModuleCard:hover { background:#ECFEFF; border:2px solid #06B6D4; }
            QLabel#ModuleIcon { color:#00D2FF; border:none; background:transparent; padding:0; }
            QLabel#ModuleText { color:#0F172A; font-family:'Segoe UI','Roboto',Arial; font-size:11pt; font-weight:800; padding:0; border:none; background:transparent; }
            QPushButton#LaunchTile { background:transparent; border:0; color:transparent; padding:0; }
            QPushButton#LaunchTile:hover { background:#E0EDFF; }
            QPushButton#LaunchTile[isCloseButton="true"] { color:#1E3A8A; }
            QWidget#HeaderActions { background:transparent; border:none; }
            QPushButton#HeaderFullscreen { background-color:rgba(255, 255, 255, 0.18); border:1px solid rgba(255, 255, 255, 0.4); color:white; border-radius:6px; font-weight:bold; padding:6px 14px; }
            QPushButton#HeaderFullscreen:hover { background-color:rgba(255, 255, 255, 0.28); }
            QPushButton#HeaderLogout { background-color:#dc2626; border:1px solid #ef4444; color:white; border-radius:6px; font-weight:bold; padding:6px 14px; }
            QPushButton#HeaderLogout:hover { background-color:#b91c1c; }
            QFrame#FooterBar { background:#FFFFFF; border-top:1px solid #E2E8F0; }
            QLabel#FooterText { color:#475569; font-size:12px; font-weight:700; }
        """)

        # --- Top Header ---
        root = QVBoxLayout(self); root.setContentsMargins(0, 0, 0, 0); root.setSpacing(0)
        top = QFrame(); top.setObjectName("topHeaderBanner"); top.setFixedHeight(120)
        header_glow = QGraphicsDropShadowEffect(top)
        header_glow.setBlurRadius(24)
        header_glow.setOffset(0, 4)
        header_glow.setColor(QColor(37, 99, 235, 150))
        top.setGraphicsEffect(header_glow)
        top_layout = QVBoxLayout(top); top_layout.setSpacing(0)
        self.lbl_header_title = QLabel(); self.lbl_header_title.setObjectName("Brand"); self.lbl_header_title.setAlignment(Qt.AlignCenter)
        self.lbl_header_badge = QLabel(); self.lbl_header_badge.setObjectName("Place"); self.lbl_header_badge.setAlignment(Qt.AlignCenter)
        self.update_header_branding()
        header_row = QHBoxLayout(); header_row.setContentsMargins(18, 0, 24, 0); header_row.setSpacing(16); header_row.setAlignment(Qt.AlignVCenter)
        side_width = 230
        left_spacer = QWidget(); left_spacer.setFixedWidth(side_width)
        header_row.addWidget(left_spacer, 0, Qt.AlignVCenter)
        brand_stack = QVBoxLayout(); brand_stack.setSpacing(0); brand_stack.setContentsMargins(0, 0, 0, 0); brand_stack.setAlignment(Qt.AlignCenter); brand_stack.addWidget(self.lbl_header_title, 0, Qt.AlignCenter); brand_stack.addWidget(self.lbl_header_badge, 0, Qt.AlignCenter)
        header_row.addLayout(brand_stack, 1)
        controls = QHBoxLayout(); controls.setSpacing(7); controls.setContentsMargins(0, 0, 0, 0)
        self.btn_fullscreen = QPushButton("🗗 Exit Full Screen")
        self.btn_fullscreen.setObjectName("HeaderFullscreen")
        self.btn_fullscreen.setFixedHeight(42)
        self.btn_fullscreen.clicked.connect(lambda: self.fullscreen_requested.emit())
        self.btn_logout = QPushButton("LOGOUT")
        self.btn_logout.setObjectName("HeaderLogout")
        self.btn_logout.setFixedHeight(42)
        self.btn_logout.clicked.connect(self._handle_logout)
        controls.addWidget(self.btn_fullscreen)
        controls.addWidget(self.btn_logout)
        right_controls = QWidget(); right_controls.setObjectName("HeaderActions"); right_controls.setFixedWidth(side_width); right_controls.setLayout(controls)
        header_row.addWidget(right_controls, 0, Qt.AlignVCenter)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.addLayout(header_row)
        root.addWidget(top)
        
        body = QHBoxLayout(); body.setContentsMargins(36,30,36,24); body.setSpacing(32)
        
        # --- Module Launchpad ---
        host = QWidget(); grid = QGridLayout(host); grid.setHorizontalSpacing(22); grid.setVerticalSpacing(21)
        modules = [
            ("SALES COUNTER", "sales.png"),
            ("STOCK MANAGER", "stock.png"),
            ("RETURNS & HISTORY", "backup.png"),
            ("LEDGER", "customer.png"),
            ("BARCODE GEN", "barcode.png"),
            ("EXPENSE TRACKER", "expense.png"),
            ("INTERNAL ACCOUNTS", "cash.png"),
            ("PERFORMANCE REPORTS", "reports.png"),
            ("MESSAGING", "messaging.png"),
            ("AI ASSISTANT", "ai.png"),
            ("SYSTEM SETTINGS", "settings.png"),
            ("CCTV CAMERAS", "cctv.png"),
            ("USER MANAGEMENT", "user.png"),
            ("DATABASE", "database.png"),
            ("CLOSE SESSION", "close.png")
        ]
        self.module_buttons = {}
        self.active_windows = {}

        for number, (label, image) in enumerate(modules):
            tile = QPushButton(label)
            tile.setObjectName("LaunchTile")
            tile.setAccessibleName(label)
            tile.setMinimumSize(132,132)
            tile.setCursor(Qt.CursorShape.PointingHandCursor)
            card = QFrame(); card.setObjectName("ModuleCard"); card.setMinimumSize(132, 132)
            stack = QStackedLayout(card); stack.setStackingMode(QStackedLayout.StackingMode.StackAll); stack.setContentsMargins(0, 0, 0, 0)
            visual = QWidget(); visual.setStyleSheet("background:transparent; border:none;"); visual.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True); visual_layout = QVBoxLayout(visual); visual_layout.setContentsMargins(8, 8, 8, 8); visual_layout.setSpacing(10); visual_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon = QLabel(); icon.setObjectName("ModuleIcon"); icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True); icon.setAlignment(Qt.AlignmentFlag.AlignCenter); icon.setFixedSize(72, 72)
            icon.setPixmap(QIcon(str(get_resource_path(f"assets/{image}"))).pixmap(QSize(72, 72)))
            module_text = QLabel(label); module_text.setObjectName("ModuleText"); module_text.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True); module_text.setAlignment(Qt.AlignmentFlag.AlignCenter); module_text.setWordWrap(True)
            visual_layout.addWidget(icon, 0, Qt.AlignmentFlag.AlignCenter); visual_layout.addWidget(module_text, 0, Qt.AlignmentFlag.AlignCenter)
            stack.addWidget(visual); stack.addWidget(tile)
            card_glow = QGraphicsDropShadowEffect(card); card_glow.setBlurRadius(18); card_glow.setOffset(0, 0); card_glow.setColor(QColor(0, 210, 255, 160)); card.setGraphicsEffect(card_glow)
            grid.addWidget(card, number // 5, number % 5)
            self.module_buttons[label] = tile
            if label == "CLOSE SESSION":
                tile.setText("")
                tile.setProperty("isCloseButton", True)
                tile.clicked.connect(self._handle_close_session_shutdown)
            else:
                # Use named slots instead of a shared lambda.  This makes each
                # navigation action independently reconnectable and avoids a
                # stale captured window reference after a module is closed.
                handler = self._module_handlers().get(label)
                if handler is not None:
                    tile.clicked.connect(handler)

        body.addWidget(host, 4)
        
        # --- Live Statistics Panel ---
        self._setup_statistics_panel()
        self.stats_panel.setFixedWidth(320)
        body.addWidget(self.stats_panel, 0)

        root.addLayout(body, 1)
        
        # --- Footer status bar ---
        footer = QFrame(); footer.setObjectName("FooterBar"); footer.setFixedHeight(48)
        footer_layout = QHBoxLayout(footer); footer_layout.setContentsMargins(26, 0, 26, 0)
        self.login_status = QLabel(); self.login_status.setObjectName("FooterText")
        footer_brand = QLabel("PREMIUM POS SERVICES - LALAMUSA"); footer_brand.setObjectName("FooterText")
        footer_layout.addWidget(self.login_status); footer_layout.addStretch(); footer_layout.addWidget(footer_brand)
        root.addWidget(footer)
        self.apply_role()
        
        # --- Real-Time Update Engine ---
        self.stats_timer = QTimer(self)
        self.stats_timer.setInterval(5000)
        self.stats_timer.timeout.connect(self.refresh_statistics_board)
        self.stats_timer.start()
        self.recycle_cleanup_timer = QTimer(self)
        self.recycle_cleanup_timer.setInterval(60 * 60 * 1000)
        self.recycle_cleanup_timer.timeout.connect(self._purge_expired_recycle_items)
        self.recycle_cleanup_timer.start()
        self.refresh_statistics_board()
        QTimer.singleShot(0, self._position_assistant_footer)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._position_assistant_footer()

    def _position_assistant_footer(self) -> None:
        if not hasattr(self, "assistant_footer"):
            return

        self.assistant_footer.adjustSize()
        panel_width = self.stats_panel.width() or 320
        if self.stats_panel.isHidden():
            panel_x = self.width() - 36 - panel_width
            panel_bottom = self.height() - 72
        else:
            panel_origin = self.stats_panel.mapTo(self, QPoint(0, 0))
            panel_x = panel_origin.x()
            panel_bottom = panel_origin.y() + self.stats_panel.height()

        x = panel_x + (panel_width - self.assistant_footer.width()) // 2
        y = panel_bottom - self.assistant_footer.height() - 18
        self.assistant_footer.move(max(8, x), max(8, y))
        self.assistant_footer.setVisible(True)
        self.assistant_footer.raise_()
        self.assistant_avatar.raise_()

    def _toggle_assistant_voice(self) -> None:
        if self._assistant_voice_qthread is not None and self._assistant_voice_qthread.isRunning():
            self.assistant_avatar.set_state("processing")
            if self._assistant_voice_worker is not None:
                self._assistant_voice_worker.stop_and_process()
            return

        if self._assistant_command_thread is not None and self._assistant_command_thread.isRunning():
            self.assistant_avatar.set_state("idle")
            self.assistant_avatar.show_message("Pehle pichla jawab mukammal hone dein.")
            return

        api_key = str(self.db.get_setting("gemini_api_key", "") or "").strip()
        if not api_key:
            api_key = str(self.db.get_setting("ai_api_key", "") or "").strip()
        if not api_key:
            self.assistant_avatar.set_state("idle")
            self.assistant_avatar.show_message("Settings mein Gemini API key save karein.")
            return

        self._assistant_voice_qthread = QThread(self)
        self._assistant_voice_worker = VoiceCommandThread(
            gemini_api_key=api_key,
            transcription_only=True,
        )
        self._assistant_voice_worker.moveToThread(self._assistant_voice_qthread)
        self._assistant_voice_worker.mic_ready.connect(self._on_assistant_mic_ready)
        self._assistant_voice_worker.transcription_ready.connect(
            self._handle_assistant_transcription,
            Qt.ConnectionType.QueuedConnection,
        )
        self._assistant_voice_worker.error_occurred.connect(self._on_assistant_voice_error)
        self._assistant_voice_worker.status_changed.connect(self._on_assistant_voice_status)
        self._assistant_voice_worker.finished.connect(self._assistant_voice_qthread.quit)
        self._assistant_voice_worker.finished.connect(self._assistant_voice_worker.deleteLater)
        self._assistant_voice_qthread.started.connect(self._assistant_voice_worker.start_recording)
        self._assistant_voice_qthread.finished.connect(self._on_assistant_voice_thread_finished)
        self._assistant_voice_qthread.finished.connect(self._assistant_voice_qthread.deleteLater)
        self.assistant_avatar.set_state("listening")
        self._assistant_voice_qthread.start()

    def _on_assistant_mic_ready(self) -> None:
        self.assistant_avatar.set_state("listening")

    def _on_assistant_voice_status(self, status: str) -> None:
        if status == "Speech ended; processing...":
            self.assistant_avatar.set_state("processing")

    def _on_assistant_voice_error(self, message: str) -> None:
        self.assistant_avatar.set_state("idle")
        self.assistant_avatar.show_message(str(message))

    def _on_assistant_voice_thread_finished(self) -> None:
        self._assistant_voice_qthread = None
        self._assistant_voice_worker = None

    def _handle_assistant_transcription(self, text: str) -> None:
        self.assistant_avatar.set_state("processing")
        self.assistant_avatar.show_message(f"Suna: {text}")
        main_window = self.window()
        refresh_registry = getattr(main_window, "_refresh_ui_registry", None)
        if callable(refresh_registry):
            refresh_registry()
        thread = AssistantCommandThread(self.ai_agent, text, self)
        self._assistant_command_thread = thread
        thread.response_ready.connect(self._on_assistant_response)
        thread.finished.connect(self._on_assistant_command_finished)
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def _on_assistant_reply(self, reply: str) -> None:
        self._on_assistant_response(reply, [])

    def _on_assistant_response(self, reply: str, actions: list[dict]) -> None:
        self._speak_assistant_reply(reply)
        for action in actions:
            self.ai_agent._dispatch_action(action)
        self.assistant_avatar.set_state("idle")
        self.assistant_avatar.show_message(reply)

    def _speak_assistant_reply(self, reply: str) -> None:
        reply = str(reply or "").strip()
        if not reply:
            return
        self._assistant_speech_queue.append(reply)
        self._start_next_assistant_speech()

    def _start_next_assistant_speech(self) -> None:
        if self._assistant_speech_thread is not None and self._assistant_speech_thread.isRunning():
            return
        if not self._assistant_speech_queue:
            return

        thread = AssistantSpeechThread(self._assistant_speech_queue.pop(0), self)
        self._assistant_speech_thread = thread
        thread.speech_error.connect(lambda message: LOG.warning("Assistant speech unavailable: %s", message))
        thread.finished.connect(lambda worker=thread: self._assistant_speech_finished(worker))
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def _assistant_speech_finished(self, thread) -> None:
        if self._assistant_speech_thread is thread:
            self._assistant_speech_thread = None
        QTimer.singleShot(0, self._start_next_assistant_speech)

    def _on_assistant_command_finished(self) -> None:
        if self._assistant_command_thread is self.sender():
            self._assistant_command_thread = None

    def _open_assistant_module(self, module: str) -> None:
        button = self.module_buttons.get(module)
        handler = self._module_handlers().get(module)
        if button is None or handler is None:
            return
        if not button.isEnabled():
            self.assistant_avatar.show_message("Aapke account ko is module ki ijazat nahi hai.")
            return
        handler()

    def _handle_ledger_action(self, action: dict) -> None:
        self.open_ledger(action)

    def _handle_sales_action(self, action: dict) -> None:
        self.open_sales_counter(action)

    def _handle_settings_action(self, action: dict) -> None:
        self.open_settings(action)

    def _handle_inventory_action(self, action: dict) -> None:
        self.open_stock_manager(action)

    def update_header_branding(self) -> None:
        """Refresh the header title and city badge from persisted business settings."""
        shop_name = str(self.db.get_setting("shop_name", "SuperPOS") or "SuperPOS").strip()
        shop_city = str(self.db.get_setting("shop_city", "Location not set") or "Location not set").strip()
        self.lbl_header_title.setText(shop_name.upper())
        self.lbl_header_badge.setText(shop_city.upper())

    def _setup_statistics_panel(self):
        """Creates the statistics panel with the requested visual hierarchy."""
        self.stats_panel = QFrame()
        self.stats_panel.setObjectName("StatisticsPanel")
        self.stats_panel.setStyleSheet("""
            QFrame#StatisticsPanel {
                background-color: #EFF6FF;
                border: 1px solid #2563EB;
                border-radius: 12px;
                padding: 18px;
            }
            QLabel#StatHeader {
                color: #1E3A8A;
                font-family: 'Segoe UI', Arial, sans-serif;
                font-size: 16pt;
                font-weight: 700;
                letter-spacing: 1px;
                padding: 0 0 6px 0;
                background: transparent;
                border: none;
            }
            QFrame#StatSeparator {
                background-color: #2563EB;
                min-height: 1px;
                max-height: 1px;
                margin: 0 0 8px 0;
            }
            QLabel#StatSubtitle {
                color: #475569;
                font-family: 'Segoe UI', Arial, sans-serif;
                font-size: 12px;
                padding: 0 0 14px 0;
                background: transparent;
                border: none;
            }
            QLabel.StatMetric {
                color: #0F172A;
                font-family: 'Segoe UI', Arial, sans-serif;
                font-size: 14px;
                font-weight: 600;
                padding: 0;
                margin: 0;
                background: transparent;
                border: none;
            }
            QLabel.StatMetricMuted {
                color: #475569;
                font-family: 'Segoe UI', Arial, sans-serif;
                font-size: 13px;
                font-weight: 500;
                padding: 0;
                margin: 0;
                background: transparent;
                border: none;
            }
            QLabel.StatMetricAccent {
                color: #2563EB;
                font-family: 'Segoe UI', Arial, sans-serif;
                font-size: 14px;
                font-weight: 700;
                padding: 0;
                margin: 0;
                background: transparent;
                border: none;
            }
            QLabel.StatMetricSuccess {
                color: #0F172A;
                font-family: 'Segoe UI', Arial, sans-serif;
                font-size: 14px;
                font-weight: 700;
                padding: 0;
                margin: 0;
                background: transparent;
                border: none;
            }
        """)

        panel_layout = QVBoxLayout(self.stats_panel)
        panel_layout.setContentsMargins(18, 18, 18, 18)
        panel_layout.setSpacing(8)
        stats_glow = QGraphicsDropShadowEffect(self.stats_panel)
        stats_glow.setBlurRadius(18); stats_glow.setOffset(0, 0); stats_glow.setColor(QColor(0, 229, 255, 200))
        self.stats_panel.setGraphicsEffect(stats_glow)

        header_label = QLabel("STATISTICS")
        header_label.setObjectName("StatHeader")
        separator = QFrame()
        separator.setObjectName("StatSeparator")
        separator.setFrameShape(QFrame.Shape.HLine)
        subtitle_label = QLabel("Statistics")
        subtitle_label.setObjectName("StatSubtitle")

        metrics_container = QWidget()
        metrics_layout = QVBoxLayout(metrics_container)
        metrics_layout.setContentsMargins(0, 6, 0, 0)
        metrics_layout.setSpacing(13)

        self.cash_label = QLabel("Cash In Hand: 0")
        self.cash_label.setObjectName("StatMetric")
        self.cash_label.setWordWrap(True)

        self.internal_accounts_label = QLabel("Internal Accounts: Rs. 0")
        self.internal_accounts_label.setObjectName("StatMetric")
        self.internal_accounts_label.setWordWrap(True)

        self.sales_label = QLabel("Today's Sales: 0")
        self.sales_label.setObjectName("StatMetric")
        self.sales_label.setWordWrap(True)
        self.sales_breakdown_label = QLabel("(Cash: 0 | Khata: 0)")
        self.sales_breakdown_label.setObjectName("StatMetricMuted")
        self.sales_breakdown_label.setWordWrap(True)

        self.stock_label = QLabel("Active Negative Stock Alert:")
        self.stock_label.setObjectName("StatMetric")
        self.stock_label.setWordWrap(True)
        self.stock_value_label = QLabel("0 Items")
        self.stock_value_label.setObjectName("StatMetricAccent")
        self.stock_value_label.setWordWrap(True)

        self.sync_label = QLabel("Cloud Sync Status: <span style='color:#00f5d4;'>Active</span>")
        self.sync_label.setObjectName("StatMetric")
        self.sync_label.setWordWrap(True)

        metrics_layout.addWidget(self.cash_label)
        metrics_layout.addWidget(self.internal_accounts_label)
        metrics_layout.addWidget(self.sales_label)
        metrics_layout.addWidget(self.sales_breakdown_label)
        stock_row = QWidget(); stock_row.setStyleSheet("background:transparent; border:none;")
        stock_layout = QHBoxLayout(stock_row); stock_layout.setContentsMargins(0, 0, 0, 0); stock_layout.setSpacing(5)
        stock_layout.addWidget(self.stock_label); stock_layout.addWidget(self.stock_value_label); stock_layout.addStretch()
        metrics_layout.addWidget(stock_row)
        metrics_layout.addWidget(self.sync_label)

        self.assistant_footer = QWidget(self)
        assistant_footer_layout = QVBoxLayout(self.assistant_footer)
        assistant_footer_layout.setContentsMargins(0, 0, 0, 0)
        assistant_footer_layout.setSpacing(0)
        self.assistant_avatar = FloatingAvatar(self.assistant_footer)
        self.assistant_avatar.assistant_clicked.connect(self._toggle_assistant_voice)
        assistant_footer_layout.addWidget(
            self.assistant_avatar,
            0,
            Qt.AlignmentFlag.AlignHCenter,
        )

        panel_layout.addWidget(header_label)
        panel_layout.addWidget(separator)
        panel_layout.addWidget(subtitle_label)
        panel_layout.addWidget(metrics_container)
        panel_layout.addStretch()
        self.watermark = QLabel("ITALO Digital")
        self.watermark.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.watermark.setStyleSheet("color:#1E3A8A; font-family:'Segoe Script','Brush Script MT',cursive; font-size:20px; font-style:italic; font-weight:800; padding:0; background:transparent; border:none;")
        assistant_footer_layout.addWidget(
            self.watermark,
            0,
            Qt.AlignmentFlag.AlignHCenter,
        )

    def _table_exists(self, cursor, table_name: str) -> bool:
        try:
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table_name,))
            return cursor.fetchone() is not None
        except sqlite3.Error:
            return False

    def _table_columns(self, cursor, table_name: str):
        try:
            cursor.execute(f"PRAGMA table_info({table_name})")
            return [row[1] for row in cursor.fetchall()]
        except sqlite3.Error:
            return []

    def _safe_sum(self, cursor, table_name: str, column_name: str, date_column: str | None = None, extra_where: str = "") -> float:
        if not self._table_exists(cursor, table_name):
            return 0.0

        columns = self._table_columns(cursor, table_name)
        if column_name not in columns:
            return 0.0

        if date_column and date_column not in columns:
            date_column = None

        try:
            if date_column:
                cursor.execute(
                    f"SELECT COALESCE(SUM({column_name}), 0) FROM {table_name} WHERE DATE({date_column}) = DATE('now', 'localtime') {extra_where}".strip(),
                )
            else:
                cursor.execute(f"SELECT COALESCE(SUM({column_name}), 0) FROM {table_name} {extra_where}".strip())
            value = cursor.fetchone()[0]
            return float(value or 0)
        except sqlite3.Error:
            return 0.0

    def _safe_count(self, cursor, table_name: str, condition: str) -> int:
        if not self._table_exists(cursor, table_name):
            return 0
        try:
            cursor.execute(f"SELECT COUNT(*) FROM {table_name} WHERE {condition}")
            return int(cursor.fetchone()[0] or 0)
        except sqlite3.Error:
            return 0

    def refresh_statistics_board(self):
        """Refreshes the sidebar metrics with safe database fallbacks."""
        conn = None
        try:
            conn = sqlite3.connect(DB_PATH, timeout=30)
            conn.execute("PRAGMA busy_timeout = 3000")
            cursor = conn.cursor()

            sale_table = "sales_invoices" if self._table_exists(cursor, "sales_invoices") else "sales"
            sale_columns = self._table_columns(cursor, sale_table)
            net_total_col = "net_total" if "net_total" in sale_columns else "amount" if "amount" in sale_columns else None
            date_col = "date" if "date" in sale_columns else "created_at" if "created_at" in sale_columns else None
            cash_sales = 0.0

            if net_total_col and date_col:
                total_sales = self._safe_sum(cursor, sale_table, net_total_col, date_col)
                if self._table_exists(cursor, "sale_returns"):
                    return_columns = self._table_columns(cursor, "sale_returns")
                    return_amount_col = "return_amount" if "return_amount" in return_columns else None
                    return_date_col = "return_date" if "return_date" in return_columns else None
                    if return_amount_col and return_date_col:
                        total_sales -= self._safe_sum(
                            cursor,
                            "sale_returns",
                            return_amount_col,
                            return_date_col,
                        )
                if "payment_method" in sale_columns:
                    cash_sales = self._safe_sum(cursor, sale_table, net_total_col, date_col, "AND payment_method = 'Cash'")
                    khata_sales = self._safe_sum(cursor, sale_table, net_total_col, date_col, "AND payment_method = 'Khata'")
                elif "is_khata" in sale_columns:
                    cash_sales = self._safe_sum(cursor, sale_table, net_total_col, date_col, "AND is_khata = 0")
                    if "paid_amount" in sale_columns:
                        cash_sales += self._safe_sum(cursor, sale_table, "paid_amount", date_col, "AND is_khata = 1")
                    khata_sales = self._safe_sum(cursor, sale_table, net_total_col, date_col, "AND is_khata = 1")
                else:
                    khata_sales = 0.0
                if self._is_valid_qt_object(self.sales_label):
                    self.sales_label.setText(f"Today's Sales: {total_sales:,.0f}")
                if self._is_valid_qt_object(self.sales_breakdown_label):
                    self.sales_breakdown_label.setText(f"(Cash: {cash_sales:,.0f} | Khata: {khata_sales:,.0f})")
            else:
                if self._is_valid_qt_object(self.sales_label):
                    self.sales_label.setText("Today's Sales: 0")
                if self._is_valid_qt_object(self.sales_breakdown_label):
                    self.sales_breakdown_label.setText("(Cash: 0 | Khata: 0)")

            if self._table_exists(cursor, "inventory"):
                inventory_columns = self._table_columns(cursor, "inventory")
                if "current_stock" in inventory_columns:
                    if "min_alert_level" in inventory_columns:
                        count = self._safe_count(cursor, "inventory", "current_stock <= 0 OR current_stock <= min_alert_level")
                    else:
                        count = self._safe_count(cursor, "inventory", "current_stock <= 0")
                    if self._is_valid_qt_object(self.stock_value_label):
                        self.stock_value_label.setText(f"{count} Items")
                else:
                    if self._is_valid_qt_object(self.stock_value_label):
                        self.stock_value_label.setText("0 Items")
            else:
                if self._is_valid_qt_object(self.stock_value_label):
                    self.stock_value_label.setText("0 Items")

            opening_balance = 0.0
            if self._table_exists(cursor, "daily_cash_flow"):
                daily_cash_columns = self._table_columns(cursor, "daily_cash_flow")
                opening_col = "opening_balance" if "opening_balance" in daily_cash_columns else "opening_float" if "opening_float" in daily_cash_columns else None
                if opening_col:
                    try:
                        cursor.execute(
                            f"SELECT {opening_col} FROM daily_cash_flow WHERE DATE(date) = DATE('now', 'localtime') LIMIT 1"
                        )
                        row = cursor.fetchone()
                        if row and row[0] is not None:
                            opening_balance = float(row[0])
                    except sqlite3.Error:
                        opening_balance = 0.0

            khata_recoveries = 0.0
            if self._table_exists(cursor, "customer_ledger"):
                ledger_columns = self._table_columns(cursor, "customer_ledger")
                credit_col = "credit" if "credit" in ledger_columns else None
                date_col_ledger = "transaction_date" if "transaction_date" in ledger_columns else None
                if credit_col:
                    khata_recoveries = self._safe_sum(cursor, "customer_ledger", credit_col, date_col_ledger)

            cash_expenses = 0.0
            if self._table_exists(cursor, "expenses"):
                expense_columns = self._table_columns(cursor, "expenses")
                amount_col = "amount" if "amount" in expense_columns else None
                if amount_col:
                    cash_expenses = self._safe_sum(cursor, "expenses", amount_col, "date" if "date" in expense_columns else None)

            cash_in_hand = opening_balance + cash_sales + khata_recoveries - cash_expenses
            if self._is_valid_qt_object(self.cash_label):
                self.cash_label.setText(f"Cash In Hand: {cash_in_hand:,.0f}")
            account_balance = 0.0
            if self._table_exists(cursor, "internal_accounts"):
                cursor.execute(
                    """
                    SELECT
                        (SELECT COALESCE(SUM(opening_balance), 0) FROM internal_accounts) +
                        (SELECT COALESCE(SUM(credit - debit), 0) FROM internal_account_ledger)
                    """
                )
                account_balance = float(cursor.fetchone()[0] or 0)
            if self._is_valid_qt_object(self.internal_accounts_label):
                self.internal_accounts_label.setText(
                    f"Internal Accounts: Rs. {account_balance:,.0f}"
                )
            if self._is_valid_qt_object(self.sync_label):
                self.sync_label.setText("Cloud Sync Status: <span style='color:#00f5d4;'>Active</span>")

        except sqlite3.Error as exc:
            print(f"DBError refreshing statistics board: {exc}")
            if self._is_valid_qt_object(self.cash_label):
                self.cash_label.setText("Cash In Hand: 0")
            if self._is_valid_qt_object(self.internal_accounts_label):
                self.internal_accounts_label.setText("Internal Accounts: Rs. 0")
            if self._is_valid_qt_object(self.sales_label):
                self.sales_label.setText("Today's Sales: 0")
            if self._is_valid_qt_object(self.sales_breakdown_label):
                self.sales_breakdown_label.setText("(Cash: 0 | Khata: 0)")
            if self._is_valid_qt_object(self.stock_value_label):
                self.stock_value_label.setText("0 Items")
            if self._is_valid_qt_object(self.sync_label):
                self.sync_label.setText("Cloud Sync Status: <span style='color:#00f5d4;'>Active</span>")
        except RuntimeError as exc:
            print(f"RuntimeError refreshing statistics board: {exc}")
            # This catch is specifically for already deleted C++ objects.
            # No need to update UI if objects are gone.
            if hasattr(self, "stats_timer") and self.stats_timer.isActive():
                self.stats_timer.stop()
        finally:
            if conn:
                conn.close()

    def _purge_expired_recycle_items(self) -> None:
        try:
            with self.db.connection:
                purge_expired(self.db.connection)
        except sqlite3.Error:
            LOG.exception("Unable to purge expired Recycle Bin records")

    def _module_handlers(self):
        """Return the explicit, stable slot for every launchpad button."""
        return {
            "SALES COUNTER": self.open_sales_counter,
            "STOCK MANAGER": self.open_stock_manager,
            "RETURNS & HISTORY": self.open_returns_history,
            "LEDGER": self.open_ledger,
            "CCTV CAMERAS": self.open_dahua_camera,
            "EXPENSE TRACKER": self.open_expense_tracker,
            "PERFORMANCE REPORTS": self.open_reports,
            "BARCODE GEN": self.open_barcode_generator,
            "INTERNAL ACCOUNTS": self.open_internal_accounts,
            "CASH FLOW": self.open_internal_accounts,
            "USER MANAGEMENT": self.open_user_management,
            "SYSTEM SETTINGS": self.open_settings,
            "DATABASE": self.open_database_hub,
            "AI ASSISTANT": self.open_ai_assistant,
        }

    def _launch_fresh(self, key, factory, *, maximized=False, action=None):
        """Close and discard any old module, then display a new instance.

        Top-level widgets are deliberately never reused.  A Python wrapper can
        outlive its C++ QWidget, so retaining and re-showing it is a common
        source of ``RuntimeError: Internal C++ object already deleted``.
        """
        permission_key = LAUNCH_KEY_PERMISSIONS.get(key)
        if permission_key is None:
            LOG.error("No dashboard permission mapping exists for route %s", key)
            self._deny_module_access(key.replace("_", " ").title())
            return None
        if not self._has_module_permission(permission_key):
            self._deny_module_access(permission_key.replace("_", " ").title())
            return None

        old_window = self.active_windows.pop(key, None)
        if self._is_valid_qt_object(old_window):
            try:
                old_window.close()
                old_window.deleteLater()
            except RuntimeError:
                pass

        try:
            window = factory()
            self.active_windows[key] = window
            window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
            window.destroyed.connect(lambda *_args, k=key: self.active_windows.pop(k, None))
            window.destroyed.connect(lambda *_args: QTimer.singleShot(0, self.refresh_statistics_board))
            if maximized:
                window.showMaximized()
            else:
                window.show()
            window.raise_()
            window.activateWindow()
            main_window = self.window()
            refresh_registry = getattr(main_window, "_refresh_ui_registry", None)
            if callable(refresh_registry):
                refresh_registry()
            apply_action = getattr(window, "apply_assistant_action", None)
            if action and callable(apply_action):
                apply_action(action)
            return window
        except Exception as exc:
            self.active_windows.pop(key, None)
            LOG.exception("Unable to open module '%s'", key)
            try:
                log_dir = Path(__file__).resolve().parent.parent / "logs"
                log_dir.mkdir(exist_ok=True)
                with (log_dir / "crash_history.log").open("a", encoding="utf-8") as log_file:
                    log_file.write(f"--- MODULE LOAD FAILED: {datetime.now().isoformat()} ---\n")
                    log_file.write(f"Module: {key}\n")
                    traceback.print_exc(file=log_file)
                    log_file.write("---------------------------------------------------\n\n")
            except OSError:
                LOG.exception("Unable to write module launch failure log")
            QMessageBox.critical(self, "Error Opening Module", f"Could not open the {key.replace('_', ' ')} module.\n\n{exc}")
            return None

    def open_sales_counter(self, action=None): return self._launch_fresh("sales_counter", lambda: SalesWindow(user_info=self.user_info), maximized=True, action=action)
    def open_stock_manager(self, action=None): return self._launch_fresh("stock_manager", InventoryWindow, maximized=True, action=action)
    def open_returns_history(self): return self._launch_fresh("returns_history", lambda: ReturnsHistoryWindow(user_info=self.user_info))
    def open_ledger(self, action=None): return self._launch_fresh("ledger", lambda: LedgerDialog(parent=self), action=action)
    def open_dahua_camera(self): return self._launch_fresh("dahua_camera", DahuaCameraWidget)
    def open_expense_tracker(self): return self._launch_fresh("expense_tracker", ExpenseWindow)
    def open_reports(self): return self._launch_fresh("reports", ReportsWindow, maximized=True)
    def open_barcode_generator(self): return self._launch_fresh("barcode_generator", lambda: BarcodeGeneratorDialog(self))
    def open_internal_accounts(self): return self._launch_fresh("internal_accounts", lambda: InternalAccountsWindow(db_manager=self.db))
    def open_cash_flow(self): return self.open_internal_accounts()
    def open_backup(self): return self._launch_fresh("backup", lambda: BackupWindow(parent=self))
    def open_user_management(self): return self._launch_fresh("user_management", lambda: UserManagementWindow(user_info=self.user_info))
    def open_settings(self, action=None):
        settings_window = self._launch_fresh(
            "settings",
            lambda: SystemSettingsWindow(
                db_manager=self.db,
                branding_callback=self.update_header_branding,
            ),
            action=action,
        )
        if settings_window is not None and not getattr(
            settings_window, "_sales_preferences_connected", False
        ):
            settings_window.settings_saved.connect(self._refresh_sales_preferences)
            settings_window.voice_item_add_toggled.connect(
                self._set_sales_voice_item_add_enabled
            )
            settings_window.destroyed.connect(
                lambda *_args: self._refresh_sales_preferences()
            )
            settings_window._sales_preferences_connected = True
        return settings_window

    def _set_sales_voice_item_add_enabled(self, enabled: bool) -> None:
        sales_window = self.active_windows.get("sales_counter")
        if (
            self._is_valid_qt_object(sales_window)
            and hasattr(sales_window, "set_voice_item_add_enabled")
        ):
            sales_window.set_voice_item_add_enabled(enabled)

    def _refresh_sales_preferences(self) -> None:
        sales_window = self.active_windows.get("sales_counter")
        if self._is_valid_qt_object(sales_window) and hasattr(
            sales_window, "refresh_runtime_settings"
        ):
            sales_window.refresh_runtime_settings()
    def open_db_config(self): return self._launch_fresh("db_config", DatabaseHubWidget)
    def open_database_hub(self): return self._launch_fresh("database_hub", DatabaseHubWidget)
    def open_ai_assistant(self):
        return self._launch_fresh(
            "ai_assistant",
            lambda: AIAssistantWidget(db=self.db),
            maximized=True,
        )
    def open_messaging(self):
        return self._launch_fresh(
            "messaging",
            lambda: MessagingWidget(
                db=sqlite3.connect(str(DB_PATH)) if DB_PATH else None,
                parent=self,
            ),
        )

    def _is_valid_qt_object(self, obj) -> bool:
        """Checks if a Qt object is still valid and has not been deleted.
        This helps prevent 'Internal C++ object already deleted' errors."""
        if obj is None:
            return False
        try:
            # Attempt to access a property that would fail on a deleted C++ object
            # Using .parent() is generally safe as it returns None for top-level widgets
            # or if the object is already deleted, it will raise a RuntimeError.
            _ = obj.parent()
            return True
        except RuntimeError:
            return False

    def _has_module_permission(self, permission_key: str) -> bool:
        try:
            return has_module_permission(
                self.db.connection,
                self.user_info.get("id"),
                permission_key,
            )
        except sqlite3.Error:
            LOG.exception(
                "Could not verify dashboard permission %s",
                permission_key,
            )
            return False

    def _deny_module_access(self, module_label: str) -> None:
        QMessageBox.warning(
            self,
            "Access Denied",
            f"Your account does not have permission to access {module_label}.",
        )

    def _close_active_windows(self):
        for window in list(self.active_windows.values()):
            if window is None:
                continue
            connection = getattr(window, "connection", None)
            if isinstance(connection, sqlite3.Connection):
                try:
                    connection.close()
                except Exception:
                    pass
            try:
                # Use _is_valid_qt_object before closing
                if self._is_valid_qt_object(window):
                    window.close()
            except Exception:
                pass
        self.active_windows.clear()

    def _handle_close_session_shutdown(self):
        if not self._has_module_permission("close_session"):
            self._deny_module_access("Close Session")
            return
        if hasattr(self, "stats_timer") and self.stats_timer.isActive():
            self.stats_timer.stop()
        self._perform_auto_backup()
        self._close_active_windows()
        if self.window(): # Check if window still exists before closing
            self.window().close()
        QApplication.instance().quit()

    def _handle_logout(self):
        reply = QMessageBox.question(self, 'Logout Confirmation', 'Are you sure you want to logout?',
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                     QMessageBox.StandardButton.No)

        if reply == QMessageBox.StandardButton.Yes:
            if hasattr(self, "stats_timer") and self.stats_timer.isActive():
                self.stats_timer.stop()
            self._perform_auto_backup()
            self._close_active_windows()
            self.logout_requested.emit()

    def closeEvent(self, event):
        """Ensures timers are stopped and resources are cleaned up on close."""
        if hasattr(self, "stats_timer") and self.stats_timer.isActive():
            self.stats_timer.stop()
        self._close_active_windows()
        event.accept()
        self.deleteLater()

    def _perform_auto_backup(self):
        try:
            backup_dir = Path.home() / "SuperPOS_Backups"
            backup_dir.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_filepath = backup_dir / f"AutoBackup_OnExit_{timestamp}.db"
            if os.path.exists(DB_PATH): shutil.copy(DB_PATH, backup_filepath); print(f"Auto-backup successful: {backup_filepath}")
        except Exception:
            LOG.exception("Auto-backup failed")

    def apply_role(self) -> None:
        display_name = self.user_info.get("display_name", "Unknown")
        if self._is_valid_qt_object(self.login_status):
            self.login_status.setText(f"Login user : {display_name.upper()}")
        
        for label, button in self.module_buttons.items():
            if self._is_valid_qt_object(button):
                permission_key = DASHBOARD_LABEL_PERMISSIONS.get(label)
                permitted = bool(
                    permission_key
                    and self._has_module_permission(permission_key)
                )
                button.setVisible(permitted)
                button.setEnabled(permitted)
        if self._is_valid_qt_object(self.stats_panel):
            self.stats_panel.setVisible(
                self._has_module_permission("cash_flow")
                or self._has_module_permission("performance_reports")
            )
            QTimer.singleShot(0, self._position_assistant_footer)

# --- Main Application Window Shell ---

class MainWindow(QMainWindow):
    """Visual shell that hosts the main dashboard application."""
    logout_requested = Signal()

    def __init__(self, user_info: dict):
        super().__init__()
        self.resize(1400, 850)
        self.setStyleSheet("QMainWindow { background:#F8FAFC; }")

        self.db = sqlite3.connect(str(DB_PATH))
        self.db_manager = DatabaseManager(self.db)
        shop_name = str(self.db_manager.get_setting("shop_name", "SuperPOS") or "SuperPOS").strip()
        self.setWindowTitle(f"{shop_name} | POS System")
        threading.Thread(target=self.db_manager.get_voice_catalog_context, daemon=True).start()
        self.dashboard_widget = MainDashboardView(user_info, db_manager=self.db_manager)
        self.dashboard_widget.logout_requested.connect(self.logout_requested)
        self.dashboard_widget.fullscreen_requested.connect(self.toggle_fullscreen)

        self.stacked_widget = QStackedWidget(self)
        self.stacked_widget.addWidget(self.dashboard_widget)
        self.messaging_widget = MessagingWidget(self.db)
        self.stacked_widget.addWidget(self.messaging_widget)
        self.khata_reminder_scheduler = KhataReminderScheduler(self)
        self.logout_requested.connect(self.khata_reminder_scheduler.stop)
        self.setCentralWidget(self.stacked_widget)

        self.ui_registry = {}
        self.navigation_buttons = {}
        self._refresh_ui_registry()
        self.dashboard_widget.ai_agent.button_requested.connect(self._handle_button_request)
        self.dashboard_widget.ai_agent.ui_action_requested.connect(self._handle_ui_action)

        self.btn_messaging = self.dashboard_widget.module_buttons["MESSAGING"]
        self.btn_messaging.clicked.connect(self.open_messaging)
        self.messaging_widget.back_requested.connect(
            lambda: self.stacked_widget.setCurrentWidget(self.dashboard_widget)
        )

        self._setup_global_shortcuts()

        self.fullscreen_shortcut = QShortcut(QKeySequence("F12"), self)
        self.fullscreen_shortcut.activated.connect(self.toggle_fullscreen)

        for button in self.dashboard_widget.module_buttons.values():
            glow = QGraphicsDropShadowEffect(button); glow.setBlurRadius(22); glow.setOffset(0, 0); glow.setColor(QColor(37, 99, 235, 155))
            button.setGraphicsEffect(glow)

    def _setup_global_shortcuts(self):
        """Register keyboard shortcuts that jump directly to the core POS workflows."""
        self._global_shortcuts = {}
        actions = {
            "F1": lambda: self.dashboard_widget.open_sales_counter(),
            "F2": lambda: self.dashboard_widget.open_ledger(),
            "F3": lambda: self.dashboard_widget.open_stock_manager(),
            "F4": lambda: self.dashboard_widget.open_returns_history(),
        }
        for key_sequence, action in actions.items():
            shortcut = QShortcut(QKeySequence(key_sequence), self)
            shortcut.activated.connect(action)
            self._global_shortcuts[key_sequence] = shortcut

    def open_messaging(self) -> None:
        if not self.dashboard_widget._has_module_permission("messaging"):
            self.dashboard_widget._deny_module_access("Messaging / WhatsApp")
            return
        self.stacked_widget.setCurrentWidget(self.messaging_widget)

    def _refresh_ui_registry(self) -> None:
        controls = {id(button): button for button in self.findChildren(QPushButton)}
        app = QApplication.instance()
        if app is not None:
            for widget in app.allWidgets():
                if isinstance(widget, (QAbstractButton, QLineEdit, QComboBox, QTextEdit, QPlainTextEdit)):
                    controls[id(widget)] = widget

        records = []
        for widget in controls.values():
            if isinstance(widget, QPushButton) and widget.objectName() == "LaunchTile":
                base_name = widget.text().strip() or widget.accessibleName().strip()
            else:
                base_name = widget.objectName().strip() or widget.accessibleName().strip()
                if not base_name and isinstance(widget, QAbstractButton):
                    base_name = widget.text().strip()
                if not base_name:
                    placeholder = getattr(widget, "placeholderText", None)
                    base_name = str(placeholder() if callable(placeholder) else "").strip()
                if not base_name:
                    base_name = type(widget).__name__
            records.append((base_name, widget))

        name_counts = Counter(name for name, _widget in records)
        registry = {}
        for base_name, widget in records:
            target_name = base_name
            if name_counts[base_name] > 1:
                context = []
                top_level = widget.window()
                title = top_level.windowTitle().strip() if top_level is not None else ""
                if title:
                    context.append(title)
                parent = widget.parentWidget()
                parent_names = []
                while parent is not None and parent is not self:
                    parent_name = parent.objectName().strip() or parent.windowTitle().strip()
                    if parent_name:
                        parent_names.append(parent_name)
                    parent = parent.parentWidget()
                context.extend(reversed(parent_names))
                target_name = f"{base_name} [{'/'.join(context) or type(widget).__name__}]"
            duplicate_index = 2
            unique_name = target_name
            while unique_name in registry:
                unique_name = f"{target_name} #{duplicate_index}"
                duplicate_index += 1
            registry[unique_name] = widget

        self.ui_registry = registry
        self.navigation_buttons = {
            button.text().strip() or button.accessibleName().strip(): button
            for button in self.findChildren(QPushButton)
            if button.objectName() == "LaunchTile"
            and (button.text().strip() or button.accessibleName().strip())
        }
        agent = self.dashboard_widget.ai_agent
        agent.set_navigation_button_names(self.navigation_buttons)
        agent.set_ui_action_names(self.ui_registry)

    def _handle_ui_action(self, action: dict) -> None:
        self._refresh_ui_registry()
        target = str(action.get("target", "") or "").strip()
        action_type = str(action.get("action_type", "")).strip().lower()
        if action_type == "send_message":
            messaging_button = self.navigation_buttons.get("MESSAGING")
            if messaging_button is None or not messaging_button.isEnabled():
                self.dashboard_widget.assistant_avatar.show_message("Messaging is not available for this account.")
                return
            messaging_button.click()
            sent, error = self.messaging_widget.send_assistant_message(
                target,
                str(action.get("message_body", "") or ""),
            )
            if not sent:
                self.dashboard_widget.assistant_avatar.show_message(error)
            return

        control = self.ui_registry.get(target)
        if control is None or not control.isEnabled():
            self.dashboard_widget.assistant_avatar.show_message(f"I could not access '{target}'.")
            return

        if action_type == "click" and isinstance(control, QAbstractButton):
            control.click()
            self._refresh_ui_registry()
        elif action_type == "set_text":
            value = str(action.get("value", ""))
            if isinstance(control, QLineEdit):
                control.setText(value)
            elif isinstance(control, QTextEdit):
                control.setPlainText(value)
            elif isinstance(control, QPlainTextEdit):
                control.setPlainText(value)
            elif isinstance(control, QComboBox) and control.isEditable():
                control.setCurrentText(value)

    def _handle_button_request(self, target: str) -> None:
        button = self.navigation_buttons.get(str(target or "").strip())
        if button is not None and button.isEnabled():
            button.click()

    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showMaximized()
            self.dashboard_widget.btn_fullscreen.setText("🗗 Enter Full Screen")
        else:
            self.showFullScreen()
            self.dashboard_widget.btn_fullscreen.setText("🗗 Exit Full Screen")

    def closeEvent(self, event) -> None:
        """Release the database connection owned by the persistent messaging page."""
        self.khata_reminder_scheduler.stop()
        try:
            self.db.close()
        except sqlite3.Error:
            pass
        super().closeEvent(event)

if __name__ == '__main__':
    import sys
    app = QApplication(sys.argv)
    mock_user = {"display_name": "Hamid Zafar", "role": "Admin"}
    window = MainWindow(user_info=mock_user)
    window.show()
    sys.exit(app.exec())
