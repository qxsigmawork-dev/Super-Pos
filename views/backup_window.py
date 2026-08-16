
import sys
import os
import shutil
from datetime import datetime
from PySide6.QtWidgets import (
    QApplication, QDialog, QVBoxLayout, QPushButton, QTableWidget,
    QTableWidgetItem, QMessageBox, QHeaderView, QAbstractItemView
)
from PySide6.QtCore import Qt, QDir
from PySide6.QtGui import QIcon
from utils.db_path_resolver import get_resource_path

class BackupWindow(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Database Backup & Recovery Center")
        self.setMinimumSize(600, 400)

        self.db_path = get_resource_path("super_pos.db")
        self.backup_dir = get_resource_path("backups")
        self._ensure_backup_dir_exists()

        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(10, 10, 10, 10)
        self.layout.setSpacing(10)

        self.create_backup_btn = QPushButton("➕ Create New Backup Now")
        self.create_backup_btn.clicked.connect(self.create_backup)
        self.layout.addWidget(self.create_backup_btn)

        self.backup_table = QTableWidget()
        self.backup_table.setColumnCount(3)
        self.backup_table.setHorizontalHeaderLabels(["File Name", "Creation Date/Time", "File Size (KB)"])
        self.backup_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.backup_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.backup_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.layout.addWidget(self.backup_table)

        self.restore_backup_btn = QPushButton("🔄 Restore Selected Backup")
        self.restore_backup_btn.clicked.connect(self.restore_backup)
        self.layout.addWidget(self.restore_backup_btn)

        self.delete_backup_btn = QPushButton("🗑️ Delete Selected")
        self.delete_backup_btn.clicked.connect(self.delete_backup)
        self.layout.addWidget(self.delete_backup_btn)

        self.populate_backup_list()

    def _ensure_backup_dir_exists(self):
        if not os.path.exists(self.backup_dir):
            os.makedirs(self.backup_dir)

    def create_backup(self):
        self._ensure_backup_dir_exists()
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_file_name = f"backup_superpos_{timestamp}.db"
        backup_file_path = os.path.join(self.backup_dir, backup_file_name)

        try:
            shutil.copy(self.db_path, backup_file_path)
            QMessageBox.information(self, "Success", f"Backup created successfully: {backup_file_name}")
            self.populate_backup_list()
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to create backup: {e}")

    def restore_backup(self):
        selected_items = self.backup_table.selectedItems()
        if not selected_items:
            QMessageBox.warning(self, "No Selection", "Please select a backup to restore.")
            return

        selected_row = selected_items[0].row()
        backup_file_name = self.backup_table.item(selected_row, 0).text()
        backup_file_path = os.path.join(self.backup_dir, backup_file_name)

        reply = QMessageBox.question(self, "Confirm Restore",
                                     f"""Are you sure you want to restore '{backup_file_name}'?
This will overwrite the current database.""",
                                     QMessageBox.Yes | QMessageBox.No, QMessageBox.No)

        if reply == QMessageBox.Yes:
            try:
                shutil.copy(backup_file_path, self.db_path)
                QMessageBox.information(self, "Success", "Database restored successfully.")
            except Exception as e:
                QMessageBox.critical(self, "Error", f"Failed to restore database: {e}")

    def delete_backup(self):
        selected_items = self.backup_table.selectedItems()
        if not selected_items:
            QMessageBox.warning(self, "No Selection", "Please select a backup to delete.")
            return

        selected_row = selected_items[0].row()
        backup_file_name = self.backup_table.item(selected_row, 0).text()
        backup_file_path = os.path.join(self.backup_dir, backup_file_name)

        reply = QMessageBox.question(self, "Confirm Delete",
                                     f"Are you sure you want to delete '{backup_file_name}'?",
                                     QMessageBox.Yes | QMessageBox.No, QMessageBox.No)

        if reply == QMessageBox.Yes:
            try:
                os.remove(backup_file_path)
                self.populate_backup_list()
                QMessageBox.information(self, "Success", "Backup deleted successfully.")
            except Exception as e:
                QMessageBox.critical(self, "Error", f"Failed to delete backup: {e}")

    def populate_backup_list(self):
        self.backup_table.setRowCount(0)
        self._ensure_backup_dir_exists()
        
        try:
            backup_files = [f for f in os.listdir(self.backup_dir) if f.endswith('.db')]
        except FileNotFoundError:
            backup_files = [] # In case the directory is deleted after the check

        for file_name in sorted(backup_files, reverse=True):
            file_path = os.path.join(self.backup_dir, file_name)
            try:
                stat = os.stat(file_path)
                creation_time = datetime.fromtimestamp(stat.st_ctime).strftime('%Y-%m-%d %H:%M:%S')
                file_size_kb = f"{stat.st_size / 1024:.2f}"

                row_position = self.backup_table.rowCount()
                self.backup_table.insertRow(row_position)
                self.backup_table.setItem(row_position, 0, QTableWidgetItem(file_name))
                self.backup_table.setItem(row_position, 1, QTableWidgetItem(creation_time))
                self.backup_table.setItem(row_position, 2, QTableWidgetItem(file_size_kb))
            except Exception:
                # Could be a permissions error or file got deleted during the loop
                continue 

if __name__ == '__main__':
    app = QApplication(sys.argv)
    db_path = get_resource_path("super_pos.db")
    if not os.path.exists(db_path):
        QMessageBox.critical(
            None,
            "Database Not Found",
            f"The expected database file was not found at:\n{db_path}\n\nPlease create or restore the real SuperPOS database before using this tool."
        )
        sys.exit(1)

    window = BackupWindow()
    window.show()
    sys.exit(app.exec())
