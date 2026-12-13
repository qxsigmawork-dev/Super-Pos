
import sys
import json
import os
import sqlite3
import threading
from pathlib import Path
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QComboBox, QCheckBox, QGridLayout, QGroupBox,
    QMessageBox, QDialog, QDialogButtonBox, QTabWidget, QFormLayout,
    QTextEdit, QSpinBox, QDoubleSpinBox, QFileDialog, QInputDialog, QProgressBar
)
from PySide6.QtPrintSupport import QPrinterInfo
from PySide6.QtCore import Qt, Signal, QSettings, QThread
from PySide6.QtGui import QFont, QIcon
from utils.db_path_resolver import get_resource_path, get_db_connection
from db_helper import DB_PATH
from utils.theme_manager import apply_theme, save_theme_preference
from services.ai_base_service import attach_db_settings, get_gemini_model_candidates
from services.google_drive_backup import (
    GOOGLE_DRIVE_RECONNECT_REQUIRED,
    describe_google_drive_error,
    get_google_drive_connection_state,
)
from utils.khata_reminders import DEFAULT_KHATA_REMINDER_TEMPLATE, setting_is_enabled
from utils.delete_protection import (
    PIN_ENABLED_SETTING,
    PIN_HASH_SETTING,
    hash_delete_pin,
)
from services.update_service import (
    ChannelRelease,
    ReleaseAsset,
    UpdateError,
    create_database_update_backup,
    download_release_asset,
    get_latest_release,
    is_newer_version,
    launch_windows_updater,
    load_app_metadata,
    select_release_asset,
)

try:
    from google import genai
except Exception:  # pragma: no cover - dependency may be absent
    genai = None


_google_drive_workers = []
_google_drive_workers_lock = threading.Lock()
_update_workers = []
_update_workers_lock = threading.Lock()


def wait_for_google_drive_workers() -> None:
    """Wait for active Drive operations before Qt tears down its worker threads."""
    with _google_drive_workers_lock:
        workers = list(_google_drive_workers)
    for worker in workers:
        if worker.isRunning() and not worker.wait(120000):
            print("Google Drive operation is still running; application shutdown will continue.")


def wait_for_update_workers() -> None:
    """Cancel and join update checks/downloads before Qt tears down worker threads."""
    with _update_workers_lock:
        workers = list(_update_workers)
    for worker in workers:
        if worker.isRunning():
            worker.requestInterruption()
            if not worker.wait(120000):
                print("Update operation is still running; application shutdown will continue.")


def _forget_update_worker(worker) -> None:
    with _update_workers_lock:
        if worker in _update_workers:
            _update_workers.remove(worker)


def _start_update_worker(worker) -> None:
    with _update_workers_lock:
        _update_workers.append(worker)
    worker.finished.connect(lambda active_worker=worker: _forget_update_worker(active_worker))
    worker.finished.connect(worker.deleteLater)
    worker.start()


class ReleaseCheckWorker(QThread):
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, channel: str, parent=None):
        super().__init__(parent)
        self.channel = channel

    def run(self) -> None:
        try:
            self.succeeded.emit(
                get_latest_release(self.channel, self.isInterruptionRequested)
            )
        except UpdateError as error:
            self.failed.emit(str(error))


class ReleaseDownloadWorker(QThread):
    progress = Signal(int, int)
    downloaded = Signal(str)
    failed = Signal(str)

    def __init__(
        self,
        asset: ReleaseAsset,
        destination: Path,
        expected_version: str,
        expected_channel: str,
        parent=None,
    ):
        super().__init__(parent)
        self.asset = asset
        self.destination = destination
        self.expected_version = expected_version
        self.expected_channel = expected_channel

    def run(self) -> None:
        try:
            downloaded = download_release_asset(
                self.asset,
                self.destination,
                expected_version=self.expected_version,
                expected_channel=self.expected_channel,
                progress=lambda received, total: self.progress.emit(
                    received, total or 0
                ),
                is_cancelled=self.isInterruptionRequested,
            )
            self.downloaded.emit(str(downloaded))
        except UpdateError as error:
            self.failed.emit(str(error))


class UpdateInstallWorker(QThread):
    status_changed = Signal(str)
    started_updater = Signal(str)
    failed = Signal(str)

    def __init__(
        self,
        archive_path: Path,
        expected_version: str,
        expected_channel: str,
        parent=None,
    ):
        super().__init__(parent)
        self.archive_path = archive_path
        self.expected_version = expected_version
        self.expected_channel = expected_channel

    def run(self) -> None:
        try:
            if self.isInterruptionRequested():
                raise UpdateError("Update installation was cancelled.")
            self.status_changed.emit("Creating a verified local database backup...")
            backup = create_database_update_backup()
            if self.isInterruptionRequested():
                raise UpdateError(
                    "Update installation was cancelled after the database backup."
                )
            self.status_changed.emit(
                f"Database backup saved to {backup}. Starting Windows updater..."
            )
            launch_windows_updater(
                self.archive_path,
                backup,
                self.expected_version,
                self.expected_channel,
            )
            self.started_updater.emit(str(backup))
        except UpdateError as error:
            self.failed.emit(str(error))


class GoogleDriveBackupWorker(QThread):
    result = Signal(str, bool, str, object)

    def __init__(
        self,
        operation: str,
        credentials_path: str,
        *,
        database_path: str,
        file_id: str = "",
    ):
        super().__init__()
        self.operation = operation
        self.credentials_path = credentials_path
        self.database_path = database_path
        self.file_id = file_id

    def run(self) -> None:
        try:
            from services.google_drive_backup import GoogleDriveBackupService

            service = GoogleDriveBackupService(
                self.credentials_path,
                database_path=self.database_path,
            )
            if self.operation == "connect":
                message = service.connect()
                payload = None
            elif self.operation == "backup":
                message = service.backup_now()
                payload = None
            elif self.operation == "list":
                payload = service.list_backups()
                message = f"Found {len(payload)} Google Drive backup(s)."
            elif self.operation == "restore":
                message = service.restore_backup(self.file_id)
                payload = None
            else:
                raise ValueError(f"Unknown Google Drive operation: {self.operation}")
            self.result.emit(self.operation, True, message, payload)
        except Exception as error:
            category, message = describe_google_drive_error(error)
            self.result.emit(self.operation, False, message, category)


class GeminiTestWorker(QThread):
    """Background thread to validate the configured Gemini API key."""

    finished = Signal(bool, str)

    def __init__(self, raw_key: str):
        super().__init__()
        self.raw_key = raw_key

    def run(self):
        try:
            if not self.raw_key:
                self.finished.emit(False, "Pehle API Key paste karein")
                return
            if genai is None:
                self.finished.emit(False, "Invalid Key / Offline ❌")
                return
            client = genai.Client(api_key=self.raw_key)
            last_error = None
            for model_name in get_gemini_model_candidates():
                try:
                    client.models.generate_content(model=model_name, contents='ping')
                    if hasattr(client, "models"):
                        try:
                            connection = attach_db_settings(get_db_connection())
                            connection.set_setting("gemini_active_model", model_name)
                            connection.close()
                        except Exception:
                            pass
                    self.finished.emit(True, f"Connected Successfully! ✅ Model: {model_name}")
                    return
                except Exception as exc:
                    last_error = exc
            self.finished.emit(False, f"Invalid Key / Offline ❌\n{last_error}")
        except Exception as exc:
            self.finished.emit(False, f"Invalid Key / Offline ❌\n{exc}")

