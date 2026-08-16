from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget, QFrame

from utils.db_path_resolver import get_resource_path


class AIAssistantWidget(QWidget):
    """Placeholder AI assistant workspace page."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("AIAssistantWidget")
        self.setStyleSheet(
            """
            QWidget#AIAssistantWidget {
                background: #F8FAFC;
            }
            QFrame#AssistantCard {
                background: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 18px;
            }
            QLabel#AIAssistantTitle {
                color: #0F172A;
                font-size: 28px;
                font-weight: 700;
            }
            QLabel#AIAssistantSubtitle {
                color: #475569;
                font-size: 16px;
            }
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(40, 40, 40, 40)
        root.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = QFrame(self)
        card.setObjectName("AssistantCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(40, 36, 40, 36)
        card_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.setSpacing(18)

        ai_path = get_resource_path("assets/ai.png")
        icon_label = QLabel(self)
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pixmap = QPixmap(str(ai_path))
        if not pixmap.isNull():
            icon_label.setPixmap(pixmap.scaled(120, 120, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        else:
            icon_label.setText("AI")
            icon_label.setStyleSheet("font-size: 30px; font-weight: 700; color: #2563EB;")

        self.title_label = QLabel("AI Assistant")
        self.title_label.setObjectName("AIAssistantTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        subtitle = QLabel("AI Smart Tools under development.")
        subtitle.setObjectName("AIAssistantSubtitle")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card_layout.addWidget(icon_label)
        card_layout.addWidget(self.title_label)
        card_layout.addWidget(subtitle)

        root.addWidget(card)
