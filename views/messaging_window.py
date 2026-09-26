"""Simple placeholder messaging window. This module is intentionally blank for now."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


class MessagingWindow(QWidget):
    """Placeholder window for the messaging module while it is rebuilt."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Messages")
        self.resize(800, 500)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        placeholder = QLabel("Messages Under Construction")
        placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        placeholder.setWordWrap(True)
        placeholder.setStyleSheet(
            """
            QLabel {
                font-size: 24px;
                font-weight: 600;
                color: #475569;
                background: transparent;
            }
            """
        )
        layout.addWidget(placeholder)