class SystemSettingsWindow(QWidget):
    """
    A comprehensive system settings module.
    Allows configuration of shop metadata, hardware, sales rules, and backups.
    Settings are persisted to a JSON file.
    """
    settings_saved = Signal()
    voice_item_add_toggled = Signal(bool)
    CONFIG_FILE = Path(__file__).resolve().parent.parent / "config.json"

    DEFAULT_SETTINGS = {
        "shop_name": "Business Name",
        "branch_name": "LALAMUSA",
        "phone_numbers": "",
        "address": "",
        "receipt_header": "",
        "receipt_footer": "Goods once sold cannot be returned or exchanged.",
        "thermal_printer_name": "A6S",
        "label_printer": "A6S",
        "thermal_paper_size": "80mm",
        "a5_printer": "HP LaserJet 1018",
        "a5_orientation": "Portrait",
        "print_strategy": "Ask Every Checkout",
        "auto_print_receipt": False,
        "open_cash_drawer": True,
        "scanner_beep": False,
        "default_discount_percent": 0.0,
        "enable_gst": False,
        "gst_percent": 0.0,
        "low_stock_limit": 5,
        "backup_path": str(Path.home() / "SuperPOS_Backups"),
        "backup_frequency": "On Session Close",
        "theme": "Dark Theme",
        "gemini_api_key": "",
        "gemini_active_model": "gemini-3.7-flash",
        "enable_voice_item_add": False,
        "default_billing_mode": "Retail",
        "send_bill_message_on_checkout": False,
        "auto_khata_reminder_enabled": False,
        "default_khata_reminder_days": 7,
        "khata_reminder_template": DEFAULT_KHATA_REMINDER_TEMPLATE,
    }

    def __init__(self, parent=None, db_manager=None, branding_callback=None):
        super().__init__(parent)
        self.db = db_manager
        self.branding_callback = branding_callback
        self._init_ui()
        self._load_settings()

    def _init_ui(self):
        """Initializes the user interface."""
        self.setWindowTitle("System Settings")
        self.setWindowIcon(QIcon(str(get_resource_path("assets/settings.png"))))
        self.setMinimumSize(800, 600)

        main_layout = QVBoxLayout(self)
        
        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setElideMode(Qt.TextElideMode.ElideNone)
        main_layout.addWidget(self.tabs)

        # Create tabs
        self.tabs.addTab(self._create_shop_tab(), "Shop Metadata & Terms")
        self.tabs.addTab(self._create_printer_tab(), "Printing & Hardware")
        self.tabs.addTab(self._create_rules_tab(), "Sales, Tax & Stock Rules")
        self.tabs.addTab(self._create_backup_tab(), "Database & Backup")
        self.tabs.addTab(self._create_ai_tab(), "AI Settings")
        self.tabs.addTab(self._create_additional_settings_tab(), "Additional Settings")
        self.tabs.addTab(self._create_recycle_bin_tab(), "Recycle Bin")
        self.tabs.addTab(self._create_updates_tab(), "Updates")
        self.tabs.addTab(self._create_appearance_tab(), "Appearance")
        
        # Action buttons
        button_layout = QHBoxLayout()
        self.save_btn = QPushButton("Save All Settings")
        self.save_btn.clicked.connect(self._save_settings)
        
        self.reset_btn = QPushButton("Reset to Defaults")
        self.reset_btn.clicked.connect(self._reset_to_defaults)
        
        button_layout.addStretch()
        button_layout.addWidget(self.save_btn)
        button_layout.addWidget(self.reset_btn)
        main_layout.addLayout(button_layout)

    def apply_assistant_action(self, action: dict) -> None:
        if action.get("action") != "navigate_tab":
            return
        target = str(action.get("target", "") or "").strip().lower().replace("-", "_")
        if target not in {"api_keys", "api_key", "ai_settings", "ai"}:
            return
        for index in range(self.tabs.count()):
            tab_name = self.tabs.tabText(index).lower()
            if "ai" in tab_name or "api" in tab_name:
                self.tabs.setCurrentIndex(index)
                return

    def _create_appearance_tab(self):
        """Creates the 'Appearance' tab for theme settings."""
        widget = QWidget()
        layout = QFormLayout(widget)

        self.theme_combo = QComboBox()
        self.theme_combo.addItems(["Dark Theme", "Light Theme"])
        self.theme_combo.currentTextChanged.connect(self._on_theme_changed)

        layout.addRow("Application Theme:", self.theme_combo)
        
        return widget

    def _on_theme_changed(self, theme_name: str) -> None:
        """Apply and persist the selected application theme immediately."""
        normalized = str(theme_name or "").strip().lower().replace(" theme", "")
        if normalized not in {"light", "dark"}:
            normalized = "dark"

        manager_name = f"{normalized.title()} Theme"
        app = QApplication.instance()
        if app is not None:
            apply_theme(app, normalized)

        QSettings("SuperPOS", "SuperPOS").setValue("theme", normalized)
        save_theme_preference(manager_name)

    def _create_shop_tab(self):
        """Creates the 'Shop Metadata' tab."""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        profile_group = QGroupBox("Business Profile")
        profile_layout = QFormLayout(profile_group)
        profile_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        profile_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.shop_name_input = QLineEdit()
        self.branch_name_input = QLineEdit()
        self.phone_numbers_input = QLineEdit()
        self.address_input = QLineEdit()
        self.receipt_header_input = QTextEdit()
        self.receipt_header_input.setFixedHeight(80)
        self.receipt_footer_input = QTextEdit()
        self.receipt_footer_input.setFixedHeight(80)

        profile_layout.addRow("Shop Name:", self.shop_name_input)
        profile_layout.addRow("Tagline / City:", self.branch_name_input)
        profile_layout.addRow("Phone Number:", self.phone_numbers_input)
        profile_layout.addRow("Receipt Footer Note:", self.receipt_footer_input)
        layout.addWidget(profile_group)

        details_group = QGroupBox("Additional Receipt Details")
        details_layout = QFormLayout(details_group)
        details_layout.addRow("Shop Address:", self.address_input)
        details_layout.addRow("Receipt Header Note:", self.receipt_header_input)
        layout.addWidget(details_group)
        layout.addStretch()
        
        return widget

    def _get_active_printer_names(self):
        """Return only printers that are currently online/ready for use."""
        active = []
        try:
            for printer_info in QPrinterInfo.availablePrinters():
                name = (printer_info.printerName() or "").strip()
                if not name:
                    continue
                state_value = getattr(printer_info, "state", None)
                if callable(state_value):
                    state = state_value()
                else:
                    state = state_value
                if state is not None:
                    normalized = str(state).lower()
                    if "offline" in normalized or "error" in normalized or "not available" in normalized:
                        continue
                active.append(name)
        except Exception:
            active = [name for name in QPrinterInfo.availablePrinterNames() if name]
        return active or [name for name in QPrinterInfo.availablePrinterNames() if name]

    def _create_printer_tab(self):
        """Creates the 'Printing & Hardware' tab."""
        widget = QWidget()
        layout = QGridLayout(widget)

        printers = self._get_active_printer_names()

        # Thermal Printer Group
        thermal_group = QGroupBox("Thermal Printer Settings (for Receipts)")
        thermal_layout = QFormLayout(thermal_group)
        self.thermal_printer_combo = QComboBox()
        self.thermal_printer_combo.addItems(printers)
        self.label_printer_combo = QComboBox()
        self.label_printer_combo.addItems(printers)
        self.thermal_paper_size_combo = QComboBox()
        self.thermal_paper_size_combo.addItems(["80mm", "58mm"])
        thermal_layout.addRow("Select Thermal Printer:", self.thermal_printer_combo)
        thermal_layout.addRow("Select Label Printer:", self.label_printer_combo)
        thermal_layout.addRow("Paper Size:", self.thermal_paper_size_combo)

        self.btn_customize_thermal_layout = QPushButton("🎨 Customize Thermal Receipt Layout (Live Preview)")
        self.btn_customize_thermal_layout.clicked.connect(self._open_thermal_designer)
        thermal_layout.addRow("", self.btn_customize_thermal_layout)
        
        # A5 Printer Group
        a5_group = QGroupBox("A5 Page Printer Settings (for Invoices)")
        a5_layout = QFormLayout(a5_group)
        self.a5_printer_combo = QComboBox()
        self.a5_printer_combo.addItems(printers)
        self.a5_orientation_combo = QComboBox()
        self.a5_orientation_combo.addItems(["Portrait", "Landscape"])
        a5_layout.addRow("Select Laser/Inkjet Printer:", self.a5_printer_combo)
        a5_layout.addRow("Page Orientation:", self.a5_orientation_combo)
        
        # Strategy and Peripherals Group
        strategy_group = QGroupBox("Print Strategy & Peripherals")
        strategy_layout = QFormLayout(strategy_group)
        self.print_strategy_combo = QComboBox()
        self.print_strategy_combo.addItems(["Always Thermal", "Always A5", "Ask Every Checkout"])
        self.auto_print_check = QCheckBox("Auto-print receipt after every checkout")
        self.cash_drawer_check = QCheckBox("Send 'Open Cash Drawer' signal after checkout")
        self.scanner_beep_check = QCheckBox("Play beep sound on barcode scan")
        strategy_layout.addRow("Default Print Strategy:", self.print_strategy_combo)
        strategy_layout.addRow(self.auto_print_check)
        strategy_layout.addRow(self.cash_drawer_check)
        strategy_layout.addRow(self.scanner_beep_check)

        layout.addWidget(thermal_group, 0, 0)
        layout.addWidget(a5_group, 0, 1)
        layout.addWidget(strategy_group, 1, 0, 1, 2)

        return widget

    def _create_rules_tab(self):
        """Creates the 'Sales, Tax & Stock Rules' tab."""
        widget = QWidget()
        layout = QFormLayout(widget)

        self.default_discount_spinbox = QDoubleSpinBox()
        self.default_discount_spinbox.setSuffix(" %")
        self.default_discount_spinbox.setRange(0, 100)

        self.enable_gst_check = QCheckBox("Enable Sales Tax / GST calculation on sales")
        self.gst_percent_spinbox = QDoubleSpinBox()
        self.gst_percent_spinbox.setSuffix(" %")
        self.gst_percent_spinbox.setRange(0, 100)
        
        self.low_stock_limit_spinbox = QSpinBox()
        self.low_stock_limit_spinbox.setRange(0, 999)
        self.low_stock_limit_spinbox.setSuffix(" items")

        layout.addRow("Global Default Discount:", self.default_discount_spinbox)
        layout.addRow(self.enable_gst_check)
        layout.addRow("Sales Tax / GST Percentage:", self.gst_percent_spinbox)
        layout.addRow("Global Low Stock Alert Limit (triggers at or below):", self.low_stock_limit_spinbox)
        
        return widget

    def _create_backup_tab(self):
        """Creates the 'Database & Backup' tab."""
        widget = QWidget()
        layout = QVBoxLayout(widget)

        path_layout = QHBoxLayout()
        self.backup_path_input = QLineEdit()
        self.backup_path_input.setReadOnly(True)
        self.backup_path_btn = QPushButton("Browse...")
        self.backup_path_btn.clicked.connect(self._select_backup_path)
        path_layout.addWidget(self.backup_path_input)
        path_layout.addWidget(self.backup_path_btn)

        self.backup_frequency_combo = QComboBox()
        self.backup_frequency_combo.addItems(["On Session Close", "Daily at Night", "Manual Only"])

        local_group = QGroupBox("Local Database Backup")
        local_layout = QFormLayout(local_group)
        local_layout.addRow("Auto-Backup Folder Path:", path_layout)
        local_layout.addRow("Backup Frequency:", self.backup_frequency_combo)
        layout.addWidget(local_group)

        drive_group = QGroupBox("Google Drive Cloud Backup")
        drive_layout = QVBoxLayout(drive_group)
        drive_instructions = QLabel(
            "Choose your Google OAuth Desktop credentials.json file. "
            "The backup contains all POS database data; your account token is saved locally "
            "in your Windows user profile."
        )
        drive_instructions.setWordWrap(True)
        drive_layout.addWidget(drive_instructions)

        self.google_drive_credentials_input = QLineEdit()
        self.google_drive_credentials_input.setReadOnly(True)
        self.google_drive_credentials_input.setPlaceholderText("No credentials.json selected")
        credentials_row = QHBoxLayout()
        credentials_row.addWidget(self.google_drive_credentials_input)
        self.google_drive_connect_button = QPushButton("Connect Google Drive")
        self.google_drive_connect_button.clicked.connect(self._connect_google_drive)
        credentials_row.addWidget(self.google_drive_connect_button)
        drive_layout.addLayout(credentials_row)

        self.google_drive_status_label = QLabel("Google Drive is not connected.")
        self.google_drive_status_label.setWordWrap(True)
        self.google_drive_status_label.setStyleSheet("color: #475569; font-weight: 600;")
        drive_layout.addWidget(self.google_drive_status_label)

        self.google_drive_auto_backup_check = QCheckBox(
            "Auto-backup on app exit"
        )
        self.google_drive_auto_backup_check.toggled.connect(
            self._save_google_drive_auto_backup_setting
        )
        drive_layout.addWidget(self.google_drive_auto_backup_check)

        drive_actions = QHBoxLayout()
        self.google_drive_backup_button = QPushButton("Backup Now")
        self.google_drive_backup_button.clicked.connect(self._backup_google_drive_now)
        self.google_drive_restore_button = QPushButton("Restore Backup")
        self.google_drive_restore_button.clicked.connect(self._choose_google_drive_restore)
        drive_actions.addWidget(self.google_drive_backup_button)
        drive_actions.addWidget(self.google_drive_restore_button)
        drive_layout.addLayout(drive_actions)
        layout.addWidget(drive_group)
        layout.addStretch()

        return widget

    def _get_google_drive_setting(self, key: str, default: str = "") -> str:
        if self.db is not None and hasattr(self.db, "get_setting"):
            value = self.db.get_setting(key, default)
            return default if value is None else str(value)
        connection = get_db_connection()
        try:
            row = connection.execute(
                "SELECT value FROM app_settings WHERE key = ?", (key,)
            ).fetchone()
            return default if row is None or row[0] is None else str(row[0])
        except sqlite3.OperationalError as error:
            if "no such table" in str(error).lower():
                return default
            raise
        finally:
            connection.close()

    def _set_google_drive_setting(self, key: str, value: str) -> None:
        if self.db is not None and hasattr(self.db, "set_setting"):
            self.db.set_setting(key, value)
            return
        connection = get_db_connection()
        try:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS app_settings "
                "(key TEXT PRIMARY KEY, value TEXT)"
            )
            connection.execute(
                "INSERT INTO app_settings(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            connection.commit()
        finally:
            connection.close()

    def _load_google_drive_settings(self) -> None:
        from services.google_drive_backup import get_google_drive_token_path

        credentials_path = self._get_google_drive_setting(
            "google_drive_credentials_path"
        )
        self.google_drive_credentials_input.setText(credentials_path)
        auto_backup = self._get_google_drive_setting(
            "google_drive_auto_backup_on_exit", "false"
        ).strip().lower() in {"1", "true", "yes", "on"}
        self.google_drive_auto_backup_check.setChecked(auto_backup)
        last_backup_status = self._get_google_drive_setting(
            "google_drive_last_backup_status"
        )
        account_email = self._get_google_drive_setting("google_drive_account_email")
        state, detail = get_google_drive_connection_state(
            get_google_drive_token_path()
        )
        if self._get_google_drive_setting(
            GOOGLE_DRIVE_RECONNECT_REQUIRED
        ).strip().lower() in {"1", "true", "yes", "on"}:
            state = "reconnect"
            detail = (
                "Google Drive rejected the saved authorization. Reconnect your account."
            )
        if state == "connected":
            connection_message = (
                f"Connected to Google Drive as {account_email}."
                if account_email
                else "Google Drive token is valid. Connect to verify the account."
            )
            status_color = "#15803D"
        elif state == "reconnect":
            connection_message = f"Google Drive needs reconnection: {detail}"
            status_color = "#B91C1C"
        elif state == "unavailable":
            connection_message = f"Google Drive connection could not be checked: {detail}"
            status_color = "#B45309"
        else:
            connection_message = "Google Drive is not connected."
            status_color = "#475569"
        if last_backup_status:
            connection_message += f" Last backup: {last_backup_status}"
            if any(
                marker in last_backup_status.lower()
                for marker in ("failed", "not configured", "timed out")
            ):
                status_color = "#B91C1C"
        self.google_drive_status_label.setText(connection_message)
        self.google_drive_status_label.setStyleSheet(
            f"color: {status_color}; font-weight: 700;"
        )

    def _save_google_drive_auto_backup_setting(self, enabled: bool) -> None:
        try:
            self._set_google_drive_setting(
                "google_drive_auto_backup_on_exit", str(enabled).lower()
            )
        except Exception as error:
            self.google_drive_status_label.setText(
                f"Could not save auto-backup setting: {error}"
            )
            self.google_drive_status_label.setStyleSheet(
                "color: #B91C1C; font-weight: 700;"
            )

    def _connect_google_drive(self) -> None:
        credentials_path = self.google_drive_credentials_input.text().strip()
        if not credentials_path or not Path(credentials_path).is_file():
            credentials_path, _ = QFileDialog.getOpenFileName(
                self,
                "Select Google OAuth Desktop credentials.json",
                str(Path.home()),
                "JSON files (credentials.json *.json)",
            )
        if not credentials_path:
            return
        try:
            self._set_google_drive_setting(
                "google_drive_credentials_path", credentials_path
            )
        except Exception as error:
            QMessageBox.critical(
                self, "Google Drive", f"Could not save the credentials file path:\n{error}"
            )
            return
        self.google_drive_credentials_input.setText(credentials_path)
        self._start_google_drive_operation("connect")

    def _backup_google_drive_now(self) -> None:
        self._start_google_drive_operation("backup")

    def _choose_google_drive_restore(self) -> None:
        self._start_google_drive_operation("list")

    def _start_google_drive_operation(self, operation: str, *, file_id: str = "") -> None:
        credentials_path = self.google_drive_credentials_input.text().strip()
        if not credentials_path:
            credentials_path = self._get_google_drive_setting(
                "google_drive_credentials_path"
            )
        needs_oauth_client = operation == "connect"
        if needs_oauth_client and not credentials_path:
            QMessageBox.warning(
                self,
                "Google Drive Not Connected",
                "Select credentials.json and connect your Google Drive account first.",
            )
            return

        buttons = (
            self.google_drive_connect_button,
            self.google_drive_backup_button,
            self.google_drive_restore_button,
        )
        for button in buttons:
            button.setEnabled(False)
        self.google_drive_status_label.setText(
            "Connecting to Google Drive..." if operation == "connect"
            else "Working with Google Drive..."
        )
        self.google_drive_status_label.setStyleSheet(
            "color: #2563EB; font-weight: 600;"
        )

        worker = GoogleDriveBackupWorker(
            operation,
            credentials_path,
            database_path=DB_PATH,
            file_id=file_id,
        )
        worker.setParent(self)
        self._google_drive_worker = worker
        with _google_drive_workers_lock:
            _google_drive_workers.append(worker)
        worker.result.connect(self._handle_google_drive_result)
        worker.finished.connect(
            lambda current=worker: SystemSettingsWindow._release_google_drive_worker(current)
        )
        worker.start()

    @staticmethod
    def _release_google_drive_worker(worker: GoogleDriveBackupWorker) -> None:
        with _google_drive_workers_lock:
            if worker in _google_drive_workers:
                _google_drive_workers.remove(worker)
        worker.deleteLater()

    def _handle_google_drive_result(
        self,
        operation: str,
        success: bool,
        message: str,
        payload: object,
    ) -> None:
        message = message if isinstance(message, str) else ""
        if success and operation == "connect" and not message.strip():
            success = False
            message = "Google Drive did not return a connected account email."
            payload = "api"
        if not message.strip():
            message = (
                "Google Drive operation completed without a status message."
                if success
                else "No additional error details were returned."
            )
        for button in (
            self.google_drive_connect_button,
            self.google_drive_backup_button,
            self.google_drive_restore_button,
        ):
            button.setEnabled(True)

        if not success:
            status = f"Google Drive operation failed: {message}"
            self.google_drive_status_label.setText(status)
            self.google_drive_status_label.setStyleSheet(
                "color: #B91C1C; font-weight: 700;"
            )
            if payload == "authorization":
                try:
                    self._set_google_drive_setting(
                        GOOGLE_DRIVE_RECONNECT_REQUIRED, "true"
                    )
                except Exception as error:
                    status += f"\nReconnection status could not be saved: {error}"
                    self.google_drive_status_label.setText(status)
            if operation == "backup":
                try:
                    self._set_google_drive_setting(
                        "google_drive_last_backup_status", f"Backup failed: {message}"
                    )
                except Exception as error:
                    self.google_drive_status_label.setText(
                        f"{self.google_drive_status_label.text()}\n"
                        f"Could not save status: {error}"
                    )
            QMessageBox.warning(self, "Google Drive", status)
            return

        if operation == "list":
            backups = (
                [item for item in payload if isinstance(item, dict)]
                if isinstance(payload, list)
                else []
            )
            if not backups:
                self.google_drive_status_label.setText("No Google Drive backups were found.")
                self.google_drive_status_label.setStyleSheet(
                    "color: #475569; font-weight: 600;"
                )
                return
            labels = [
                str(item.get("name") or "Unnamed backup") for item in backups
            ]
            selected, accepted = QInputDialog.getItem(
                self, "Restore Google Drive Backup", "Choose a backup:", labels, 0, False
            )
            if not accepted:
                self.google_drive_status_label.setText(
                    "Restore cancelled. No database changes were made."
                )
                return
            selected_backup = backups[labels.index(selected)]
            file_id = selected_backup.get("id")
            if not isinstance(file_id, str) or not file_id.strip():
                self.google_drive_status_label.setText(
                    "The selected Google Drive backup has no valid file ID."
                )
                QMessageBox.warning(
                    self,
                    "Google Drive",
                    self.google_drive_status_label.text(),
                )
                return
            confirmation = QMessageBox.question(
                self,
                "Confirm Database Restore",
                "Restoring this backup replaces the current POS data. "
                "A local safety copy will be created first, and Google Drive connection "
                "settings will be kept. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if confirmation == QMessageBox.StandardButton.Yes:
                self._start_google_drive_operation(
                    "restore", file_id=file_id.strip()
                )
            else:
                self.google_drive_status_label.setText(
                    "Restore cancelled. No database changes were made."
                )
            return

        if operation == "connect":
            try:
                self._set_google_drive_setting("google_drive_account_email", message)
                self._set_google_drive_setting(
                    GOOGLE_DRIVE_RECONNECT_REQUIRED, "false"
                )
            except Exception as error:
                self.google_drive_status_label.setText(
                    f"Connected as {message}, but account status could not be saved: {error}"
                )
                self.google_drive_status_label.setStyleSheet(
                    "color: #B91C1C; font-weight: 700;"
                )
                return
            message = f"Connected to Google Drive as {message}."
        elif operation in {"list", "backup", "restore"}:
            try:
                self._set_google_drive_setting(
                    GOOGLE_DRIVE_RECONNECT_REQUIRED, "false"
                )
            except Exception as error:
                QMessageBox.warning(
                    self,
                    "Google Drive",
                    f"Drive access succeeded, but reconnect status could not be cleared: {error}",
                )

        self.google_drive_status_label.setText(message)
        self.google_drive_status_label.setStyleSheet(
            "color: #15803D; font-weight: 700;"
        )
        if operation == "backup":
            try:
                self._set_google_drive_setting(
                    "google_drive_last_backup_status", message
                )
            except Exception as error:
                self.google_drive_status_label.setText(
                    f"{message}\nCould not save status: {error}"
                )
        if operation == "restore":
            if self.db is not None and hasattr(self.db, "invalidate_catalog_cache"):
                self.db.invalidate_catalog_cache()
            self.settings_saved.emit()

    def closeEvent(self, event) -> None:
        app = QApplication.instance()
        if app is not None:
            with _google_drive_workers_lock:
                workers = list(_google_drive_workers)
            for worker in workers:
                if worker.parent() is self:
                    worker.setParent(app)
            with _update_workers_lock:
                update_workers = list(_update_workers)
            for worker in update_workers:
                if worker.parent() is self:
                    worker.requestInterruption()
                    worker.setParent(app)
        if hasattr(self, "recycle_bin_widget"):
            self.recycle_bin_widget.close()
        if getattr(self, "_owns_recycle_bin_db", False):
            self._recycle_bin_db.connection.close()
            self._owns_recycle_bin_db = False
        event.accept()


    def _create_ai_tab(self):
        """Creates the AI settings tab."""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(12, 12, 12, 12)

        ai_group = QGroupBox("🤖 Google Gemini AI Settings")
        ai_layout = QFormLayout(ai_group)

        self.txt_gemini_key = QLineEdit()
        self.txt_gemini_key.setEchoMode(QLineEdit.Password)
        self.txt_gemini_key.setPlaceholderText("Enter Gemini API key")

        key_row = QHBoxLayout()
        key_row.addWidget(self.txt_gemini_key)
        self.btn_toggle_key_vis = QPushButton("Show")
        self.btn_toggle_key_vis.clicked.connect(self._toggle_gemini_key_visibility)
        key_row.addWidget(self.btn_toggle_key_vis)

        self.ai_status_label = QLabel("Not tested yet")
        self.ai_status_label.setStyleSheet("color: #475569; font-weight: 600;")

        self.btn_test_ai = QPushButton("Test Connection")
        self.btn_test_ai.clicked.connect(self._test_gemini_connection)

        self.gemini_help_label = QLabel("Get your free API key from aistudio.google.com")
        self.gemini_help_label.setStyleSheet("color: #2563EB; font-size: 11px; font-weight: 600;")

        ai_layout.addRow("Gemini API Key:", key_row)
        ai_layout.addRow(self.gemini_help_label)
        ai_layout.addRow("", self.btn_test_ai)
        ai_layout.addRow("Status:", self.ai_status_label)

        layout.addWidget(ai_group)
        layout.addStretch()
        return widget

    def _create_additional_settings_tab(self):
        """Create sales preferences and automated Khata reminder settings."""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(14)

        sales_group = QGroupBox("Sales Counter")
        sales_layout = QFormLayout(sales_group)
        self.default_billing_mode_combo = QComboBox()
        self.default_billing_mode_combo.addItems(["Retail", "Wholesale"])
        self.enable_voice_item_add_check = QCheckBox(
            "Enable AI Voice Item Add in the Sales Counter"
        )
        self.enable_voice_item_add_check.toggled.connect(
            self.voice_item_add_toggled.emit
        )
        self.send_bill_message_on_checkout_check = QCheckBox(
            "Send bill message to customer on checkout"
        )
        sales_layout.addRow("Default Pricing Mode:", self.default_billing_mode_combo)
        sales_layout.addRow(self.enable_voice_item_add_check)
        sales_layout.addRow(self.send_bill_message_on_checkout_check)

        help_label = QLabel(
            "When enabled, the Sales Counter shows a voice-order control. "
            "Checkout messages are queued only when a valid customer phone number is available."
        )
        help_label.setWordWrap(True)
        help_label.setStyleSheet("color: #475569; font-weight: 400;")
        layout.addWidget(sales_group)
        layout.addWidget(help_label)

        khata_group = QGroupBox("Auto WhatsApp Khata Reminders")
        khata_layout = QFormLayout(khata_group)
        self.auto_khata_reminder_enabled_check = QCheckBox(
            "Enable automatic WhatsApp reminders for eligible Khata customers"
        )
        self.default_khata_reminder_days_spinbox = QSpinBox()
        self.default_khata_reminder_days_spinbox.setRange(1, 90)
        self.default_khata_reminder_days_spinbox.setSuffix(" days")
        self.khata_reminder_template_input = QTextEdit()
        self.khata_reminder_template_input.setFixedHeight(110)
        self.khata_reminder_template_input.setPlaceholderText(
            "Use {customer_name}, {balance}, and {shop_name}"
        )
        khata_layout.addRow(self.auto_khata_reminder_enabled_check)
        khata_layout.addRow(
            "Default reminder interval:",
            self.default_khata_reminder_days_spinbox,
        )
        khata_layout.addRow(
            "Message template:",
            self.khata_reminder_template_input,
        )
        template_help = QLabel(
            "Per-customer reminders are off by default. Customers can opt in and "
            "optionally override this interval in their Khata account."
        )
        template_help.setWordWrap(True)
        template_help.setStyleSheet("color: #475569; font-weight: 400;")
        khata_layout.addRow(template_help)
        layout.addWidget(khata_group)

        layout.addStretch()
        return widget

    def _create_recycle_bin_tab(self):
        """Create the 30-day restore view and its Delete PIN controls."""
        from views.recycle_bin_window import RecycleBinWindow

        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(12, 12, 12, 12)
        recycle_db = self.db
        self._owns_recycle_bin_db = recycle_db is None or not hasattr(
            recycle_db, "connection"
        )
        if self._owns_recycle_bin_db:
            from database.db_manager import DatabaseManager
            recycle_db = DatabaseManager(get_db_connection())
        self._recycle_bin_db = recycle_db
        self.recycle_bin_widget = RecycleBinWindow(db_manager=recycle_db, parent=widget)
        layout.addWidget(self.recycle_bin_widget, 3)
        layout.addWidget(self._create_delete_protection_group(), 1)
        return widget

    def _create_delete_protection_group(self):
        group = QGroupBox("Delete Protection")
        delete_layout = QFormLayout(group)
        self.delete_pin_enabled_check = QCheckBox(
            "Require Delete PIN before moving protected records to the Recycle Bin"
        )
        self.delete_pin_input = QLineEdit()
        self.delete_pin_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.delete_pin_input.setMaxLength(12)
        self.delete_pin_input.setPlaceholderText("Leave blank to keep the current PIN")
        self.delete_pin_confirm_input = QLineEdit()
        self.delete_pin_confirm_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.delete_pin_confirm_input.setMaxLength(12)
        self.delete_pin_confirm_input.setPlaceholderText("Re-enter new PIN")
        delete_layout.addRow(self.delete_pin_enabled_check)
        delete_layout.addRow("New Delete PIN (4-12 digits):", self.delete_pin_input)
        delete_layout.addRow("Confirm New PIN:", self.delete_pin_confirm_input)
        delete_help = QLabel(
            "PINs are stored as salted PBKDF2 hashes. PIN verification is disabled by default; "
            "when enabled, supported delete actions ask for the PIN before deletion."
        )
        delete_help.setWordWrap(True)
        delete_layout.addRow(delete_help)
        return group

    def _create_updates_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(12, 12, 12, 12)

        version_group = QGroupBox("Application Update Channel")
        version_layout = QFormLayout(version_group)
        try:
            app_metadata = load_app_metadata()
            self._current_app_version = app_metadata.version
            self._update_channel = app_metadata.channel
            version_text = self._current_app_version
            if not getattr(sys, "frozen", False):
                version_text += " (development build)"
        except UpdateError as error:
            self._current_app_version = None
            self._update_channel = "main"
            version_text = "Unavailable"
            self._version_load_error = str(error)
        else:
            self._version_load_error = ""
        self.app_version_label = QLabel(version_text)
        self.update_channel_label = QLabel(self._update_channel)
        self.latest_release_version_label = QLabel("Not checked")
        self.latest_release_version_label.setTextFormat(Qt.TextFormat.PlainText)
        version_layout.addRow("Current app version:", self.app_version_label)
        version_layout.addRow("Update channel:", self.update_channel_label)
        version_layout.addRow("Latest matching release:", self.latest_release_version_label)
        layout.addWidget(version_group)

        self.release_notes_edit = QTextEdit()
        self.release_notes_edit.setReadOnly(True)
        self.release_notes_edit.setPlaceholderText(
            "Release notes from the latest matching channel release will appear here."
        )
        self.release_notes_edit.setMinimumHeight(190)
        layout.addWidget(self.release_notes_edit, 1)

        controls = QHBoxLayout()
        self.check_updates_button = QPushButton("Check for Update")
        self.check_updates_button.clicked.connect(self._check_for_updates)
        self.install_update_button = QPushButton("Install Update")
        self.install_update_button.setVisible(False)
        self.install_update_button.clicked.connect(self._install_available_update)
        controls.addWidget(self.check_updates_button)
        controls.addWidget(self.install_update_button)
        controls.addStretch()
        layout.addLayout(controls)

        self.update_progress_bar = QProgressBar()
        self.update_progress_bar.setRange(0, 100)
        self.update_progress_bar.setValue(0)
        self.update_progress_bar.setVisible(False)
        layout.addWidget(self.update_progress_bar)

        initial_status = self._version_load_error or (
            f"This build checks only published {self._update_channel}-v* releases from "
            "qxsigmawork-dev/Super-Pos."
        )
        self.update_status_label = QLabel(initial_status)
        self.update_status_label.setWordWrap(True)
        self.update_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.update_status_label.setStyleSheet("color: #475569; font-weight: 600;")
        layout.addWidget(self.update_status_label)

        self._latest_channel_release: ChannelRelease | None = None
        self._downloaded_update_archive: Path | None = None
        return widget

    def _check_for_updates(self):
        self.check_updates_button.setEnabled(False)
        self.install_update_button.setVisible(False)
        self.latest_release_version_label.setText("Checking...")
        self.release_notes_edit.clear()
        self.update_progress_bar.setRange(0, 0)
        self.update_progress_bar.setVisible(True)
        self.update_status_label.setText(
            f"Checking GitHub Releases for {self._update_channel}-v* tags only..."
        )

        worker = ReleaseCheckWorker(self._update_channel, self)
        worker.succeeded.connect(self._handle_release_check)
        worker.failed.connect(self._handle_release_check_error)
        _start_update_worker(worker)

    def _handle_release_check(self, release):
        self.check_updates_button.setEnabled(True)
        self.update_progress_bar.setVisible(False)
        if release is None:
            self._latest_channel_release = None
            self.latest_release_version_label.setText("No matching release found")
            self.release_notes_edit.setPlainText(
                f"No published release with a valid {self._update_channel}-v* tag was found."
            )
            self.update_status_label.setText("No matching update is available.")
            return

        self._latest_channel_release = release
        selected_asset = None
        if self._current_app_version is not None:
            selected_asset = select_release_asset(
                release,
                self._current_app_version,
            )
        self.latest_release_version_label.setText(
            f"{release.version} ({release.tag_name})"
        )
        self.release_notes_edit.setPlainText(
            release.notes or "This release does not include release notes."
        )
        if self._current_app_version is None:
            self.update_status_label.setText(
                f"Found {release.tag_name}, but the installed app version is invalid: "
                f"{self._version_load_error}"
            )
            return

        try:
            update_available = is_newer_version(
                release.version,
                self._current_app_version,
            )
        except UpdateError as error:
            self.update_status_label.setText(str(error))
            return
        if not update_available:
            self.install_update_button.setVisible(False)
            self.update_status_label.setText(
                "This installation is already at the latest matching version."
            )
            return

        self.install_update_button.setVisible(True)
        can_install = (
            selected_asset is not None
            and os.name == "nt"
            and getattr(sys, "frozen", False)
        )
        self.install_update_button.setEnabled(can_install)
        if selected_asset is None:
            self.update_status_label.setText(
                "A newer matching release exists, but it has no full release ZIP "
                "or patch for this installed version."
            )
        elif not can_install:
            self.update_status_label.setText(
                "A newer matching release is available. Install is enabled in the "
                "packaged Windows application."
            )
        else:
            if selected_asset.base_version is not None:
                self.install_update_button.setText("Install Patch Update")
                update_description = (
                    f"A small patch for version {selected_asset.base_version} is "
                    "available. "
                )
            else:
                self.install_update_button.setText("Install Update")
                update_description = "A full release package is available. "
            self.update_status_label.setText(
                update_description
                + "Choose Install to download it, back up the database, and apply it."
            )

    def _handle_release_check_error(self, message: str):
        self.check_updates_button.setEnabled(True)
        self.update_progress_bar.setVisible(False)
        self.latest_release_version_label.setText("Check failed")
        self.update_status_label.setText(message)

    def _install_available_update(self):
        release = self._latest_channel_release
        asset = (
            select_release_asset(release, self._current_app_version)
            if release is not None and self._current_app_version is not None
            else None
        )
        if release is None or asset is None:
            self.update_status_label.setText("No installable matching release is selected.")
            return
        package_type = "patch" if asset.base_version is not None else "full"
        answer = QMessageBox.question(
            self,
            "Install Application Update",
            f"Download and install this {self._update_channel} {package_type} update? "
            "A verified local database backup will be created before application "
            "files are replaced.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        local_app_data = Path(
            os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        )
        download_directory = local_app_data / "SuperPOS" / "updates"
        archive_path = download_directory / (
            f"SuperPOS_{self._update_channel}_v{release.version}_{package_type}.zip"
        )
        try:
            download_directory.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self.update_status_label.setText(
                f"Could not create the update download folder: {error}"
            )
            return

        self._downloaded_update_archive = None
        self.install_update_button.setEnabled(False)
        self.check_updates_button.setEnabled(False)
        self.update_progress_bar.setRange(0, 0)
        self.update_progress_bar.setVisible(True)
        self.update_status_label.setText(
            f"Downloading {asset.name} from {release.tag_name}..."
        )
        worker = ReleaseDownloadWorker(
            asset,
            archive_path,
            release.version,
            self._update_channel,
            self,
        )
        worker.progress.connect(self._handle_update_download_progress)
        worker.downloaded.connect(self._handle_update_downloaded)
        worker.failed.connect(self._handle_update_download_error)
        _start_update_worker(worker)

    def _handle_update_download_progress(self, received: int, total: int):
        if total <= 0:
            self.update_progress_bar.setRange(0, 0)
            self.update_status_label.setText(
                f"Downloaded {received / (1024 * 1024):.1f} MB..."
            )
            return
        percent = min(100, int(received * 100 / total))
        self.update_progress_bar.setRange(0, 100)
        self.update_progress_bar.setValue(percent)
        self.update_status_label.setText(
            f"Downloading update: {percent}% "
            f"({received / (1024 * 1024):.1f} / {total / (1024 * 1024):.1f} MB)"
        )

    def _handle_update_downloaded(self, archive_name: str):
        self._downloaded_update_archive = Path(archive_name)
        self.update_progress_bar.setRange(0, 100)
        self.update_progress_bar.setValue(100)
        self.update_status_label.setText(
            "Download complete. Creating and verifying the local database backup..."
        )
        release = self._latest_channel_release
        if release is None:
            self._handle_update_install_error(
                "The selected channel release is no longer available."
            )
            return
        worker = UpdateInstallWorker(
            self._downloaded_update_archive,
            release.version,
            self._update_channel,
            self,
        )
        worker.status_changed.connect(self.update_status_label.setText)
        worker.started_updater.connect(self._handle_updater_started)
        worker.failed.connect(self._handle_update_install_error)
        _start_update_worker(worker)

    def _handle_update_download_error(self, message: str):
        self.update_progress_bar.setVisible(False)
        self.check_updates_button.setEnabled(True)
        self.install_update_button.setEnabled(True)
        self.update_status_label.setText(message)

    def _handle_updater_started(self, backup_path: str):
        self.update_status_label.setText(
            f"Update helper started. Database backup: {backup_path}. "
            "SuperPOS will close and relaunch after installation."
        )
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _handle_update_install_error(self, message: str):
        self.update_progress_bar.setVisible(False)
        self.check_updates_button.setEnabled(True)
        self.install_update_button.setEnabled(True)
        self.update_status_label.setText(message)
        QMessageBox.critical(self, "Update Failed", message)

    def _open_thermal_designer(self):
        """Open the live thermal receipt designer from the printer settings section."""
        try:
            from views.thermal_designer_dialog import ThermalReceiptDesigner
            dialog = ThermalReceiptDesigner(self.db if hasattr(self, "db") else None, parent=self)
            dialog.exec()
        except Exception as exc:  # pragma: no cover - UI-only fallback
            QMessageBox.critical(self, "Thermal Designer Error", f"Unable to open thermal designer: {exc}")

    def _toggle_gemini_key_visibility(self):
        if self.txt_gemini_key.echoMode() == QLineEdit.Password:
            self.txt_gemini_key.setEchoMode(QLineEdit.Normal)
            self.btn_toggle_key_vis.setText("Hide")
        else:
            self.txt_gemini_key.setEchoMode(QLineEdit.Password)
            self.btn_toggle_key_vis.setText("Show")

    def _test_gemini_connection(self):
        raw_key = self.txt_gemini_key.text().strip().strip('"').strip("'")

        if not raw_key:
            self.ai_status_label.setText("Pehle API Key paste karein")
            self.ai_status_label.setStyleSheet("color: #B91C1C; font-weight: 700;")
            QMessageBox.warning(self, "API Key Missing", "Pehle API Key paste karein.")
            return

        self.btn_test_ai.setEnabled(False)
        self.ai_status_label.setText("Testing...")
        self.ai_status_label.setStyleSheet("color: #2563EB; font-weight: 600;")

        self.gemini_worker = GeminiTestWorker(raw_key)
        self.gemini_worker.finished.connect(self._handle_ai_test_result)
        self.gemini_worker.finished.connect(self.gemini_worker.deleteLater)
        self.gemini_worker.start()

    def _handle_ai_test_result(self, success: bool, message: str):
        self.btn_test_ai.setEnabled(True)
        self.ai_status_label.setText(message)
        if success:
            self.ai_status_label.setStyleSheet("color: #15803D; font-weight: 700;")
            raw_key = self.txt_gemini_key.text().strip().strip('"').strip("'")
            try:
                connection = attach_db_settings(get_db_connection())
                connection.set_setting("gemini_api_key", raw_key)
                connection.close()
                self.txt_gemini_key.setText(raw_key)
            except Exception:
                pass
        else:
            self.ai_status_label.setStyleSheet("color: #B91C1C; font-weight: 700;")

    def _apply_stylesheet(self):
        """Applies the Navy Blue theme stylesheet matching main application."""
        self.setFont(QFont('Segoe UI', 10))
        stylesheet = """
            SystemSettingsWindow, QDialog {
                background-color: #F8FAFC;
                color: #0F172A;
            }
            QTabWidget::pane {
                border: 2px solid #E2E8F0;
                border-top: 0px;
                background-color: #FFFFFF;
            }
            QTabBar::tab {
                background: #F1F5F9;
                border: 2px solid #E2E8F0;
                border-bottom: 0px;
                min-width: 105px;
                padding: 8px 12px;
                font-weight: 700;
                color: #475569;
            }
            QTabBar::tab:selected {
                background: #1E3A8A;
                color: #FFFFFF;
                border-bottom: 2px solid #1E3A8A;
            }
            QTabBar::tab:!selected {
                margin-top: 4px;
                background: #F1F5F9;
            }
            QGroupBox {
                background-color: transparent;
                border: 1px solid #E2E8F0;
                border-radius: 8px;
                margin-top: 10px;
                font-weight: 700;
                color: #0F172A;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top left;
                padding: 0 10px;
                margin-left: 10px;
            }
            QLabel {
                font-weight: 600;
                padding-top: 5px;
                color: #0F172A;
            }
            QLineEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {
                background-color: #FFFFFF;
                border: 1px solid #94A3B8;
                border-radius: 4px;
                padding: 5px;
                color: #0F172A;
                font-weight: 600;
            }
            QLineEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
                border: 2px solid #2563EB;
            }
            QPushButton {
                background-color: #1E3A8A;
                color: #FFFFFF;
                border: none;
                padding: 10px;
                border-radius: 5px;
                font-weight: 700;
            }
            QPushButton:hover {
                background-color: #2563EB;
            }
            QCheckBox {
                spacing: 10px;
                color: #0F172A;
            }
            QMessageBox {
                background-color: #F8FAFC;
            }
        """
        self.setStyleSheet(stylesheet)

    def _select_backup_path(self):
        """Opens a dialog to select a directory for backups."""
        path = QFileDialog.getExistingDirectory(self, "Select Backup Folder", self.backup_path_input.text())
        if path:
            self.backup_path_input.setText(path)
            
    def _gather_current_settings(self):
        """Gathers all settings from the UI into a dictionary."""
        return {
            "shop_name": self.shop_name_input.text(),
            "branch_name": self.branch_name_input.text(),
            "phone_numbers": self.phone_numbers_input.text(),
            "address": self.address_input.text(),
            "receipt_header": self.receipt_header_input.toPlainText(),
            "receipt_footer": self.receipt_footer_input.toPlainText(),
            "thermal_printer_name": self.thermal_printer_combo.currentText(),
            "label_printer": self.label_printer_combo.currentText(),
            "thermal_paper_size": self.thermal_paper_size_combo.currentText(),
            "a5_printer": self.a5_printer_combo.currentText(),
            "a5_orientation": self.a5_orientation_combo.currentText(),
            "print_strategy": self.print_strategy_combo.currentText(),
            "auto_print_receipt": self.auto_print_check.isChecked(),
            "open_cash_drawer": self.cash_drawer_check.isChecked(),
            "scanner_beep": self.scanner_beep_check.isChecked(),
            "default_discount_percent": self.default_discount_spinbox.value(),
            "enable_gst": self.enable_gst_check.isChecked(),
            "gst_percent": self.gst_percent_spinbox.value(),
            "low_stock_limit": self.low_stock_limit_spinbox.value(),
            "backup_path": self.backup_path_input.text(),
            "backup_frequency": self.backup_frequency_combo.currentText(),
            "theme": self.theme_combo.currentText(),
            "gemini_api_key": self.txt_gemini_key.text().strip() if hasattr(self, "txt_gemini_key") else "",
            "gemini_active_model": self._active_model_name() if hasattr(self, "_active_model_name") else "gemini-3.7-flash",
            "enable_voice_item_add": self.enable_voice_item_add_check.isChecked(),
            "default_billing_mode": self.default_billing_mode_combo.currentText(),
            "send_bill_message_on_checkout": self.send_bill_message_on_checkout_check.isChecked(),
            "auto_khata_reminder_enabled": self.auto_khata_reminder_enabled_check.isChecked(),
            "default_khata_reminder_days": self.default_khata_reminder_days_spinbox.value(),
            "khata_reminder_template": self.khata_reminder_template_input.toPlainText().strip(),
        }

    def _active_model_name(self):
        try:
            from utils.db_path_resolver import get_db_connection
            from services.ai_base_service import attach_db_settings
            conn = get_db_connection()
            conn = attach_db_settings(conn)
            value = str(conn.get_setting("gemini_active_model", "gemini-3.7-flash")).strip()
            conn.close()
            return value if value in get_gemini_model_candidates() else get_gemini_model_candidates()[0]
        except Exception:
            return "gemini-3.7-flash"

    def _populate_ui_from_settings(self, settings):
        """Populates the UI fields from a settings dictionary."""
        self.shop_name_input.setText(settings["shop_name"])
        self.branch_name_input.setText(settings["branch_name"])
        self.phone_numbers_input.setText(settings["phone_numbers"])
        self.address_input.setText(settings["address"])
        self.receipt_header_input.setPlainText(settings["receipt_header"])
        self.receipt_footer_input.setPlainText(settings["receipt_footer"])
        thermal_printer_name = settings.get("thermal_printer_name") or settings.get("thermal_printer") or settings.get("receipt_printer", "")
        self.thermal_printer_combo.setCurrentText(thermal_printer_name)
        self.label_printer_combo.setCurrentText(settings.get("label_printer", thermal_printer_name))
        self.thermal_paper_size_combo.setCurrentText(settings["thermal_paper_size"])
        self.a5_printer_combo.setCurrentText(settings["a5_printer"])
        self.a5_orientation_combo.setCurrentText(settings["a5_orientation"])
        self.print_strategy_combo.setCurrentText(settings["print_strategy"])
        self.auto_print_check.setChecked(settings["auto_print_receipt"])
        self.cash_drawer_check.setChecked(settings["open_cash_drawer"])
        self.scanner_beep_check.setChecked(settings["scanner_beep"])
        self.default_discount_spinbox.setValue(settings["default_discount_percent"])
        self.enable_gst_check.setChecked(settings["enable_gst"])
        self.gst_percent_spinbox.setValue(settings["gst_percent"])
        self.low_stock_limit_spinbox.setValue(settings["low_stock_limit"])
        self.backup_path_input.setText(settings["backup_path"])
        self.backup_frequency_combo.setCurrentText(settings["backup_frequency"])
        self.theme_combo.setCurrentText(settings.get("theme", "Dark Theme"))
        self.enable_voice_item_add_check.setChecked(
            bool(settings.get("enable_voice_item_add", False))
        )
        self.default_billing_mode_combo.setCurrentText(
            str(settings.get("default_billing_mode") or "Retail")
        )
        self.send_bill_message_on_checkout_check.setChecked(
            bool(settings.get("send_bill_message_on_checkout", False))
        )
        self.auto_khata_reminder_enabled_check.setChecked(
            setting_is_enabled(settings.get("auto_khata_reminder_enabled", False))
        )
        try:
            reminder_days = int(settings.get("default_khata_reminder_days", 7))
        except (TypeError, ValueError):
            reminder_days = 7
        self.default_khata_reminder_days_spinbox.setValue(
            min(90, max(1, reminder_days))
        )
        self.khata_reminder_template_input.setPlainText(
            str(settings.get("khata_reminder_template") or DEFAULT_KHATA_REMINDER_TEMPLATE)
        )

        if hasattr(self, "txt_gemini_key"):
            self.txt_gemini_key.setText(settings.get("gemini_api_key", ""))

    def _load_settings(self):
        """Load config.json settings and overlay shared preferences from SQLite."""
        try:
            if self.CONFIG_FILE.exists():
                with open(self.CONFIG_FILE, 'r', encoding='utf-8') as f:
                    settings = json.load(f)
                    # Migrate the former config key without losing the saved printer.
                    if not settings.get("thermal_printer_name"):
                        settings["thermal_printer_name"] = (
                            settings.get("thermal_printer")
                            or settings.get("receipt_printer")
                            or self.DEFAULT_SETTINGS["thermal_printer_name"]
                        )
                    for key, value in self.DEFAULT_SETTINGS.items():
                        settings.setdefault(key, value)
            else:
                settings = self.DEFAULT_SETTINGS.copy()
                Path(settings["backup_path"]).mkdir(parents=True, exist_ok=True)

            try:
                db = self.db
                owns_db = db is None
                if db is None:
                    from utils.db_path_resolver import get_db_connection
                    from database.db_manager import DatabaseManager
                    db = DatabaseManager(get_db_connection())
                elif not hasattr(db, "get_setting"):
                    from database.db_manager import DatabaseManager
                    db = DatabaseManager(db)
                settings["shop_name"] = db.get_setting("shop_name", settings.get("shop_name", "Business Name"))
                settings["branch_name"] = db.get_setting("shop_city", settings.get("branch_name", "LALAMUSA"))
                settings["phone_numbers"] = db.get_setting("phone_number", settings.get("phone_numbers", ""))
                settings["receipt_footer"] = db.get_setting("receipt_footer", settings.get("receipt_footer", ""))
                settings["gemini_api_key"] = db.get_setting("gemini_api_key", settings.get("gemini_api_key", ""))
                settings["gemini_active_model"] = db.get_setting("gemini_active_model", settings.get("gemini_active_model", "gemini-3.7-flash"))
                settings["enable_voice_item_add"] = db.get_setting(
                    "enable_voice_item_add",
                    str(settings.get("enable_voice_item_add", False)).lower(),
                ).strip().lower() in {"1", "true", "yes", "on"}
                settings["default_billing_mode"] = db.get_setting(
                    "default_billing_mode",
                    settings.get("default_billing_mode", "Retail"),
                )
                settings["send_bill_message_on_checkout"] = db.get_setting(
                    "send_bill_message_on_checkout",
                    str(settings.get("send_bill_message_on_checkout", False)).lower(),
                ).strip().lower() in {"1", "true", "yes", "on"}
                settings["auto_khata_reminder_enabled"] = setting_is_enabled(
                    db.get_setting(
                        "auto_khata_reminder_enabled",
                        str(settings.get("auto_khata_reminder_enabled", False)).lower(),
                    )
                )
                settings["default_khata_reminder_days"] = db.get_setting(
                    "default_khata_reminder_days",
                    str(settings.get("default_khata_reminder_days", 7)),
                )
                settings["khata_reminder_template"] = db.get_setting(
                    "khata_reminder_template",
                    settings.get("khata_reminder_template", DEFAULT_KHATA_REMINDER_TEMPLATE),
                )
                if owns_db:
                    db.connection.close()
            except Exception:
                pass

            self._populate_ui_from_settings(settings)
        except (json.JSONDecodeError, IOError) as e:
            QMessageBox.warning(self, "Load Error", f"Could not load settings file: {e}. Loading default settings.")
            self._populate_ui_from_settings(self.DEFAULT_SETTINGS)
        self._load_delete_pin_settings()
        self._load_google_drive_settings()

    def _settings_db(self):
        db = self.db
        if db is None:
            from database.db_manager import DatabaseManager
            db = DatabaseManager(get_db_connection())
        elif not hasattr(db, "get_setting"):
            from database.db_manager import DatabaseManager
            db = DatabaseManager(db)
        return db

    def _load_delete_pin_settings(self):
        try:
            db = self._settings_db()
            self.delete_pin_enabled_check.setChecked(
                setting_is_enabled(db.get_setting(PIN_ENABLED_SETTING, "false"))
            )
            self.delete_pin_input.clear()
            self.delete_pin_confirm_input.clear()
            if self.db is None:
                db.connection.close()
        except Exception as error:
            QMessageBox.warning(self, "Delete PIN Settings", f"Could not load Delete PIN settings.\n{error}")

    def _save_settings(self):
        """Saves the current settings to config.json and the SQLite settings table."""
        current_settings = self._gather_current_settings()
        new_pin = self.delete_pin_input.text()
        confirmation = self.delete_pin_confirm_input.text()
        if new_pin or confirmation:
            if new_pin != confirmation:
                QMessageBox.warning(self, "Delete PIN", "The new PIN and confirmation do not match.")
                return
            try:
                new_pin_hash = hash_delete_pin(new_pin)
            except ValueError as error:
                QMessageBox.warning(self, "Delete PIN", str(error))
                return
        else:
            new_pin_hash = ""
        if self.delete_pin_enabled_check.isChecked() and not new_pin_hash:
            try:
                check_db = self._settings_db()
                existing_pin_hash = check_db.get_setting(PIN_HASH_SETTING, "")
                if self.db is None:
                    check_db.connection.close()
            except Exception as error:
                QMessageBox.critical(self, "Delete PIN", f"Could not verify the saved Delete PIN.\n{error}")
                return
            if not existing_pin_hash:
                QMessageBox.warning(
                    self,
                    "Delete PIN Required",
                    "Set a Delete PIN before enabling PIN verification.",
                )
                return
        try:
            with open(self.CONFIG_FILE, 'w', encoding='utf-8') as f:
                json.dump(current_settings, f, indent=4)

            db = self.db
            owns_db = db is None
            try:
                if db is None:
                    from utils.db_path_resolver import get_db_connection
                    from database.db_manager import DatabaseManager
                    db = DatabaseManager(get_db_connection())
                elif not hasattr(db, "set_setting"):
                    from database.db_manager import DatabaseManager
                    db = DatabaseManager(db)
                db.set_setting("thermal_printer_name", current_settings["thermal_printer_name"])
                db.set_setting("shop_name", current_settings["shop_name"])
                db.set_setting("shop_city", current_settings["branch_name"])
                db.set_setting("phone_number", current_settings["phone_numbers"])
                db.set_setting("receipt_footer", current_settings["receipt_footer"])
                if "gemini_api_key" in current_settings:
                    db.set_setting("gemini_api_key", current_settings["gemini_api_key"])
                if "gemini_active_model" in current_settings:
                    db.set_setting("gemini_active_model", current_settings["gemini_active_model"])
                db.set_setting(
                    "enable_voice_item_add",
                    str(current_settings["enable_voice_item_add"]).lower(),
                )
                db.set_setting(
                    "default_billing_mode",
                    current_settings["default_billing_mode"],
                )
                db.set_setting(
                    "send_bill_message_on_checkout",
                    str(current_settings["send_bill_message_on_checkout"]).lower(),
                )
                db.set_setting(
                    "auto_khata_reminder_enabled",
                    str(current_settings["auto_khata_reminder_enabled"]).lower(),
                )
                db.set_setting(
                    "default_khata_reminder_days",
                    str(current_settings["default_khata_reminder_days"]),
                )
                db.set_setting(
                    "khata_reminder_template",
                    current_settings["khata_reminder_template"],
                )
                existing_pin_hash = db.get_setting(PIN_HASH_SETTING, "")
                if new_pin_hash:
                    db.set_setting(PIN_HASH_SETTING, new_pin_hash)
                db.set_setting(
                    PIN_ENABLED_SETTING,
                    str(self.delete_pin_enabled_check.isChecked()).lower(),
                )
            except Exception as error:
                QMessageBox.critical(
                    self,
                    "Database Settings Error",
                    f"Settings were written to config.json, but could not be saved to SQLite:\n{error}",
                )
                return
            finally:
                if owns_db and db is not None:
                    db.connection.close()

            QMessageBox.information(self, "Success", "All settings have been saved successfully.")
            self.delete_pin_input.clear()
            self.delete_pin_confirm_input.clear()
            self.settings_saved.emit()
            if self.branding_callback is not None:
                self.branding_callback()
        except IOError as e:
            QMessageBox.critical(self, "Save Error", f"Could not save settings file: {e}")

    def _reset_to_defaults(self):
        """Resets the UI to the default settings after confirmation."""
        reply = QMessageBox.question(self, "Confirm Reset", 
                                     "Are you sure you want to reset all settings to their default values?",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                     QMessageBox.StandardButton.No)
        
        if reply == QMessageBox.StandardButton.Yes:
            self._populate_ui_from_settings(self.DEFAULT_SETTINGS)
            QMessageBox.information(self, "Reset", "Settings have been reset. Click 'Save All Settings' to make it permanent.")


if __name__ == '__main__':
    app = QApplication(sys.argv)
    main_window = SystemSettingsWindow()
    main_window.show()
    sys.exit(app.exec())
