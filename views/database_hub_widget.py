import os
import sqlite3
import json
import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QThread
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QCheckBox,
    QMessageBox,
    QMenu,
    QPushButton,
    QInputDialog,
    QTabWidget,
    QWidget,
    QVBoxLayout,
)

from utils.db_path_resolver import get_resource_path
from db_helper import DB_PATH
from services.google_drive_backup import (
    GOOGLE_DRIVE_RECONNECT_REQUIRED,
    describe_google_drive_error,
    get_google_drive_connection_state,
)


_database_drive_workers = []
_database_drive_workers_lock = threading.Lock()


def wait_for_database_drive_workers() -> None:
    with _database_drive_workers_lock:
        workers = list(_database_drive_workers)
    for worker in workers:
        if worker.isRunning():
            worker.wait()


class DatabaseDriveWorker(QThread):
    result = Signal(str, bool, str, object)

    def __init__(
        self,
        operation: str,
        database_path: str,
        credentials_path: str | None,
        *,
        file_id: str = "",
    ):
        super().__init__()
        self.operation = operation
        self.database_path = database_path
        self.credentials_path = credentials_path
        self.file_id = file_id

    def run(self) -> None:
        try:
            from services.google_drive_backup import GoogleDriveBackupService

            service = GoogleDriveBackupService(
                self.credentials_path,
                database_path=self.database_path,
            )
            if self.operation in {"connect", "switch"}:
                message = service.connect(switch_account=self.operation == "switch")
                payload = None
            elif self.operation == "disconnect":
                message = service.disconnect()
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


