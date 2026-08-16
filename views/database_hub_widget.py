import os
import sqlite3
import json
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import (
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QWidget,
    QVBoxLayout,
)

from utils.db_path_resolver import get_resource_path


class DatabaseConfigWidget(QWidget):
    """Database health and optimization tab."""

    db_restored = Signal()
    DB_FILE = Path(get_resource_path("super_pos.db"))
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
            self.db_path_label.setText(str(db_file))
            size_mb = db_file.stat().st_size / (1024 * 1024)
            self.db_size_label.setText(f"{size_mb:.2f} MB")

            with sqlite3.connect(str(db_file)) as conn:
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
        self.db_path = Path(get_resource_path("super_pos.db"))
        self.backup_dir = Path(get_resource_path("backups"))
        self._ensure_backup_dir_exists()
        self._init_ui()
        self.populate_backup_list()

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
