import hashlib
import sqlite3
from pathlib import Path
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QVBoxLayout, QWidget
)
from utils.db_path_resolver import get_resource_path

class LoginWindow(QWidget):
    """
    Authentication window that verifies credentials against the 'users' table
    and launches the main application.
    """
    login_successful = Signal(dict)

    def __init__(self, database: str | Path | None = None, parent=None):
        super().__init__(parent)
        if database is None or (isinstance(database, str) and database == "super_pos.db"):
            database = get_resource_path("super_pos.db")
        self.database_path = Path(database).resolve()
        self._build_ui()

    def _build_ui(self) -> None:
        """Constructs the user interface for the login window."""
        self.setWindowTitle("Secure Login | Super Stationers and Sports")
        self.setFixedSize(470, 430)
        self.setStyleSheet("""
            QWidget { background:#F8FAFC; color:#1E293B; font-family:'Segoe UI'; font-size:13px; }
            QFrame#entryPanel { background:#FFFFFF; border:2px solid #2563EB; border-radius:16px; }
            QLabel#title { color:#1E3A8A; font-size:26px; font-weight:800; letter-spacing:1px; }
            QLabel#subtitle { color:#475569; font-size:13px; }
            QLineEdit { background:#FFFFFF; color:#1E293B; border:1px solid #94A3B8; border-radius:8px; padding:10px; }
            QLineEdit:focus { border:2px solid #2563EB; }
            QPushButton#loginButton { background:#2563EB; color:#FFFFFF; border:1px solid #2563EB; border-radius:8px; padding:10px 16px; font-weight:700; }
            QPushButton#loginButton:hover { background:#1D4ED8; }
        """)
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(32, 28, 32, 28)
        
        panel = QFrame()
        panel.setObjectName("entryPanel")
        
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(32, 28, 32, 28)
        layout.setSpacing(14)
        
        title = QLabel("SECURE ACCESS")
        title.setObjectName("title")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        
        subtitle = QLabel("SUPER STATIONERS & SPORTS\\nSign in to continue")
        subtitle.setObjectName("subtitle")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        
        self.username_input = QLineEdit()
        self.username_input.setPlaceholderText("Username")
        
        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText("Password")
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.returnPressed.connect(self.handle_login)
        
        self.login_button = QPushButton("LOGIN SECURELY")
        self.login_button.setObjectName("loginButton")
        self.login_button.clicked.connect(self.handle_login)
        
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addSpacing(8)
        layout.addWidget(self.username_input)
        layout.addWidget(self.password_input)
        layout.addWidget(self.login_button)
        
        root_layout.addWidget(panel)

    def handle_login(self) -> None:
        """
        Handles the authentication process by hashing the password and
        verifying it against the 'users' table in the database.
        """
        username = self.username_input.text().strip()
        password = self.password_input.text()

        if not username or not password:
            QMessageBox.warning(self, "Input Error", "Username and password cannot be empty.")
            return

        conn = None
        try:
            conn = sqlite3.connect(self.database_path)
            cursor = conn.cursor()

            # Query the database using the correct schema
            cursor.execute(
                "SELECT user_id, username, role, full_name, password_hash, account_status FROM users WHERE LOWER(username) = LOWER(?)",
                (username,)
            )
            user_row = cursor.fetchone()

            if not user_row:
                QMessageBox.warning(self, "Login Failed", "The specified username does not exist.")
                return

            user_id, db_username, role, full_name, db_hash, account_status = user_row

            if account_status != 'Active':
                QMessageBox.critical(self, "Account Disabled", f"The account for '{db_username}' is disabled. Please contact an administrator.")
                return

            # Hash the entered password for comparison
            input_hash = hashlib.sha256(password.encode()).hexdigest()

            # Check hashed password, with a fallback to plaintext for legacy/testing
            if db_hash == input_hash or db_hash == password:
                # --- Successful Login ---
                print(f"Authentication successful for user: {db_username} (Role: {role})")
                
                user_info = {
                    'id': user_id,
                    'username': db_username,
                    'role': role,
                    'display_name': full_name
                }
                
                self.login_successful.emit(user_info)
                self.close() # Close the login window gracefully
            else:
                # --- Failed Login ---
                QMessageBox.warning(self, "Login Failed", "The password you entered is incorrect.")
                self.password_input.clear()
                self.password_input.setFocus()

        except sqlite3.Error as e:
            QMessageBox.critical(self, "Database Error", f"An error occurred while trying to authenticate: {e}")
            print(f"Database error: {e}")
        finally:
            if conn:
                conn.close()

if __name__ == "__main__":
    import sys
    # This is necessary to find the 'views' module when running directly
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    
    app = QApplication(sys.argv)
    
    # In a real run, the main.py would ensure the DB path is correct.
    # For testing, we point to the project root.
    db_path = get_resource_path("super_pos.db")
    
    window = LoginWindow(database=db_path)
    window.show()
    
    sys.exit(app.exec())
