
import sys
import sqlite3
import hashlib
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QComboBox, QCheckBox,
    QGridLayout, QGroupBox, QHeaderView, QMessageBox, QDialog,
    QDialogButtonBox
)
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QIcon
from utils.db_path_resolver import get_resource_path
from database.db_manager import get_shop_metadata

class PasswordChangeDialog(QDialog):
    """
    A dialog for securely changing a user's password.
    """
    def __init__(self, username, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Change Password for {username}")
        self.setMinimumWidth(350)
        self.setStyleSheet(parent.styleSheet())

        layout = QVBoxLayout(self)

        self.new_password_label = QLabel("New Password:")
        self.new_password_input = QLineEdit()
        self.new_password_input.setEchoMode(QLineEdit.EchoMode.Password)

        self.confirm_password_label = QLabel("Confirm New Password:")
        self.confirm_password_input = QLineEdit()
        self.confirm_password_input.setEchoMode(QLineEdit.EchoMode.Password)

        form_layout = QGridLayout()
        form_layout.addWidget(self.new_password_label, 0, 0)
        form_layout.addWidget(self.new_password_input, 0, 1)
        form_layout.addWidget(self.confirm_password_label, 1, 0)
        form_layout.addWidget(self.confirm_password_input, 1, 1)
        layout.addLayout(form_layout)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def get_passwords(self):
        """Returns the new password and its confirmation."""
        return self.new_password_input.text(), self.confirm_password_input.text()

class UserManagementWindow(QWidget):
    """
    User Management window.
    Provides functionalities for adding, updating, and managing user accounts.
    """
    user_updated = Signal()

    def __init__(self, db_path=None, user_info=None, parent=None):
        super().__init__(parent)
        self.db_path = db_path if db_path is not None else DB_PATH
        self.user_info = user_info or {}
        self.shop_name = str(get_shop_metadata().get("shop_name") or "Business Name")
        self.current_user_id = None
        self._init_db()
        self._init_ui()
        self.load_users()

    def _init_db(self):
        """Initializes the database and creates the users table if it doesn't exist."""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("""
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

                user_count = cursor.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                if user_count == 0:
                    default_password = "ITALO12"
                    default_hash = hashlib.sha256(default_password.encode("utf-8")).hexdigest()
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
                            "Administrator",
                            "ITALO",
                            default_hash,
                            "Admin",
                            "Active",
                            1,
                            1,
                            1,
                        ),
                    )

                conn.commit()
        except sqlite3.Error as e:
            self._show_message("Database Error", f"An error occurred during database initialization: {e}", QMessageBox.Icon.Critical)

    def _init_ui(self):
        """Initializes the user interface."""
        self.setWindowTitle(f"User Management - {self.shop_name}")
        self.setGeometry(100, 100, 1200, 800)
        self.setWindowIcon(QIcon(str(get_resource_path("assets/user.png"))))

        # Main layout
        main_layout = QVBoxLayout(self)
        self.setLayout(main_layout)

        # --- User Directory Table ---
        directory_group = QGroupBox("Staff & Admin Accounts Directory")
        directory_layout = QVBoxLayout(directory_group)
        self.user_table = QTableWidget()
        self.user_table.setColumnCount(9)
        self.user_table.setHorizontalHeaderLabels([
            "User ID", "Full Name", "Username", "Role", "Phone Number",
            "Status", "Discount Override", "Inventory Deletion", "View Reports"
        ])
        self.user_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.user_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.user_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.user_table.setShowGrid(True)
        self.user_table.itemSelectionChanged.connect(self._on_user_selected)
        directory_layout.addWidget(self.user_table)
        main_layout.addWidget(directory_group)

        # --- Controls Layout ---
        controls_layout = QHBoxLayout()

        # --- Add/Update User Form ---
        form_group = QGroupBox("User Account Details")
        form_layout = QGridLayout(form_group)

        self.full_name_input = self._create_line_edit("Full Name")
        self.username_input = self._create_line_edit("Username")
        self.password_input = self._create_line_edit("Password", echo_mode=QLineEdit.EchoMode.Password)
        self.phone_input = self._create_line_edit("Phone Number")
        
        self.role_combo = QComboBox()
        self.role_combo.addItems(["Admin", "Cashier", "Salesman"])

        form_layout.addWidget(QLabel("Full Name:"), 0, 0)
        form_layout.addWidget(self.full_name_input, 0, 1)
        form_layout.addWidget(QLabel("Username:"), 1, 0)
        form_layout.addWidget(self.username_input, 1, 1)
        form_layout.addWidget(QLabel("Password:"), 2, 0)
        form_layout.addWidget(self.password_input, 2, 1)
        form_layout.addWidget(QLabel("Role:"), 3, 0)
        form_layout.addWidget(self.role_combo, 3, 1)
        form_layout.addWidget(QLabel("Phone Number:"), 4, 0)
        form_layout.addWidget(self.phone_input, 4, 1)

        # --- Admin Override Privileges ---
        privileges_group = QGroupBox("Admin Override Privileges")
        privileges_layout = QVBoxLayout(privileges_group)
        self.discount_override_check = QCheckBox("Allow Discount Override")
        self.inventory_deletion_check = QCheckBox("Allow Inventory Deletion")
        self.profit_reports_check = QCheckBox("View Profit Reports")
        privileges_layout.addWidget(self.discount_override_check)
        privileges_layout.addWidget(self.inventory_deletion_check)
        privileges_layout.addWidget(self.profit_reports_check)
        privileges_layout.addStretch()

        # --- Action Buttons ---
        actions_group = QGroupBox("Actions")
        actions_layout = QVBoxLayout(actions_group)
        self.add_user_btn = self._create_button("Add New User", self.add_user)
        self.update_user_btn = self._create_button("Update Account", self.update_user)
        self.change_password_btn = self._create_button("Change Password", self.change_password)
        self.toggle_status_btn = self._create_button("Toggle Active/Disable Status", self.toggle_status)
        self.delete_user_btn = self._create_button("Delete User", self.delete_user)
        
        actions_layout.addWidget(self.add_user_btn)
        actions_layout.addWidget(self.update_user_btn)
        actions_layout.addWidget(self.change_password_btn)
        actions_layout.addWidget(self.toggle_status_btn)
        actions_layout.addWidget(self.delete_user_btn)
        actions_layout.addStretch()

        controls_layout.addWidget(form_group, 2)
        controls_layout.addWidget(privileges_group, 1)
        controls_layout.addWidget(actions_group, 1)
        main_layout.addLayout(controls_layout)

        self._apply_stylesheet()

    def _create_line_edit(self, placeholder, echo_mode=QLineEdit.EchoMode.Normal):
        """Helper to create and style a QLineEdit."""
        line_edit = QLineEdit()
        line_edit.setPlaceholderText(placeholder)
        line_edit.setEchoMode(echo_mode)
        return line_edit
    
    def _create_button(self, text, on_click):
        """Helper to create and style a QPushButton."""
        button = QPushButton(text)
        button.clicked.connect(on_click)
        return button
        
    def _apply_stylesheet(self):
        """Applies the light modern theme stylesheet."""
        self.setFont(QFont('Segoe UI', 10))
        stylesheet = """
            QWidget {
                background-color: #F8FAFC;
                color: #1E293B;
                font-family: 'Segoe UI';
            }
            QGroupBox {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 8px;
                margin-top: 10px;
                font-weight: bold;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top center;
                padding: 0 10px;
            }
            QTableWidget {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                gridline-color: #94A3B8;
                color: #0F172A;
                alternate-background-color: #F1F5F9;
            }
            QTableWidget::item {
                padding: 8px;
                border: 1px solid #F1F5F9;
            }
            QTableWidget::item:alternate {
                background-color: #F1F5F9;
            }
            QTableWidget::item:selected {
                background-color: #DBEAFE;
                color: #1E293B;
            }
            QHeaderView::section {
                background-color: #1E3A8A;
                color: #ffffff;
                padding: 12px;
                border: none;
                font-weight: bold;
                height: 35px;
            }
            QLineEdit, QComboBox {
                background-color: #FFFFFF;
                border: 1px solid #94A3B8;
                border-radius: 6px;
                padding: 8px;
                color: #1E293B;
                font-weight: 600;
            }
            QLineEdit:focus, QComboBox:focus {
                border: 2px solid #2563EB;
            }
            QComboBox::drop-down {
                border-left: 1px solid #94A3B8;
            }
            QComboBox QAbstractItemView {
                background-color: #FFFFFF;
                selection-background-color: #DBEAFE;
                border: 1px solid #E2E8F0;
            }
            QPushButton {
                background-color: #2563EB;
                color: #ffffff;
                border: none;
                padding: 10px;
                border-radius: 5px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #1D4ED8;
            }
            QPushButton:pressed {
                background-color: #1E40AF;
            }
            QCheckBox {
                spacing: 10px;
            }
            QCheckBox::indicator {
                width: 15px;
                height: 15px;
            }
            QCheckBox::indicator:unchecked {
                border: 1px solid #CBD5E1;
                background-color: #FFFFFF;
            }
            QCheckBox::indicator:checked {
                background-color: #2563EB;
                border: 1px solid #2563EB;
            }
            QLabel {
                font-weight: bold;
            }
            QMessageBox {
                background-color: #FFFFFF;
                color: #1E293B;
            }
        """
        self.setStyleSheet(stylesheet)
    
    def _hash_password(self, password):
        """Hashes a password using SHA-256."""
        return hashlib.sha256(password.encode('utf-8')).hexdigest()

    def load_users(self):
        """Loads all users from the database into the table widget."""
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT user_id, full_name, username, role, phone_number, account_status, allow_discount_override, allow_inventory_deletion, view_profit_reports FROM users ORDER BY user_id")
                users = cursor.fetchall()
                
                self.user_table.setRowCount(0)
                for row_number, user in enumerate(users):
                    self.user_table.insertRow(row_number)
                    for column_number, data in enumerate(user):
                        item = QTableWidgetItem(str(data))
                        if column_number in [6, 7, 8]: # Privileges
                            item.setText("Yes" if data == 1 else "No")
                            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                        self.user_table.setItem(row_number, column_number, item)
                self.user_table.resizeColumnsToContents()
        except sqlite3.Error as e:
            self._show_message("Load Error", f"Failed to load users: {e}", QMessageBox.Icon.Warning)

    def _on_user_selected(self):
        """Populates form fields when a user is selected from the table."""
        selected_rows = self.user_table.selectionModel().selectedRows()
        if not selected_rows:
            self.clear_inputs()
            self.current_user_id = None
            return

        selected_row = selected_rows[0].row()
        self.current_user_id = int(self.user_table.item(selected_row, 0).text())

        self.full_name_input.setText(self.user_table.item(selected_row, 1).text())
        self.username_input.setText(self.user_table.item(selected_row, 2).text())
        self.role_combo.setCurrentText(self.user_table.item(selected_row, 3).text())
        self.phone_input.setText(self.user_table.item(selected_row, 4).text())
        
        self.password_input.clear()
        self.password_input.setPlaceholderText("Password unchanged")
        
        self.discount_override_check.setChecked(self.user_table.item(selected_row, 6).text() == 'Yes')
        self.inventory_deletion_check.setChecked(self.user_table.item(selected_row, 7).text() == 'Yes')
        self.profit_reports_check.setChecked(self.user_table.item(selected_row, 8).text() == 'Yes')

    def clear_inputs(self):
        """Clears all input fields."""
        self.full_name_input.clear()
        self.username_input.clear()
        self.password_input.clear()
        self.password_input.setPlaceholderText("Password")
        self.phone_input.clear()
        self.role_combo.setCurrentIndex(0)
        self.discount_override_check.setChecked(False)
        self.inventory_deletion_check.setChecked(False)
        self.profit_reports_check.setChecked(False)
        self.current_user_id = None
        self.user_table.clearSelection()

    def add_user(self):
        """Adds a new user to the database."""
        full_name = self.full_name_input.text().strip()
        username = self.username_input.text().strip()
        password = self.password_input.text()
        role = self.role_combo.currentText()
        phone = self.phone_input.text().strip()
        
        if not all([full_name, username, password]):
            self._show_message("Input Error", "Full Name, Username, and Password are required.", QMessageBox.Icon.Warning)
            return

        password_hash = self._hash_password(password)
        privileges = (
            int(self.discount_override_check.isChecked()),
            int(self.inventory_deletion_check.isChecked()),
            int(self.profit_reports_check.isChecked())
        )

        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO users (full_name, username, password_hash, role, phone_number, allow_discount_override, allow_inventory_deletion, view_profit_reports)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (full_name, username, password_hash, role, phone, *privileges))
                conn.commit()
            self._show_message("Success", f"User '{username}' added successfully.", QMessageBox.Icon.Information)
            self.load_users()
            self.clear_inputs()
            self.user_updated.emit()
        except sqlite3.IntegrityError:
            self._show_message("Input Error", f"Username '{username}' already exists.", QMessageBox.Icon.Warning)
        except sqlite3.Error as e:
            self._show_message("Database Error", f"Failed to add user: {e}", QMessageBox.Icon.Critical)

    def update_user(self):
        """Updates the selected user's details."""
        if self.current_user_id is None:
            self._show_message("Selection Error", "Please select a user to update.", QMessageBox.Icon.Warning)
            return

        full_name = self.full_name_input.text().strip()
        username = self.username_input.text().strip()
        role = self.role_combo.currentText()
        phone = self.phone_input.text().strip()
        privileges = (
            int(self.discount_override_check.isChecked()),
            int(self.inventory_deletion_check.isChecked()),
            int(self.profit_reports_check.isChecked())
        )
        
        if not all([full_name, username]):
            self._show_message("Input Error", "Full Name and Username are required.", QMessageBox.Icon.Warning)
            return

        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    UPDATE users SET full_name=?, username=?, role=?, phone_number=?,
                    allow_discount_override=?, allow_inventory_deletion=?, view_profit_reports=?
                    WHERE user_id=?
                """, (full_name, username, role, phone, *privileges, self.current_user_id))
                conn.commit()
            self._show_message("Success", f"User '{username}' updated successfully.", QMessageBox.Icon.Information)
            self.load_users()
            self.clear_inputs()
            self.user_updated.emit()
        except sqlite3.IntegrityError:
            self._show_message("Input Error", f"Username '{username}' may already be in use by another account.", QMessageBox.Icon.Warning)
        except sqlite3.Error as e:
            self._show_message("Database Error", f"Failed to update user: {e}", QMessageBox.Icon.Critical)
            
    def change_password(self):
        """Changes the password for the selected user."""
        if self.current_user_id is None:
            self._show_message("Selection Error", "Please select a user to change their password.", QMessageBox.Icon.Warning)
            return

        username = self.username_input.text()
        dialog = PasswordChangeDialog(username, self)
        if dialog.exec():
            new_password, confirm_password = dialog.get_passwords()
            if not new_password or not confirm_password:
                self._show_message("Input Error", "Both password fields must be filled.", QMessageBox.Icon.Warning)
                return
            if new_password != confirm_password:
                self._show_message("Password Mismatch", "The passwords do not match.", QMessageBox.Icon.Warning)
                return

            new_password_hash = self._hash_password(new_password)
            try:
                with sqlite3.connect(self.db_path) as conn:
                    cursor = conn.cursor()
                    cursor.execute("UPDATE users SET password_hash=? WHERE user_id=?", (new_password_hash, self.current_user_id))
                    conn.commit()
                self._show_message("Success", f"Password for user '{username}' has been changed.", QMessageBox.Icon.Information)
                self.clear_inputs()
            except sqlite3.Error as e:
                self._show_message("Database Error", f"Failed to change password: {e}", QMessageBox.Icon.Critical)

    def toggle_status(self):
        """Toggles the selected user's account status between 'Active' and 'Disabled'."""
        if self.current_user_id is None:
            self._show_message("Selection Error", "Please select a user to change their status.", QMessageBox.Icon.Warning)
            return

        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT account_status FROM users WHERE user_id=?", (self.current_user_id,))
                current_status = cursor.fetchone()[0]
                
                new_status = "Disabled" if current_status == "Active" else "Active"
                
                cursor.execute("UPDATE users SET account_status=? WHERE user_id=?", (new_status, self.current_user_id))
                conn.commit()
                
            self._show_message("Success", f"User status changed to '{new_status}'.", QMessageBox.Icon.Information)
            self.load_users()
            self.clear_inputs()
            self.user_updated.emit()
        except sqlite3.Error as e:
            self._show_message("Database Error", f"Failed to toggle status: {e}", QMessageBox.Icon.Critical)

    def delete_user(self):
        """Deletes the selected user after validating restrictions and confirming the action."""
        if self.current_user_id is None:
            self._show_message("Selection Error", "Please select a user to delete.", QMessageBox.Icon.Warning)
            return

        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT username, role FROM users WHERE user_id=?", (self.current_user_id,))
                row = cursor.fetchone()
                if row is None:
                    self._show_message("Selection Error", "The selected user could not be found.", QMessageBox.Icon.Warning)
                    return

                username, role = row
                if username.lower() == "admin":
                    self._show_message("Action Denied", "The built-in admin account cannot be deleted.", QMessageBox.Icon.Warning)
                    return

                current_user_id = self.user_info.get('id')
                current_username = self.user_info.get('username')
                if current_user_id == self.current_user_id or (current_username and current_username == username):
                    self._show_message("Action Denied", "You cannot delete the account currently logged in.", QMessageBox.Icon.Warning)
                    return

                confirmation = QMessageBox.question(
                    self,
                    "Confirm Delete",
                    f"Are you sure you want to permanently delete the user '{username}'?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No
                )

                if confirmation != QMessageBox.StandardButton.Yes:
                    return

                cursor.execute("DELETE FROM users WHERE user_id=?", (self.current_user_id,))
                conn.commit()

            self._show_message("Success", f"User '{username}' has been deleted.", QMessageBox.Icon.Information)
            self.load_users()
            self.clear_inputs()
            self.user_updated.emit()
        except sqlite3.Error as e:
            self._show_message("Database Error", f"Failed to delete user: {e}", QMessageBox.Icon.Critical)

    def _show_message(self, title, message, icon=QMessageBox.Icon.Information):
        """Helper to show a QMessageBox."""
        msg_box = QMessageBox(self)
        msg_box.setWindowTitle(title)
        msg_box.setText(message)
        msg_box.setIcon(icon)
        msg_box.exec()


if __name__ == '__main__':
    # This block allows the script to be run standalone for testing
    app = QApplication(sys.argv)
    # Use a dummy database for testing to not affect the main one
    test_db = "test_user_management.db"
    main_window = UserManagementWindow(db_path=test_db)
    main_window.show()
    sys.exit(app.exec())
