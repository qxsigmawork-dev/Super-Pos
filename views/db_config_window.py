
import sys
import os
import shutil
import sqlite3
import json
from pathlib import Path
from datetime import datetime

from db_helper import DB_PATH
from utils.db_path_resolver import get_resource_path
from db_helper import DB_PATH
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QGroupBox, QMessageBox, QGridLayout, QFileDialog
)
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QIcon

class DbConfigWindow(QWidget):
    """
    Database Configuration & Maintenance module.
    Provides diagnostics, optimization, and backup/restore functionality.
    """
    db_restored = Signal()
    # Refactored to use the centralized `get_resource_path` function.
    # This ensures that path resolution is consistent and works correctly in
    # both development and PyInstaller-bundled environments.
    DB_FILE = Path(DB_PATH)
    CONFIG_FILE = Path(get_resource_path("config.json"))

    def __init__(self, parent=None):
        super().__init__(parent)
        self._init_ui()
        self.update_db_stats()

    def _init_ui(self):
        """Initializes the user interface."""
        self.setWindowTitle("Database Configuration & Maintenance")
        self.setWindowIcon(QIcon(str(get_resource_path("assets/db.png"))))
        self.setMinimumWidth(700)

        main_layout = QVBoxLayout(self)

        # --- Diagnostics & Status Card ---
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
        
        # --- DB Optimization & Repair Tools ---
        tools_group = QGroupBox("Optimization & Repair Tools")
        tools_layout = QHBoxLayout(tools_group)
        
        self.optimize_btn = QPushButton("Optimize & Vacuum Database")
        self.optimize_btn.clicked.connect(self._run_vacuum_and_analyze)
        
        self.integrity_btn = QPushButton("Check DB Integrity")
        self.integrity_btn.clicked.connect(self._run_integrity_check)
        
        tools_layout.addWidget(self.optimize_btn)
        tools_layout.addWidget(self.integrity_btn)

        # --- Quick Backup & Restore Shortcut ---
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
        
        self._apply_stylesheet()

    def _apply_stylesheet(self):
        """Applies the light white and royal blue stylesheet."""
        self.setFont(QFont('Segoe UI', 10))
        stylesheet = """
            DbConfigWindow {
                background-color: #F8FAFC;
                color: #1E293B;
            }
            QGroupBox {
                background-color: #FFFFFF;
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
            QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit {
                background-color: #FFFFFF;
                color: #1E293B;
                border: 1px solid #94A3B8;
                border-radius: 6px;
                padding: 8px;
                font-weight: 600;
            }
            QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus {
                border: 2px solid #2563EB;
            }
        """
        self.setStyleSheet(stylesheet)
    
    def update_db_stats(self):
        """Queries the database and filesystem to update the displayed stats."""
        db_file = Path(self.DB_FILE)
        if not db_file.exists():
            self._set_connection_status(False, "File Not Found")
            self.db_path_label.setText(str(db_file))
            return

        try:
            # File System Stats
            self.db_path_label.setText(str(db_file))
            size_mb = db_file.stat().st_size / (1024 * 1024)
            self.db_size_label.setText(f"{size_mb:.2f} MB")

            # Database Stats
            with sqlite3.connect(str(db_file)) as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
                tables = cursor.fetchall()
                self.total_tables_label.setText(str(len(tables)))
            
            self._set_connection_status(True, "Connected & Healthy")
            
            # Backup Stats
            backup_path = self._get_backup_path()
            if backup_path.exists():
                backup_files = sorted(
                    [f for f in backup_path.iterdir() if f.is_file() and f.name.endswith(".db")],
                    key=os.path.getmtime,
                    reverse=True
                )
                if backup_files:
                    latest_backup = backup_files[0]
                    self.last_backup_label.setText(datetime.fromtimestamp(latest_backup.stat().st_mtime).strftime('%Y-%m-%d %H:%M:%S'))

        except Exception as e:
            self._set_connection_status(False, "Error")
            QMessageBox.critical(self, "Error", f"Failed to read database stats: {e}")
            
    def _set_connection_status(self, is_healthy, text):
        """Updates the connection status indicator and label."""
        color = "#39ff14" if is_healthy else "#ff4d4d"
        self.connection_status_dot.setStyleSheet(f"background-color: {color};")
        self.connection_status_label.setText(text)

    def _run_vacuum_and_analyze(self):
        """Executes VACUUM and ANALYZE commands on the database."""
        reply = QMessageBox.information(self, "Confirm Optimization", 
                                        "This will optimize the database, which may take a moment. Proceed?",
                                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.No:
            return

        try:
            db_file = Path(self.DB_FILE)
            with sqlite3.connect(str(db_file)) as conn:
                conn.execute("VACUUM;")
                conn.execute("ANALYZE;")
            QMessageBox.information(self, "Success", "Database successfully optimized and analyzed.")
            self.update_db_stats()
        except Exception as e:
            QMessageBox.critical(self, "Error", f"An error occurred during optimization: {e}")

    def _run_integrity_check(self):
        """Runs a PRAGMA integrity_check and reports the result."""
        try:
            db_file = Path(self.DB_FILE)
            with sqlite3.connect(str(db_file)) as conn:
                cursor = conn.cursor()
                cursor.execute("PRAGMA integrity_check;")
                result = cursor.fetchone()
            
            if result and result[0].lower() == 'ok':
                QMessageBox.information(self, "Integrity Check", "Database integrity check passed. No errors found.")
            else:
                msg = f"Database corruption detected!\\n\\nDetails: {result[0] if result else 'Unknown error'}"
                QMessageBox.warning(self, "Integrity Check Failed", msg)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"An error occurred during integrity check: {e}")

    def _get_backup_path(self):
        """
        Gets the backup path from config.json or returns a default path.

        This function now includes robust error handling for file reading and
        JSON parsing, ensuring the application remains stable even if the
        config file is missing, corrupted, or contains invalid data.
        """
        default_backup_path = Path(self.DB_FILE).parent / "backups"
        config_file = Path(self.CONFIG_FILE)

        if not config_file.exists():
            print(f"DEBUG: Config file not found at {config_file}. Using default backup path.")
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
            else:
                print("DEBUG: 'backup_path' not found in config.json. Using default.")
                return default_backup_path

        except json.JSONDecodeError:
            print(f"ERROR: Could not parse {config_file}. File may be corrupted. Using default backup path.")
            return default_backup_path
        except Exception as e:
            print(f"ERROR: An unexpected error occurred while reading config: {e}. Using default backup path.")
            return default_backup_path

    def _create_instant_backup(self):
        """Copies the current database to a timestamped file in the backup directory."""
        backup_dir = self._get_backup_path()
        backup_dir.mkdir(exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_filename = f"ManualBackup_{timestamp}.db"
        backup_filepath = backup_dir / backup_filename

        try:
            shutil.copy(self.DB_FILE, backup_filepath)
            msg = f"Database backed up to:\\n{backup_filepath}"
            QMessageBox.information(self, "Backup Successful", msg)
            self.update_db_stats()
        except Exception as e:
            QMessageBox.critical(self, "Backup Failed", f"Could not create backup: {e}")

    def _restore_from_backup(self):
        """Restores the database from a user-selected backup file."""
        warning_msg = (
            "<b>CRITICAL WARNING!</b><br><br>"
            "You are about to overwrite the current live database. All data entered since the backup was created WILL BE PERMANENTLY LOST.<br><br>"
            "It is strongly recommended to close the main application before proceeding.<br><br>"
            "<b>Are you absolutely sure you want to continue?</b>"
        )
        reply = QMessageBox.warning(self, "Confirm Database Restore", warning_msg,
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                    QMessageBox.StandardButton.Cancel)

        if reply == QMessageBox.StandardButton.Cancel:
            return

        backup_dir = self._get_backup_path()
        filepath, _ = QFileDialog.getOpenFileName(self, "Select Database Backup to Restore", 
                                                  str(backup_dir), "Database Files (*.db)")

        if not filepath:
            return

        try:
            shutil.copy(filepath, self.DB_FILE)
            QMessageBox.information(self, "Restore Successful", 
                                    "Database successfully restored.\\n"
                                    "Please restart the application for changes to take full effect.")
            self.db_restored.emit()
            self.update_db_stats()
        except Exception as e:
            QMessageBox.critical(self, "Restore Failed", f"Could not restore database: {e}")

if __name__ == '__main__':
    app = QApplication(sys.argv)
    if not DbConfigWindow.DB_FILE.exists():
        QMessageBox.critical(
            None,
            "Database Not Found",
            f"The expected database file was not found at:\n{DbConfigWindow.DB_FILE}\n\nPlease create or restore the real SuperPOS database before using this tool."
        )
        sys.exit(1)
    main_window = DbConfigWindow()
    main_window.show()
    sys.exit(app.exec())
