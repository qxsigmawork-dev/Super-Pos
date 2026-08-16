
import sys
import time
from pathlib import Path
from PySide6.QtCore import Qt, QSize, QThread, Signal, QPoint
from PySide6.QtGui import QIcon, QFont, QScreen
from PySide6.QtWidgets import (
    QApplication, QDialog, QFrame, QHBoxLayout, QLabel,
    QMessageBox, QProgressBar, QPushButton, QVBoxLayout, QWidget, QComboBox
)
from utils.db_path_resolver import get_resource_path

class BackupWorker(QThread):
    """
    Simulates a network-dependent backup/restore operation in a worker thread
    to keep the UI responsive.
    """
    progress = Signal(int)
    finished = Signal(bool, str)  # success: bool, message: str

    def __init__(self, operation_type: str):
        super().__init__()
        self.operation_type = operation_type
        self.is_running = True

    def run(self):
        """Simulates a time-consuming task."""
        try:
            for i in range(1, 101):
                if not self.is_running:
                    break
                time.sleep(0.05)  # Simulate work
                self.progress.emit(i)
            
            if self.is_running:
                # Simulate a network error for demonstration
                # self.finished.emit(False, "Network Error: Could not connect to the cloud server.")
                self.finished.emit(True, f"{self.operation_type.capitalize()} completed successfully.")

        except Exception as e:
            self.finished.emit(False, f"An unexpected error occurred: {e}")

    def stop(self):
        self.is_running = False