class DatabaseConfigWidget(QWidget):
    """Database health and optimization tab."""

    db_restored = Signal()
    DB_FILE = Path(DB_PATH)
    CONFIG_FILE = Path(get_resource_path("config.json"))

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("DatabaseConfigWidget")
        self._init_ui()
        self.update_db_stats()

    def _init_ui(self):
        self.setMinimumWidth(700)
        self.setStyleSheet(
            """
            QWidget#DatabaseConfigWidget {
                background: #F8FAFC;
                color: #1E293B;
            }
            QGroupBox {
                background: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 10px;
                margin-top: 10px;
                padding: 15px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top left;
                padding: 0 10px;
                font-weight: 700;
                color: #1E293B;
            }
            QLabel {
                font-weight: bold;
                color: #1E293B;
            }
            QLabel#NeonDot {
                min-width: 12px;
                max-width: 12px;
                min-height: 12px;
                max-height: 12px;
                border-radius: 6px;
                background-color: #2563EB;
            }
            QPushButton {
                background-color: #2563EB;
                color: #FFFFFF;
                border: none;
                padding: 10px;
                border-radius: 6px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #1D4ED8;
            }
            """
        )

        main_layout = QVBoxLayout(self)

        status_group = QGroupBox("Database Diagnostics & Status")
        status_layout = QGridLayout(status_group)
        self.db_path_label = QLabel("Not found")
        self.db_size_label = QLabel("0.0 MB")
        self.total_tables_label = QLabel("0")
        self.last_backup_label = QLabel("Never")
        self.connection_status_dot = QLabel()
        self.connection_status_dot.setObjectName("NeonDot")
        self.connection_status_label = QLabel("Disconnected")

        status_layout.addWidget(QLabel("Database File Path:"), 0, 0)
        status_layout.addWidget(self.db_path_label, 0, 1)
        status_layout.addWidget(QLabel("Database File Size:"), 1, 0)
        status_layout.addWidget(self.db_size_label, 1, 1)
        status_layout.addWidget(QLabel("Total Tables Count:"), 2, 0)
        status_layout.addWidget(self.total_tables_label, 2, 1)
        status_layout.addWidget(QLabel("Last Backup Date:"), 3, 0)
        status_layout.addWidget(self.last_backup_label, 3, 1)
        status_layout.addWidget(QLabel("Connection Status:"), 4, 0)

        status_hbox = QHBoxLayout()
        status_hbox.addWidget(self.connection_status_dot)
        status_hbox.addWidget(self.connection_status_label)
        status_hbox.addStretch()
        status_layout.addLayout(status_hbox, 4, 1)

        tools_group = QGroupBox("Optimization & Repair Tools")
        tools_layout = QHBoxLayout(tools_group)
        self.optimize_btn = QPushButton("Optimize & Vacuum Database")
        self.optimize_btn.clicked.connect(self._run_vacuum_and_analyze)
        self.integrity_btn = QPushButton("Check DB Integrity")
        self.integrity_btn.clicked.connect(self._run_integrity_check)
        tools_layout.addWidget(self.optimize_btn)
        tools_layout.addWidget(self.integrity_btn)

        backup_group = QGroupBox("Quick Backup & Restore")
        backup_layout = QHBoxLayout(backup_group)
        self.backup_btn = QPushButton("Instant Database Backup")
        self.backup_btn.clicked.connect(self._create_instant_backup)
        self.restore_btn = QPushButton("Restore Database from Backup")
        self.restore_btn.clicked.connect(self._restore_from_backup)
        backup_layout.addWidget(self.backup_btn)
        backup_layout.addWidget(self.restore_btn)

        main_layout.addWidget(status_group)
        main_layout.addWidget(tools_group)
        main_layout.addWidget(backup_group)
        main_layout.addStretch()

    def update_db_stats(self):
        db_file = Path(self.DB_FILE)
        if not db_file.exists():
            self._set_connection_status(False, "File Not Found")
            self.db_path_label.setText(str(db_file))
            return

        try:
            self.db_path_label.setText(str(DB_PATH))
            size_mb = Path(DB_PATH).stat().st_size / (1024 * 1024)
            self.db_size_label.setText(f"{size_mb:.2f} MB")

            with sqlite3.connect(DB_PATH) as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
                tables = cursor.fetchall()
                self.total_tables_label.setText(str(len(tables)))

            self._set_connection_status(True, "Connected & Healthy")
            backup_path = self._get_backup_path()
            if backup_path.exists():
                backup_files = sorted(
                    [f for f in backup_path.iterdir() if f.is_file() and f.name.endswith(".db")],
                    key=os.path.getmtime,
                    reverse=True,
                )
                if backup_files:
                    latest_backup = backup_files[0]
                    self.last_backup_label.setText(
                        datetime.fromtimestamp(latest_backup.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
                    )
        except Exception as exc:
            self._set_connection_status(False, "Error")
            QMessageBox.critical(self, "Error", f"Failed to read database stats: {exc}")

    def _set_connection_status(self, is_healthy, text):
        color = "#39ff14" if is_healthy else "#ff4d4d"
        self.connection_status_dot.setStyleSheet(f"background-color: {color};")
        self.connection_status_label.setText(text)

    def _run_vacuum_and_analyze(self):
        reply = QMessageBox.information(
            self,
            "Confirm Optimization",
            "This will optimize the database, which may take a moment. Proceed?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.No:
            return

        try:
            db_file = Path(self.DB_FILE)
            with sqlite3.connect(str(db_file)) as conn:
                conn.execute("VACUUM;")
                conn.execute("ANALYZE;")
            QMessageBox.information(self, "Success", "Database successfully optimized and analyzed.")
            self.update_db_stats()
        except Exception as exc:
            QMessageBox.critical(self, "Error", f"An error occurred during optimization: {exc}")

    def _run_integrity_check(self):
        try:
            db_file = Path(self.DB_FILE)
            with sqlite3.connect(str(db_file)) as conn:
                cursor = conn.cursor()
                cursor.execute("PRAGMA integrity_check;")
                result = cursor.fetchone()
            if result and result[0].lower() == 'ok':
                QMessageBox.information(self, "Integrity Check", "Database integrity check passed. No errors found.")
            else:
                msg = f"Database corruption detected!\n\nDetails: {result[0] if result else 'Unknown error'}"
                QMessageBox.warning(self, "Integrity Check Failed", msg)
        except Exception as exc:
            QMessageBox.critical(self, "Error", f"An error occurred during integrity check: {exc}")

    def _get_backup_path(self):
        default_backup_path = Path(self.DB_FILE).parent / "backups"
        config_file = Path(self.CONFIG_FILE)
        if not config_file.exists():
            return default_backup_path

        try:
            with open(config_file, 'r', encoding='utf-8') as f:
                config = json.load(f)
            backup_path_str = config.get("backup_path")
            if backup_path_str:
                backup_path = Path(str(backup_path_str))
                if not backup_path.is_absolute():
                    backup_path = Path(self.DB_FILE).parent / backup_path
                return backup_path
            return default_backup_path
        except Exception:
            return default_backup_path

    def _create_instant_backup(self):
        backup_dir = self._get_backup_path()
        backup_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_file = backup_dir / f"backup_superpos_{timestamp}.db"
        try:
            import shutil
            shutil.copy2(self.DB_FILE, backup_file)
            self.update_db_stats()
            QMessageBox.information(self, "Success", f"Backup created: {backup_file.name}")
        except Exception as exc:
            QMessageBox.critical(self, "Error", f"Failed to create backup: {exc}")

    def _restore_from_backup(self):
        backup_dir = self._get_backup_path()
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_files = sorted(
            [p for p in backup_dir.iterdir() if p.is_file() and p.name.endswith(".db")],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not backup_files:
            QMessageBox.warning(self, "No Backup Found", "No database backup is available to restore.")
            return

        latest_backup = backup_files[0]
        reply = QMessageBox.question(
            self,
            "Confirm Restore",
            f"Restore the database from '{latest_backup.name}'? This will overwrite the current database.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            try:
                import shutil
                shutil.copy2(latest_backup, self.DB_FILE)
                self.db_restored.emit()
                QMessageBox.information(self, "Success", "Database restored successfully.")
            except Exception as exc:
                QMessageBox.critical(self, "Error", f"Failed to restore database: {exc}")


class DatabaseBackupWidget(QWidget):
    """Backup and restore management tab."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("DatabaseBackupWidget")
        self.db_path = Path(DB_PATH)
        self.backup_dir = Path(get_resource_path("backups"))
        self._ensure_backup_dir_exists()
        self._init_ui()
        self.populate_backup_list()
        self._load_google_drive_settings()

    def _ensure_backup_dir_exists(self):
        self.backup_dir.mkdir(parents=True, exist_ok=True)

    def _init_ui(self):
        self.setStyleSheet(
            """
            QWidget#DatabaseBackupWidget {
                background: #F8FAFC;
            }
            QPushButton {
                background-color: #2563EB;
                color: #FFFFFF;
                border: none;
                padding: 10px 14px;
                border-radius: 8px;
                font-weight: 700;
            }
            QPushButton:hover {
                background-color: #1D4ED8;
            }
            QTableWidget {
                background: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 8px;
                gridline-color: #E2E8F0;
            }
            """
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)

        from PySide6.QtWidgets import QHeaderView, QTableWidget, QTableWidgetItem, QAbstractItemView

        self.create_backup_btn = QPushButton("➕ Create New Backup Now")
        self.create_backup_btn.clicked.connect(self.create_backup)
        layout.addWidget(self.create_backup_btn)

        cloud_group = QGroupBox("Google Drive Cloud Backup")
        cloud_layout = QVBoxLayout(cloud_group)
        self.google_drive_credentials_label = QLabel(
            "OAuth client credentials.json not found."
        )
        self.google_drive_credentials_label.setWordWrap(True)
        cloud_layout.addWidget(self.google_drive_credentials_label)

        self.google_drive_account_label = QLabel("Google Drive is not connected.")
        self.google_drive_account_label.setWordWrap(True)
        self.google_drive_account_label.setStyleSheet(
            "color: #475569; font-weight: 700;"
        )
        cloud_layout.addWidget(self.google_drive_account_label)

        account_actions = QHBoxLayout()
        self.google_drive_connect_button = QPushButton("Connect Google Drive")
        self.google_drive_connect_button.clicked.connect(
            self._connect_google_drive
        )
        self.google_drive_account_menu_button = QPushButton(
            "Switch / Disconnect Account"
        )
        self.google_drive_account_menu = QMenu(self.google_drive_account_menu_button)
        self.google_drive_account_menu.addAction(
            "Switch Account", self._switch_google_drive_account
        )
        self.google_drive_account_menu.addAction(
            "Disconnect Account", self._disconnect_google_drive_account
        )
        self.google_drive_account_menu_button.setMenu(self.google_drive_account_menu)
        account_actions.addWidget(self.google_drive_connect_button)
        account_actions.addWidget(self.google_drive_account_menu_button)
        cloud_layout.addLayout(account_actions)

        self.google_drive_auto_backup_check = QCheckBox(
            "Auto-backup on app exit"
        )
        self.google_drive_auto_backup_check.toggled.connect(
            self._save_google_drive_auto_backup_setting
        )
        cloud_layout.addWidget(self.google_drive_auto_backup_check)

        cloud_operation_actions = QHBoxLayout()
        self.google_drive_backup_button = QPushButton("Backup Now")
        self.google_drive_backup_button.clicked.connect(
            self._backup_google_drive
        )
        self.google_drive_restore_button = QPushButton("Restore Backup")
        self.google_drive_restore_button.clicked.connect(
            self._choose_google_drive_restore
        )
        cloud_operation_actions.addWidget(self.google_drive_backup_button)
        cloud_operation_actions.addWidget(self.google_drive_restore_button)
        cloud_layout.addLayout(cloud_operation_actions)

        self.google_drive_operation_status = QLabel("")
        self.google_drive_operation_status.setWordWrap(True)
        self.google_drive_operation_status.setStyleSheet(
            "color: #475569; font-weight: 600;"
        )
        cloud_layout.addWidget(self.google_drive_operation_status)
        layout.addWidget(cloud_group)

        self.backup_table = QTableWidget()
        self.backup_table.setColumnCount(3)
        self.backup_table.setHorizontalHeaderLabels(["File Name", "Creation Date/Time", "File Size (KB)"])
        self.backup_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.backup_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.backup_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        layout.addWidget(self.backup_table)

        self.restore_backup_btn = QPushButton("🔄 Restore Selected Backup")
        self.restore_backup_btn.clicked.connect(self.restore_backup)
        layout.addWidget(self.restore_backup_btn)

        self.delete_backup_btn = QPushButton("🗑️ Delete Selected")
        self.delete_backup_btn.clicked.connect(self.delete_backup)
        layout.addWidget(self.delete_backup_btn)

    def _get_google_drive_setting(self, key: str, default: str = "") -> str:
        connection = sqlite3.connect(DB_PATH, timeout=15)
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
        connection = sqlite3.connect(DB_PATH, timeout=15)
        try:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS app_settings "
                "(key TEXT PRIMARY KEY, value TEXT)"
            )
            connection.execute(
                "INSERT INTO app_settings(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            connection.commit()
        finally:
            connection.close()

    def _load_google_drive_settings(self) -> None:
        from services.google_drive_backup import (
            get_credentials_path,
            get_google_drive_token_path,
        )

        saved_path = self._get_google_drive_setting(
            "google_drive_credentials_path"
        )
        self._google_drive_credentials_path = str(
            get_credentials_path(saved_path) or ""
        )
        if self._google_drive_credentials_path:
            self.google_drive_credentials_label.setText(
                f"OAuth client: {self._google_drive_credentials_path}"
            )
            if saved_path != self._google_drive_credentials_path:
                try:
                    self._set_google_drive_setting(
                        "google_drive_credentials_path",
                        self._google_drive_credentials_path,
                    )
                except sqlite3.Error as error:
                    self.google_drive_operation_status.setText(
                        f"Credentials found but their path could not be saved: {error}"
                    )
        else:
            self.google_drive_credentials_label.setText(
                "OAuth client credentials.json not found. Connect to select the file."
            )

        self.google_drive_auto_backup_check.blockSignals(True)
        self.google_drive_auto_backup_check.setChecked(
            self._get_google_drive_setting(
                "google_drive_auto_backup_on_exit", "false"
            ).strip().lower() in {"1", "true", "yes", "on"}
        )
        self.google_drive_auto_backup_check.blockSignals(False)

        token_path = get_google_drive_token_path()
        account_email = self._get_google_drive_setting("google_drive_account_email")
        connection_state, connection_detail = get_google_drive_connection_state(
            token_path
        )
        if self._get_google_drive_setting(
            GOOGLE_DRIVE_RECONNECT_REQUIRED
        ).strip().lower() in {"1", "true", "yes", "on"}:
            connection_state = "reconnect"
            connection_detail = (
                "Google Drive rejected the saved authorization. Reconnect your account."
            )
        if connection_state == "connected":
            connected_text = (
                f"Connected Google account: {account_email}"
                if account_email
                else "Google Drive token is valid. Connect to verify the account."
            )
            if connection_detail:
                connected_text += f" ({connection_detail})"
            self.google_drive_account_label.setText(connected_text)
            self.google_drive_account_label.setStyleSheet(
                "color: #15803D; font-weight: 700;"
            )
        elif connection_state == "reconnect":
            self.google_drive_account_label.setText(
                f"Google Drive needs reconnection: {connection_detail}"
            )
            self.google_drive_account_label.setStyleSheet(
                "color: #B91C1C; font-weight: 700;"
            )
        elif connection_state == "unavailable":
            self.google_drive_account_label.setText(
                f"Google Drive connection could not be checked: {connection_detail}"
            )
            self.google_drive_account_label.setStyleSheet(
                "color: #B45309; font-weight: 700;"
            )
        else:
            self.google_drive_account_label.setText("Google Drive is not connected.")
            self.google_drive_account_label.setStyleSheet(
                "color: #475569; font-weight: 700;"
            )
        self.google_drive_operation_status.setText(
            self._get_google_drive_setting("google_drive_last_backup_status")
        )

    def _choose_google_drive_credentials(self) -> str | None:
        from services.google_drive_backup import get_credentials_path

        selected_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Google OAuth Desktop credentials.json",
            str(Path.home()),
            "JSON files (credentials.json *.json)",
        )
        if not selected_path:
            return None
        credentials_path = get_credentials_path(selected_path)
        if credentials_path is None:
            QMessageBox.warning(
                self, "Google Drive", "The selected OAuth credentials file was not found."
            )
            return None
        try:
            self._set_google_drive_setting(
                "google_drive_credentials_path", str(credentials_path)
            )
        except sqlite3.Error as error:
            QMessageBox.critical(
                self, "Google Drive", f"Could not save credentials path: {error}"
            )
            return None
        self._google_drive_credentials_path = str(credentials_path)
        self.google_drive_credentials_label.setText(
            f"OAuth client: {credentials_path}"
        )
        return str(credentials_path)

    def _save_google_drive_auto_backup_setting(self, enabled: bool) -> None:
        try:
            self._set_google_drive_setting(
                "google_drive_auto_backup_on_exit", str(enabled).lower()
            )
            self.google_drive_operation_status.setText(
                "Automatic backup on app exit enabled."
                if enabled
                else "Automatic backup on app exit disabled."
            )
        except sqlite3.Error as error:
            self.google_drive_operation_status.setText(
                f"Could not save auto-backup setting: {error}"
            )

    def _connect_google_drive(self) -> None:
        self._start_google_drive_operation("connect")

    def _switch_google_drive_account(self) -> None:
        self._start_google_drive_operation("switch")

    def _disconnect_google_drive_account(self) -> None:
        from services.google_drive_backup import get_google_drive_token_path

        if (
            not get_google_drive_token_path().is_file()
            and not self._get_google_drive_setting("google_drive_account_email")
        ):
            self.google_drive_account_label.setText(
                "Google Drive is already disconnected."
            )
            return
        answer = QMessageBox.question(
            self,
            "Disconnect Google Drive",
            "Remove the saved token from this Windows user account? "
            "Backups already in Drive will not be deleted.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._start_google_drive_operation("disconnect")

    def _backup_google_drive(self) -> None:
        self._start_google_drive_operation("backup")

    def _choose_google_drive_restore(self) -> None:
        self._start_google_drive_operation("list")

    def _start_google_drive_operation(
        self, operation: str, *, file_id: str = ""
    ) -> None:
        credentials_path = getattr(self, "_google_drive_credentials_path", "")
        needs_oauth_client = operation in {"connect", "switch"}
        if needs_oauth_client and not credentials_path:
            credentials_path = self._choose_google_drive_credentials() or ""
        if needs_oauth_client and not credentials_path:
            self.google_drive_operation_status.setText(
                "Select credentials.json to use Google Drive."
            )
            return

        controls = (
            self.google_drive_connect_button,
            self.google_drive_account_menu_button,
            self.google_drive_backup_button,
            self.google_drive_restore_button,
        )
        for control in controls:
            control.setEnabled(False)
        progress_messages = {
            "connect": "Opening browser to connect your Google account...",
            "switch": "Opening browser to switch Google accounts...",
            "disconnect": "Disconnecting Google Drive...",
            "backup": "Creating a safe snapshot and uploading to Drive...",
            "list": "Loading Drive backups...",
            "restore": "Downloading and verifying the selected backup...",
        }
        self.google_drive_operation_status.setText(
            progress_messages.get(operation, "Working with Google Drive...")
        )
        worker = DatabaseDriveWorker(
            operation,
            str(self.db_path),
            credentials_path or None,
            file_id=file_id,
        )
        worker.setParent(QApplication.instance())
        with _database_drive_workers_lock:
            _database_drive_workers.append(worker)
        worker.result.connect(self._handle_google_drive_result)
        worker.finished.connect(
            lambda current=worker: self._release_database_drive_worker(current)
        )
        worker.start()

    @staticmethod
    def _release_database_drive_worker(worker: DatabaseDriveWorker) -> None:
        with _database_drive_workers_lock:
            if worker in _database_drive_workers:
                _database_drive_workers.remove(worker)
        worker.deleteLater()

    def _handle_google_drive_result(
        self, operation: str, success: bool, message: str, payload: object
    ) -> None:
        message = message if isinstance(message, str) else ""
        if success and operation in {"connect", "switch"} and not message.strip():
            success = False
            message = "Google Drive did not return a connected account email."
            payload = "api"
        if not message.strip():
            message = (
                "Google Drive operation completed without a status message."
                if success
                else "No additional error details were returned."
            )
        for control in (
            self.google_drive_connect_button,
            self.google_drive_account_menu_button,
            self.google_drive_backup_button,
            self.google_drive_restore_button,
        ):
            control.setEnabled(True)
        if not success:
            self.google_drive_operation_status.setText(
                f"Google Drive operation failed: {message}"
            )
            if payload == "authorization":
                self.google_drive_account_label.setText(
                    "Google Drive needs reconnection. Connect your account again."
                )
                self.google_drive_account_label.setStyleSheet(
                    "color: #B91C1C; font-weight: 700;"
                )
                try:
                    self._set_google_drive_setting(
                        GOOGLE_DRIVE_RECONNECT_REQUIRED, "true"
                    )
                except sqlite3.Error as error:
                    self.google_drive_operation_status.setText(
                        f"{self.google_drive_operation_status.text()}; "
                        f"reconnection status could not be saved: {error}"
                    )
            if operation == "backup":
                try:
                    self._set_google_drive_setting(
                        "google_drive_last_backup_status",
                        f"Backup failed: {message}",
                    )
                except sqlite3.Error as error:
                    self.google_drive_operation_status.setText(
                        f"{self.google_drive_operation_status.text()}; "
                        f"status could not be saved: {error}"
                    )
            QMessageBox.warning(
                self, "Google Drive", self.google_drive_operation_status.text()
            )
            return

        if operation in {"list", "backup", "restore"}:
            try:
                self._set_google_drive_setting(
                    GOOGLE_DRIVE_RECONNECT_REQUIRED, "false"
                )
            except sqlite3.Error as error:
                QMessageBox.warning(
                    self,
                    "Google Drive",
                    f"Drive access succeeded, but reconnect status could not be cleared: {error}",
                )

        if operation == "list":
            backups = (
                [item for item in payload if isinstance(item, dict)]
                if isinstance(payload, list)
                else []
            )
            if not backups:
                self.google_drive_operation_status.setText(
                    "No Google Drive backups were found."
                )
                return
            labels = [
                str(item.get("name") or "Unnamed backup") for item in backups
            ]
            selected, accepted = QInputDialog.getItem(
                self, "Restore Google Drive Backup", "Choose a backup:", labels, 0, False
            )
            if not accepted:
                self.google_drive_operation_status.setText(
                    "Restore cancelled; the database was not changed."
                )
                return
            selected_backup = backups[labels.index(selected)]
            file_id = selected_backup.get("id")
            if not isinstance(file_id, str) or not file_id.strip():
                self.google_drive_operation_status.setText(
                    "The selected Google Drive backup has no valid file ID."
                )
                QMessageBox.warning(
                    self,
                    "Google Drive",
                    self.google_drive_operation_status.text(),
                )
                return
            answer = QMessageBox.question(
                self,
                "Confirm Database Restore",
                "This replaces the current POS data. A local safety copy will be "
                "created first. Restart SuperPOS after restore. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Yes:
                self._start_google_drive_operation(
                    "restore", file_id=file_id.strip()
                )
            else:
                self.google_drive_operation_status.setText(
                    "Restore cancelled; the database was not changed."
                )
            return

        if operation in {"connect", "switch"}:
            try:
                self._set_google_drive_setting("google_drive_account_email", message)
                self._set_google_drive_setting(
                    GOOGLE_DRIVE_RECONNECT_REQUIRED, "false"
                )
            except sqlite3.Error as error:
                self.google_drive_operation_status.setText(
                    f"Connected to {message}, but account status could not be saved: {error}"
                )
                return
            self.google_drive_account_label.setText(
                f"Connected Google account: {message}"
            )
            self.google_drive_account_label.setStyleSheet(
                "color: #15803D; font-weight: 700;"
            )
            self.google_drive_operation_status.setText("Google Drive connected.")
        elif operation == "disconnect":
            try:
                self._set_google_drive_setting("google_drive_account_email", "")
                self._set_google_drive_setting(
                    GOOGLE_DRIVE_RECONNECT_REQUIRED, "false"
                )
            except sqlite3.Error as error:
                self.google_drive_operation_status.setText(
                    f"Disconnected, but saved account status could not be cleared: {error}"
                )
                return
            self.google_drive_account_label.setText("Google Drive is not connected.")
            self.google_drive_account_label.setStyleSheet(
                "color: #475569; font-weight: 700;"
            )
            self.google_drive_operation_status.setText(message)
        else:
            self.google_drive_operation_status.setText(message)
            if operation == "backup":
                try:
                    self._set_google_drive_setting(
                        "google_drive_last_backup_status", message
                    )
                except sqlite3.Error as error:
                    self.google_drive_operation_status.setText(
                        f"{message} Status could not be saved: {error}"
                    )
            elif operation == "restore":
                QMessageBox.information(
                    self,
                    "Restore Complete",
                    message + "\n\nRestart SuperPOS to reload all database data.",
                )

    def create_backup(self):
        self._ensure_backup_dir_exists()
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_file_name = f"backup_superpos_{timestamp}.db"
        backup_file_path = self.backup_dir / backup_file_name

        try:
            import shutil
            shutil.copy2(self.db_path, backup_file_path)
            QMessageBox.information(self, "Success", f"Backup created successfully: {backup_file_name}")
            self.populate_backup_list()
        except Exception as exc:
            QMessageBox.critical(self, "Error", f"Failed to create backup: {exc}")

    def restore_backup(self):
        selected_items = self.backup_table.selectedItems()
        if not selected_items:
            QMessageBox.warning(self, "No Selection", "Please select a backup to restore.")
            return

        selected_row = selected_items[0].row()
        backup_file_name = self.backup_table.item(selected_row, 0).text()
        backup_file_path = self.backup_dir / backup_file_name

        reply = QMessageBox.question(
            self,
            "Confirm Restore",
            f"Are you sure you want to restore '{backup_file_name}'?\nThis will overwrite the current database.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if reply == QMessageBox.StandardButton.Yes:
            try:
                import shutil
                shutil.copy2(backup_file_path, self.db_path)
                QMessageBox.information(self, "Success", "Database restored successfully.")
            except Exception as exc:
                QMessageBox.critical(self, "Error", f"Failed to restore database: {exc}")

    def delete_backup(self):
        selected_items = self.backup_table.selectedItems()
        if not selected_items:
            QMessageBox.warning(self, "No Selection", "Please select a backup to delete.")
            return

        selected_row = selected_items[0].row()
        backup_file_name = self.backup_table.item(selected_row, 0).text()
        backup_file_path = self.backup_dir / backup_file_name

        reply = QMessageBox.question(
            self,
            "Confirm Delete",
            f"Are you sure you want to delete '{backup_file_name}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if reply == QMessageBox.StandardButton.Yes:
            try:
                backup_file_path.unlink()
                self.populate_backup_list()
                QMessageBox.information(self, "Success", "Backup deleted successfully.")
            except Exception as exc:
                QMessageBox.critical(self, "Error", f"Failed to delete backup: {exc}")

    def populate_backup_list(self):
        self.backup_table.setRowCount(0)
        self._ensure_backup_dir_exists()

        try:
            backup_files = [f for f in os.listdir(self.backup_dir) if f.endswith(".db")]
        except FileNotFoundError:
            backup_files = []

        for file_name in sorted(backup_files, reverse=True):
            file_path = self.backup_dir / file_name
            try:
                stat = file_path.stat()
                creation_time = datetime.fromtimestamp(stat.st_ctime).strftime("%Y-%m-%d %H:%M:%S")
                file_size_kb = f"{stat.st_size / 1024:.2f}"

                row_position = self.backup_table.rowCount()
                self.backup_table.insertRow(row_position)
                self.backup_table.setItem(row_position, 0, QTableWidgetItem(file_name))
                self.backup_table.setItem(row_position, 1, QTableWidgetItem(creation_time))
                self.backup_table.setItem(row_position, 2, QTableWidgetItem(file_size_kb))
            except Exception:
                continue


class DatabaseHubWidget(QWidget):
    """Container for database maintenance tabs."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("DatabaseHubWidget")
        self.setStyleSheet(
            """
            QWidget#DatabaseHubWidget {
                background: #F8FAFC;
            }
            QTabWidget::pane {
                border: 1px solid #E2E8F0;
                border-radius: 10px;
                background: #FFFFFF;
            }
            QTabBar::tab {
                background: #E2E8F0;
                color: #1E293B;
                padding: 10px 18px;
                border-top-left-radius: 8px;
                border-top-right-radius: 8px;
                margin-right: 4px;
            }
            QTabBar::tab:selected {
                background: #2563EB;
                color: #FFFFFF;
            }
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)

        self.tabWidget = QTabWidget(self)
        self.tabWidget.setTabPosition(QTabWidget.TabPosition.North)
        self.tabWidget.setDocumentMode(True)

        self.config_tab = DatabaseConfigWidget(self)
        self.backup_tab = DatabaseBackupWidget(self)

        self.tabWidget.addTab(self.config_tab, "⚙️ Database Configuration")
        self.tabWidget.addTab(self.backup_tab, "💾 Backup & Restore")

        layout.addWidget(self.tabWidget)
