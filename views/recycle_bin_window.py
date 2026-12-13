from __future__ import annotations

import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from db_helper import DB_PATH
from services.recycle_bin import ensure_recycle_bin_schema, list_items, restore


class RecycleBinWindow(QWidget):
    """Restore supported deleted records before their 30-day expiry."""

    def __init__(self, db_manager=None, parent=None):
        super().__init__(parent)
        self.db = db_manager
        self.connection = db_manager.connection if db_manager is not None else sqlite3.connect(DB_PATH)
        self.connection.row_factory = sqlite3.Row
        self._owns_connection = db_manager is None
        ensure_recycle_bin_schema(self.connection)
        self.setWindowTitle("30-Day Recycle Bin")
        self.resize(900, 560)
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            ["ID", "Entity", "Record", "Deleted At", "Days Remaining"]
        )
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setMinimumSectionSize(60)
        for column, width in enumerate((60, 140, 250, 195, 185)):
            self.table.setColumnWidth(column, width)
        layout.addWidget(self.table)
        buttons = QHBoxLayout()
        restore_button = QPushButton("Restore Selected")
        restore_button.clicked.connect(self._restore_selected)
        refresh_button = QPushButton("Refresh / Purge Expired")
        restore_button.setMinimumWidth(165)
        refresh_button.setMinimumWidth(210)
        restore_button.setMinimumHeight(36)
        refresh_button.setMinimumHeight(36)
        refresh_button.clicked.connect(self.load_items)
        buttons.addWidget(restore_button)
        buttons.addWidget(refresh_button)
        layout.addLayout(buttons)
        self.load_items()

    def load_items(self) -> None:
        try:
            items = list_items(self.connection)
        except (sqlite3.Error, ValueError) as error:
            QMessageBox.critical(self, "Recycle Bin Error", f"Could not load recycle-bin items.\n{error}")
            return
        self.table.setRowCount(0)
        for item in items:
            row = self.table.rowCount()
            self.table.insertRow(row)
            for col, value in enumerate(
                (
                    item["id"],
                    item["entity_type"],
                    item["summary"],
                    item["deleted_at"],
                    item["days_remaining"],
                )
            ):
                self.table.setItem(row, col, QTableWidgetItem(str(value)))

    def _restore_selected(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            QMessageBox.warning(self, "Select Item", "Select a deleted record to restore.")
            return
        recycle_id = int(self.table.item(row, 0).text())
        try:
            restore(self.connection, recycle_id)
            QMessageBox.information(self, "Restored", "The record has been restored to its original place.")
            self.load_items()
        except (sqlite3.Error, ValueError, LookupError) as error:
            QMessageBox.critical(
                self,
                "Restore Failed",
                f"The record could not be restored. Resolve any conflicting ID or unique value and try again.\n{error}",
            )

    def closeEvent(self, event) -> None:
        if self._owns_connection:
            self.connection.close()
        super().closeEvent(event)
