import hashlib
import os
import sqlite3
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from db_helper import DB_PATH
from utils.db_path_resolver import get_resource_path


def ensure_users_table(db: str | Path | sqlite3.Connection | None = None) -> None:
    """Ensure the users table exists in the database."""
    try:
        if isinstance(db, sqlite3.Connection):
            conn = db
            should_close = False
        else:
            target_path = db if db is not None else DB_PATH
            conn = sqlite3.connect(target_path)
            should_close = True

        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('Admin', 'Cashier', 'Salesman')),
                phone_number TEXT,
                account_status TEXT NOT NULL DEFAULT 'Active' CHECK(account_status IN ('Active', 'Disabled')),
                allow_discount_override INTEGER DEFAULT 0,
                allow_inventory_deletion INTEGER DEFAULT 0,
                view_profit_reports INTEGER DEFAULT 0
            )
        """)
        conn.commit()
        if should_close:
            conn.close()
    except sqlite3.Error as e:
        print(f"Error ensuring users table: {e}")


def has_registered_users(db: str | Path | sqlite3.Connection | None = None) -> bool:
    """Check if the users table has at least one registered user."""
    ensure_users_table(db)
    try:
        if isinstance(db, sqlite3.Connection):
            cursor = db.cursor()
            count = cursor.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            return count > 0
        else:
            target_path = db if db is not None else DB_PATH
            with sqlite3.connect(target_path) as conn:
                cursor = conn.cursor()
                count = cursor.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                return count > 0
    except sqlite3.Error:
        return False


class SetupAdminWindow(QWidget):
    """First-time admin onboarding wizard matching the sleek neon blue frameless theme."""

    setup_successful = Signal(dict)

    def __init__(
        self,
        database: str | Path | None = None,
        parent=None,
        on_success: Callable[[dict], None] | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Create Admin Account | SuperPOS")
        self.setObjectName("setupRoot")

        # Frameless and translucent floating aesthetic matching Login/Activation windows
        self.setWindowFlags(Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.StrongFocus)
        self._on_success = on_success

        if database is None or database == "super_pos.db":
            database = get_resource_path("super_pos.db")
        self.database_path = database if database == ":memory:" else Path(database).resolve()
        ensure_users_table(self.database_path)

        self._build_ui()
        self.setWindowState(Qt.WindowState.WindowFullScreen)
        self._center_card()

    def _build_ui(self) -> None:
        self.setStyleSheet("""
            QWidget#setupRoot { background: transparent; }
            QFrame#setupCard {
                background-color: rgba(10, 18, 36, 0.94);
                border: 2px solid #2563eb;
                border-radius: 16px;
            }
            QLabel#titleLabel {
                color: #60a5fa;
                font-size: 22px;
                font-weight: 800;
                border: 2px solid #2563eb;
                border-radius: 8px;
                padding: 6px 14px;
                background: rgba(15, 23, 42, 0.6);
            }
            QLabel#subtitleLabel {
                color: #94a3b8;
                font-size: 12px;
                font-weight: 600;
                border: none;
                background: transparent;
            }
            QLabel#fieldLabel {
                color: #60a5fa;
                font-size: 11px;
                font-weight: 700;
                letter-spacing: 1px;
                border: none;
                background: transparent;
            }
            QLineEdit {
                background: #172033;
                color: #f8fafc;
                border: 1px solid #475569;
                border-radius: 7px;
                padding: 11px;
                font-size: 13px;
                font-weight: 600;
            }
            QLineEdit:focus {
                border: 2px solid #2563eb;
                background: #1e293b;
            }
            QPushButton#createButton {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1d4ed8, stop:1 #2563eb);
                color: white;
                border: 1px solid #3b82f6;
                border-radius: 7px;
                padding: 12px;
                font-size: 14px;
                font-weight: 800;
                letter-spacing: 1px;
            }
            QPushButton#createButton:hover {
                background: #2563eb;
            }
            QLabel#errorLabel {
                color: #ef4444;
                font-size: 12px;
                font-weight: 700;
                border: none;
                background: transparent;
            }
            QLabel#agencyLabel {
                color: #007BFF;
                font-size: 20px;
                font-weight: bold;
                font-style: italic;
                letter-spacing: 2px;
                border: none;
                background: transparent;
            }
        """)

        # Main Setup Card Frame
        self.card = QFrame(self)
        self.card.setObjectName("setupCard")
        self.card.setFixedSize(440, 560)

        # Neon Glow on Card
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(45)
        shadow.setOffset(0, 0)
        shadow.setColor(QColor(37, 99, 235, 230))
        self.card.setGraphicsEffect(shadow)

        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(36, 32, 36, 32)
        layout.setSpacing(10)

        # Title Label
        title_label = QLabel("Create Admin Account")
        title_label.setObjectName("titleLabel")
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title_label)

        # Subtitle
        sub_label = QLabel("First-Time System Onboarding Wizard")
        sub_label.setObjectName("subtitleLabel")
        sub_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(sub_label)

        layout.addSpacing(10)

        # Full Name / Display Name
        name_label = QLabel("FULL NAME")
        name_label.setObjectName("fieldLabel")
        layout.addWidget(name_label)
        self.fullname_input = QLineEdit()
        self.fullname_input.setPlaceholderText("Enter administrator name (e.g. Owner)")
        layout.addWidget(self.fullname_input)

        layout.addSpacing(6)

        # Username Input
        user_label = QLabel("USERNAME")
        user_label.setObjectName("fieldLabel")
        layout.addWidget(user_label)
        self.username_input = QLineEdit()
        self.username_input.setPlaceholderText("Enter admin username")
        self.username_input.returnPressed.connect(self.handle_create_account)
        layout.addWidget(self.username_input)

        layout.addSpacing(6)

        # Password Input
        pass_label = QLabel("PASSWORD")
        pass_label.setObjectName("fieldLabel")
        layout.addWidget(pass_label)
        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText("Enter secure password")
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.returnPressed.connect(self.handle_create_account)
        layout.addWidget(self.password_input)

        # Error label
        self.error_label = QLabel("")
        self.error_label.setObjectName("errorLabel")
        self.error_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        layout.addWidget(self.error_label)

        layout.addSpacing(10)

        # Create Account Button
        self.create_btn = QPushButton("CREATE ACCOUNT")
        self.create_btn.setObjectName("createButton")
        self.create_btn.setCursor(Qt.PointingHandCursor)
        self.create_btn.clicked.connect(self.handle_create_account)
        layout.addWidget(self.create_btn)

        layout.addSpacing(12)

        # Agency branding with neon blue glow
        agency_label = QLabel("ITALO\nDIGITAL")
        agency_label.setObjectName("agencyLabel")
        agency_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        agency_glow = QGraphicsDropShadowEffect(agency_label)
        agency_glow.setColor(QColor("#007BFF"))
        agency_glow.setOffset(0, 0)
        agency_glow.setBlurRadius(18)
        agency_label.setGraphicsEffect(agency_glow)
        layout.addWidget(agency_label)

        layout.addStretch()

    def _center_card(self) -> None:
        if hasattr(self, "card"):
            self.card.move(
                (self.width() - self.card.width()) // 2,
                (self.height() - self.card.height()) // 2,
            )

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._center_card()

    def handle_create_account(self) -> None:
        username = self.username_input.text().strip()
        password = self.password_input.text()
        full_name = self.fullname_input.text().strip() or "Administrator"

        if not username:
            self._show_error("Username is required!")
            self.username_input.setFocus()
            return

        if not password:
            self._show_error("Password cannot be empty!")
            self.password_input.setFocus()
            return

        password_hash = hashlib.sha256(password.encode("utf-8")).hexdigest()

        try:
            with sqlite3.connect(self.database_path) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    INSERT INTO users (
                        full_name,
                        username,
                        password_hash,
                        role,
                        account_status,
                        allow_discount_override,
                        allow_inventory_deletion,
                        view_profit_reports
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        full_name,
                        username,
                        password_hash,
                        "Admin",
                        "Active",
                        1,
                        1,
                        1,
                    ),
                )
                user_id = cursor.lastrowid
                conn.commit()

            user_info = {
                "id": user_id,
                "username": username,
                "role": "Admin",
                "display_name": full_name,
            }

            QMessageBox.information(
                self,
                "Setup Completed",
                f"Admin account '{username}' created successfully!\nPlease log in to continue.",
            )

            if self._on_success:
                self._on_success(user_info)
            self.setup_successful.emit(user_info)
            self.close()

        except sqlite3.IntegrityError:
            self._show_error(f"User '{username}' already exists. Choose a different username.")
            self.username_input.selectAll()
            self.username_input.setFocus()
        except sqlite3.Error as e:
            self._show_error(f"Database error: {e}")

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.show()


if __name__ == "__main__":
    import sys
    app = QApplication(sys.argv)
    window = SetupAdminWindow()
    window.showFullScreen()
    sys.exit(app.exec())
