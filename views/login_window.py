import hashlib
import os
import sqlite3
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QIcon, QColor, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
    QGraphicsDropShadowEffect,
)

from utils.db_path_resolver import get_resource_path
from utils.module_permissions import ensure_user_permissions_schema, get_user_permissions


class LoginWindow(QWidget):
    """Fast authentication window for SuperPOS."""

    login_successful = Signal(dict)

    def __init__(self, database: str | Path | None = None, parent=None, on_login_success: Callable[[dict], None] | None = None):
        super().__init__(parent)
        self.setObjectName("loginRoot")
        self.setWindowFlags(Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._on_login_success = on_login_success
        if database is None or database == "super_pos.db":
            database = get_resource_path("super_pos.db")
        self.database_path = database if database == ":memory:" else Path(database).resolve()
        self.setWindowTitle(f"Secure Login | {self._shop_name()}")
        self._build_ui()
        self.setWindowState(Qt.WindowState.WindowFullScreen)
        self._center_login_card()

    def _build_ui(self) -> None:
        self.setStyleSheet("""
            QWidget#loginRoot { background: transparent; }
            QFrame#loginCard { background-color: rgba(10, 18, 36, 0.88); border: 2px solid #2563eb; border-radius: 16px; }
            QLabel#branding { color: #60a5fa; font-size: 24px; font-weight: 800; border: 2px solid #2563eb; border-radius: 8px; padding: 6px 12px; background: rgba(15, 23, 42, 0.6); }
            QLabel#fieldLabel { color: #60a5fa; font-size: 12px; font-weight: 700; border: none; background: transparent; }
            QLineEdit { background: #172033; color: #f8fafc; border: 1px solid #475569; border-radius: 7px; padding: 11px; }
            QLineEdit:focus { border: 2px solid #2563eb; background: #1e293b; }
            QLabel#agencyLabel { color: #007BFF; font-size: 26px; font-weight: bold; font-style: italic; letter-spacing: 2px; border: none; background: transparent; }
            QPushButton#loginButton { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1d4ed8, stop:1 #2563eb); color: white; border: 1px solid #3b82f6; border-radius: 7px; padding: 12px; font-weight: 800; }
            QPushButton#loginButton:hover { background: #2563eb; }
        """)
        self.login_card = QFrame(self)
        self.login_card.setObjectName("loginCard")
        self.login_card.setFixedSize(420, 560)
        shadow = QGraphicsDropShadowEffect(self.login_card)
        shadow.setBlurRadius(42)
        shadow.setOffset(0, 0)
        shadow.setColor(QColor(37, 99, 235, 230))
        shadow.setBlurRadius(45)
        self.login_card.setGraphicsEffect(shadow)

        layout = QVBoxLayout(self.login_card)
        layout.setContentsMargins(34, 32, 34, 32)
        layout.setSpacing(9)
        branding = QLabel(self._shop_name())
        branding.setObjectName("branding")
        branding.setAlignment(Qt.AlignmentFlag.AlignCenter)
        username_label = QLabel("USERNAME")
        username_label.setObjectName("fieldLabel")
        self.username_input = QLineEdit()
        self.username_input.setPlaceholderText("Enter username")
        self.username_input.returnPressed.connect(self.handle_login)
        password_label = QLabel("PASSWORD")
        password_label.setObjectName("fieldLabel")
        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText("Enter password")
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.returnPressed.connect(self.handle_login)
        self.password_toggle = QAction(QIcon.fromTheme("view-visible"), "Show password", self)
        self.password_toggle.setToolTip("Show password")
        self.password_toggle.setCheckable(True)
        self.password_toggle.toggled.connect(self._toggle_password)
        self.password_input.addAction(self.password_toggle, QLineEdit.ActionPosition.TrailingPosition)
        self.login_button = QPushButton("LOGIN TO TERMINAL")
        self.login_button.setObjectName("loginButton")
        self.login_button.clicked.connect(self.handle_login)
        agency_label = QLabel("ITALO\nDIGITAL")
        agency_label.setObjectName("agencyLabel")
        agency_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        agency_glow = QGraphicsDropShadowEffect(agency_label)
        agency_glow.setColor(QColor("#007BFF"))
        agency_glow.setOffset(0, 0)
        agency_glow.setBlurRadius(18)
        agency_label.setGraphicsEffect(agency_glow)
        layout.addWidget(branding)
        layout.addSpacing(18)
        layout.addWidget(username_label)
        layout.addWidget(self.username_input)
        layout.addSpacing(8)
        layout.addWidget(password_label)
        layout.addWidget(self.password_input)
        layout.addSpacing(18)
        layout.addWidget(self.login_button)
        layout.addSpacing(16)
        layout.addWidget(agency_label)
        layout.addStretch()

    def _shop_name(self) -> str:
        """Read the configured shop name without requiring the full database manager."""
        try:
            connection = sqlite3.connect(self.database_path)
            row = connection.execute(
                "SELECT value FROM app_settings WHERE key = 'shop_name'"
            ).fetchone()
            connection.close()
            return str(row[0]).strip() if row and row[0] else "SuperPOS"
        except sqlite3.Error:
            return "SuperPOS"


    def _toggle_password(self, visible: bool) -> None:
        self.password_input.setEchoMode(QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password)
        self.password_toggle.setToolTip("Hide password" if visible else "Show password")

    def _center_login_card(self) -> None:
        if not hasattr(self, "login_card"):
            return
        self.login_card.move((self.width() - self.login_card.width()) // 2, (self.height() - self.login_card.height()) // 2)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._center_login_card()

    def handle_login(self) -> None:
        username = self.username_input.text().strip()
        password = self.password_input.text()
        if not username or not password:
            QMessageBox.warning(self, "Input Error", "Username and password cannot be empty.")
            return
        connection = None
        try:
            connection = sqlite3.connect(self.database_path)
            ensure_user_permissions_schema(connection)
            user_row = connection.execute(
                """
                SELECT user_id, username, role, full_name, password_hash,
                       account_status, permissions_json
                FROM users WHERE LOWER(username) = LOWER(?)
                """,
                (username,),
            ).fetchone()
            if not user_row:
                QMessageBox.warning(self, "Login Failed", "The specified username does not exist.")
                return
            (
                user_id,
                db_username,
                role,
                full_name,
                db_hash,
                account_status,
                _permissions_json,
            ) = user_row
            if account_status != "Active":
                QMessageBox.critical(self, "Account Disabled", f"The account for '{db_username}' is disabled.")
                return
            input_hash = hashlib.sha256(password.encode()).hexdigest()
            if db_hash != input_hash and db_hash != password:
                QMessageBox.warning(self, "Login Failed", "The password you entered is incorrect.")
                self.password_input.clear()
                self.password_input.setFocus()
                return
            user_info = {
                "id": user_id,
                "username": db_username,
                "role": role,
                "display_name": full_name,
                "permissions": sorted(get_user_permissions(connection, user_id)),
            }
            if self._on_login_success is not None:
                self._on_login_success(user_info)
            self.login_successful.emit(user_info)
            self.close()
        except sqlite3.Error as error:
            QMessageBox.critical(self, "Database Error", f"An error occurred while authenticating: {error}")
        finally:
            if connection is not None:
                connection.close()


if __name__ == "__main__":
    import sys
    app = QApplication(sys.argv)
    window = LoginWindow(database=get_resource_path("super_pos.db"))
    window.showFullScreen()
    sys.exit(app.exec())