class CloudBackupDialog(QDialog):
    """A professional dialog for managing cloud backups."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._build_ui()
        self.center_on_screen()
        self.worker = None

    def _build_ui(self):
        """Construct the user interface."""
        self.setWindowTitle("Cloud Backup & Sync")
        self.setWindowIcon(QIcon(str(get_resource_path("assets/db.png"))))
        self.resize(680, 480)
        self.setMinimumSize(600, 400)
        
        # Professional QSS for a clean white and blue theme
        self.setStyleSheet("""
            QDialog {
                background-color: #F8FAFC;
                color: #1E293B;
                font-family: 'Segoe UI', Arial, sans-serif;
            }
            QFrame#Header {
                background-color: #FFFFFF;
                border-bottom: 2px solid #2563EB;
            }
            QLabel#Title {
                font-size: 20px;
                font-weight: 700;
                color: #1E293B;
            }
            QLabel#SyncStatus {
                font-size: 13px;
                font-weight: 500;
                color: #2563EB;
            }
            QFrame.Card {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 8px;
            }
            QLabel.CardTitle {
                font-size: 12px;
                font-weight: 600;
                color: #475569;
                text-transform: uppercase;
            }
            QLabel.CardValue {
                font-size: 18px;
                font-weight: 700;
                color: #1E293B;
            }
            QProgressBar {
                background-color: #FFFFFF;
                border: 1px solid #94A3B8;
                border-radius: 5px;
                text-align: center;
                color: #475569;
                font-weight: 600;
            }
            QProgressBar::chunk {
                background-color: #2563EB;
                border-radius: 4px;
            }
            QPushButton#PrimaryAction {
                background-color: #2563EB;
                color: #FFFFFF;
                font-weight: 700;
                border-radius: 6px;
                padding: 12px 20px;
                border: 1px solid #2563EB;
            }
            QPushButton#PrimaryAction:hover {
                background-color: #1D4ED8;
            }
            QPushButton {
                background-color: #2563EB;
                color: #FFFFFF;
                font-weight: 700;
                border-radius: 6px;
                padding: 10px 16px;
                border: 1px solid #2563EB;
            }
            QPushButton:hover {
                background-color: #1D4ED8;
            }
            QComboBox {
                background-color: #FFFFFF;
                border: 1px solid #CBD5E1;
                border-radius: 6px;
                padding: 8px;
                color: #1E293B;
            }
            QComboBox:hover {
                border-color: #2563EB;
            }
            QComboBox::drop-down {
                border: none;
            }
        """)

        # Main Layout
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 15)
        main_layout.setSpacing(20)

        # 1. Header Section
        header_frame = QFrame()
        header_frame.setObjectName("Header")
        header_frame.setFixedHeight(80)
        header_layout = QHBoxLayout(header_frame)
        header_layout.setContentsMargins(25, 15, 25, 15)

        icon_label = QLabel()
        icon_label.setPixmap(QIcon(str(get_resource_path("assets/db.png"))).pixmap(QSize(36, 36)))
        
        title_layout = QVBoxLayout()
        title_label = QLabel("Cloud Backup")
        title_label.setObjectName("Title")
        sync_status_label = QLabel("● Connected to Cloud")
        sync_status_label.setObjectName("SyncStatus")
        title_layout.addWidget(title_label)
        title_layout.addWidget(sync_status_label)
        
        header_layout.addWidget(icon_label)
        header_layout.addSpacing(15)
        header_layout.addLayout(title_layout)
        header_layout.addStretch()

        main_layout.addWidget(header_frame)

        # 2. Middle Status Cards
        cards_layout = QHBoxLayout()
        cards_layout.setContentsMargins(25, 0, 25, 0)
        cards_layout.setSpacing(20)
        
        cards_layout.addWidget(self._create_card("Last Backup", "Today at 03:45 PM"))
        cards_layout.addWidget(self._create_card("Backup Size", "12.4 MB (3 files)"))
        cards_layout.addWidget(self._create_card("Cloud Storage", "1.2 / 5.0 GB Used"))
        
        main_layout.addLayout(cards_layout)

        # 3. Progress Bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFormat("Idle")
        
        progress_layout = QHBoxLayout()
        progress_layout.setContentsMargins(25, 0, 25, 0)
        progress_layout.addWidget(self.progress_bar)
        main_layout.addLayout(progress_layout)
        main_layout.addStretch()

        # 4. Action Controls
        controls_layout = QHBoxLayout()
        controls_layout.setContentsMargins(25, 0, 25, 0)
        controls_layout.setSpacing(10)

        self.auto_backup_combo = QComboBox()
        self.auto_backup_combo.addItems(["Auto-Backup: Daily", "Auto-Backup: Weekly", "Auto-Backup: Manual"])

        self.restore_button = QPushButton("Restore from Cloud")
        self.restore_button.clicked.connect(lambda: self.start_operation("restore"))

        self.backup_button = QPushButton("Backup Now")
        self.backup_button.setObjectName("PrimaryAction")
        self.backup_button.clicked.connect(lambda: self.start_operation("backup"))

        controls_layout.addWidget(self.auto_backup_combo)
        controls_layout.addStretch()
        controls_layout.addWidget(self.restore_button)
        controls_layout.addWidget(self.backup_button)

        main_layout.addLayout(controls_layout)

    def _create_card(self, title: str, value: str) -> QFrame:
        """Factory method to create a status card widget."""
        card = QFrame()
        card.setObjectName("Card")
        card_layout = QVBoxLayout(card)
        card_layout.setSpacing(5)
        
        title_label = QLabel(title)
        title_label.setObjectName("CardTitle")
        
        value_label = QLabel(value)
        value_label.setObjectName("CardValue")

        card_layout.addWidget(title_label)
        card_layout.addWidget(value_label)
        
        return card

    def center_on_screen(self):
        """Centers the dialog on the active screen."""
        try:
            center_point = self.screen().availableGeometry().center()
            frame_geometry = self.frameGeometry()
            frame_geometry.moveCenter(center_point)
            self.move(frame_geometry.topLeft())
        except AttributeError:
            # Fallback for systems without full screen geometry support
            self.move(200, 200)

    def start_operation(self, op_type: str):
        """Starts the backup or restore worker thread."""
        if self.worker and self.worker.isRunning():
            QMessageBox.warning(self, "In Progress", "An operation is already in progress.")
            return

        self.progress_bar.setValue(0)
        self.progress_bar.setFormat(f"{op_type.capitalize()} in progress... %p%")
        self.backup_button.setEnabled(False)
        self.restore_button.setEnabled(False)

        # Placeholder: This is where you'd gather data for the backup
        self.worker = BackupWorker(op_type)
        self.worker.progress.connect(self.update_progress)
        self.worker.finished.connect(self.on_operation_finished)
        self.worker.start()

    def update_progress(self, value: int):
        """Updates the progress bar."""
        self.progress_bar.setValue(value)

    def on_operation_finished(self, success: bool, message: str):
        """Handles the completion of the worker thread."""
        self.progress_bar.setFormat("Idle")
        self.backup_button.setEnabled(True)
        self.restore_button.setEnabled(True)

        if success:
            QMessageBox.information(self, "Success", message)
            self.progress_bar.setValue(100) # Ensure it shows complete
        else:
            QMessageBox.critical(self, "Operation Failed", message)
            # Handle different error types here, e.g., network, permissions
            self.progress_bar.setValue(0) # Reset on failure

    def closeEvent(self, event):
        """Ensures the worker thread is stopped before closing."""
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait() # Wait for the thread to finish
        event.accept()

if __name__ == '__main__':
    app = QApplication(sys.argv)
    dialog = CloudBackupDialog()
    dialog.show()
    sys.exit(app.exec())
