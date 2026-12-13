
import sys
import sqlite3
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QComboBox, QCheckBox,
    QGridLayout, QGroupBox, QHeaderView, QMessageBox, QDialog,
    QDialogButtonBox, QScrollArea
)
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QIcon
from utils.db_path_resolver import get_resource_path
from database.db_manager import get_shop_metadata
from db_helper import DB_PATH
from services.user_service import UserService
from database.db_manager import DatabaseManager
from utils.delete_protection import request_delete_pin
from utils.module_permissions import (
    DASHBOARD_MODULES,
    default_permissions_for_role,
)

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
        self.user_service = UserService(self.db_path)
        self.shop_name = str(get_shop_metadata().get("shop_name") or "Business Name")
        self.current_user_id = None
        self._init_db()
        if not self.user_service.is_admin(self.user_info.get("id")):
            raise PermissionError("Only an active Admin can open User Management.")
        self._init_ui()
        self.load_users()

    def _init_db(self):
        """Create or migrate the local users schema without deleting user data."""
        self.user_service.ensure_schema()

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
        self.user_table.setColumnCount(10)
        self.user_table.setHorizontalHeaderLabels([
            "User ID", "Full Name", "Username", "Role", "Phone Number",
            "Status", "Discount Override", "Inventory Deletion", "View Reports",
            "Module Access",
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

        self.module_permission_checks: dict[str, QCheckBox] = {}
        module_group = QGroupBox("Dashboard Module Permissions")
        module_layout = QVBoxLayout(module_group)
        module_actions = QHBoxLayout()
        select_all_button = self._create_button(
            "Select All", self._select_all_permissions
        )
        clear_all_button = self._create_button(
            "Clear All", self._clear_all_permissions
        )
        module_actions.addWidget(select_all_button)
        module_actions.addWidget(clear_all_button)
        module_actions.addStretch()
        module_layout.addLayout(module_actions)

        module_scroll = QScrollArea()
        module_scroll.setWidgetResizable(True)
        module_scroll.setMinimumHeight(150)
        module_scroll.setMaximumHeight(230)
        module_content = QWidget()
        module_grid = QGridLayout(module_content)
        module_grid.setContentsMargins(8, 8, 8, 8)
        module_grid.setHorizontalSpacing(16)
        module_grid.setVerticalSpacing(6)
        for index, (permission_key, label) in enumerate(DASHBOARD_MODULES):
            checkbox = QCheckBox(label)
            self.module_permission_checks[permission_key] = checkbox
            module_grid.addWidget(checkbox, index // 2, index % 2)
        module_scroll.setWidget(module_content)
        module_layout.addWidget(module_scroll)
        module_help = QLabel(
            "User Management is reserved for Admin accounts. Other modules are "
            "checked individually for each user."
        )
        module_help.setWordWrap(True)
        module_layout.addWidget(module_help)
        form_layout.addWidget(module_group, 5, 0, 1, 2)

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

        self.role_combo.setCurrentText("Salesman")
        self.role_combo.currentTextChanged.connect(self._on_role_changed)
        self._on_role_changed(self.role_combo.currentText())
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
    
    def _actor_id(self):
        return self.user_info.get("id")

    def _ensure_admin(self) -> bool:
        try:
            self.user_service.require_admin(self._actor_id())
            return True
        except PermissionError:
            self._show_message(
                "Access Denied",
                "Only an active Admin can manage user accounts.",
                QMessageBox.Icon.Warning,
            )
            self.close()
            return False
        except sqlite3.Error as error:
            self._show_message(
                "Database Error",
                f"Could not verify Admin access: {error}",
                QMessageBox.Icon.Critical,
            )
            return False

    def _on_role_changed(self, role: str) -> None:
        management_check = self.module_permission_checks["user_management"]
        management_check.setEnabled(role == "Admin")
        if role == "Admin":
            for checkbox in self.module_permission_checks.values():
                checkbox.setChecked(True)
            management_check.setEnabled(False)
            return

        management_check.setChecked(False)
        if self.current_user_id is None:
            defaults = default_permissions_for_role(role)
            for key, checkbox in self.module_permission_checks.items():
                checkbox.setChecked(key in defaults)

    def _selected_permissions(self) -> list[str]:
        return [
            key
            for key, checkbox in self.module_permission_checks.items()
            if checkbox.isChecked()
        ]

    def _select_all_permissions(self) -> None:
        for checkbox in self.module_permission_checks.values():
            checkbox.setChecked(True)
        management_check = self.module_permission_checks["user_management"]
        management_check.setChecked(self.role_combo.currentText() == "Admin")
        management_check.setEnabled(False)

    def _clear_all_permissions(self) -> None:
        for checkbox in self.module_permission_checks.values():
            checkbox.setChecked(False)
        management_check = self.module_permission_checks["user_management"]
        management_check.setChecked(self.role_combo.currentText() == "Admin")
        management_check.setEnabled(False)

    def load_users(self):
        """Load user accounts after verifying the current Admin in SQLite."""
        if not self._ensure_admin():
            return
        try:
            users = self.user_service.list_users(self._actor_id())
            self.user_table.setRowCount(0)
            for row_number, user in enumerate(users):
                values = [
                    user["user_id"],
                    user["full_name"],
                    user["username"],
                    user["role"],
                    user["phone_number"] or "",
                    user["account_status"],
                    user["allow_discount_override"],
                    user["allow_inventory_deletion"],
                    user["view_profit_reports"],
                    f'{len(user["permissions"])} / {len(DASHBOARD_MODULES)}',
                ]
                self.user_table.insertRow(row_number)
                for column_number, value in enumerate(values):
                    if column_number in (6, 7, 8):
                        value = "Yes" if value else "No"
                    item = QTableWidgetItem(str(value))
                    if column_number in (6, 7, 8, 9):
                        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.user_table.setItem(row_number, column_number, item)
            self.user_table.resizeColumnsToContents()
        except (sqlite3.Error, PermissionError) as error:
            self._show_message(
                "Load Error",
                f"Failed to load users: {error}",
                QMessageBox.Icon.Warning,
            )

    def _on_user_selected(self):
        """Populate account fields and module checks for the selected user."""
        if getattr(self, "_clearing_inputs", False):
            return
        selected_rows = self.user_table.selectionModel().selectedRows()
        if not selected_rows:
            self.clear_inputs()
            return

        selected_row = selected_rows[0].row()
        self.current_user_id = int(self.user_table.item(selected_row, 0).text())
        try:
            user = self.user_service.get_user(
                self._actor_id(), self.current_user_id
            )
        except (sqlite3.Error, PermissionError) as error:
            self._show_message("Load Error", str(error), QMessageBox.Icon.Warning)
            return
        if user is None:
            self.clear_inputs()
            return

        self.full_name_input.setText(user["full_name"])
        self.username_input.setText(user["username"])
        self.role_combo.blockSignals(True)
        self.role_combo.setCurrentText(user["role"])
        self.role_combo.blockSignals(False)
        self.phone_input.setText(user["phone_number"] or "")
        self.password_input.clear()
        self.password_input.setPlaceholderText("Password unchanged")
        self.discount_override_check.setChecked(
            bool(user["allow_discount_override"])
        )
        self.inventory_deletion_check.setChecked(
            bool(user["allow_inventory_deletion"])
        )
        self.profit_reports_check.setChecked(bool(user["view_profit_reports"]))
        self._set_permission_checks(user["permissions"], user["role"])

    def _set_permission_checks(self, permissions, role: str) -> None:
        selected = set(permissions)
        for key, checkbox in self.module_permission_checks.items():
            checkbox.setChecked(key in selected)
        self.module_permission_checks["user_management"].setChecked(
            role == "Admin"
        )
        self.module_permission_checks["user_management"].setEnabled(False)

    def clear_inputs(self):
        """Reset the form to least-privilege defaults for a new Salesman."""
        self._clearing_inputs = True
        try:
            self.current_user_id = None
            self.user_table.clearSelection()
            self.full_name_input.clear()
            self.username_input.clear()
            self.password_input.clear()
            self.password_input.setPlaceholderText("Password")
            self.phone_input.clear()
            self.role_combo.blockSignals(True)
            self.role_combo.setCurrentText("Salesman")
            self.role_combo.blockSignals(False)
            self.discount_override_check.setChecked(False)
            self.inventory_deletion_check.setChecked(False)
            self.profit_reports_check.setChecked(False)
            self._set_permission_checks(
                default_permissions_for_role("Salesman"), "Salesman"
            )
        finally:
            self._clearing_inputs = False

    def add_user(self):
        """Create a user through the Admin-authorized user service."""
        if not self._ensure_admin():
            return
        full_name = self.full_name_input.text().strip()
        username = self.username_input.text().strip()
        password = self.password_input.text()
        role = self.role_combo.currentText()
        phone = self.phone_input.text().strip()

        try:
            self.user_service.create_user(
                self._actor_id(),
                full_name=full_name,
                username=username,
                password=password,
                role=role,
                phone_number=phone,
                allow_discount_override=self.discount_override_check.isChecked(),
                allow_inventory_deletion=self.inventory_deletion_check.isChecked(),
                view_profit_reports=self.profit_reports_check.isChecked(),
                permissions=self._selected_permissions(),
            )
            self._show_message("Success", f"User '{username}' added successfully.", QMessageBox.Icon.Information)
            self.load_users()
            self.clear_inputs()
            self.user_updated.emit()
        except sqlite3.IntegrityError:
            self._show_message("Input Error", f"Username '{username}' already exists.", QMessageBox.Icon.Warning)
        except (ValueError, PermissionError) as error:
            self._show_message("Input Error", str(error), QMessageBox.Icon.Warning)
        except sqlite3.Error as e:
            self._show_message("Database Error", f"Failed to add user: {e}", QMessageBox.Icon.Critical)

    def update_user(self):
        """Update account role and module access via the Admin-only service."""
        if not self._ensure_admin():
            return
        if self.current_user_id is None:
            self._show_message("Selection Error", "Please select a user to update.", QMessageBox.Icon.Warning)
            return

        full_name = self.full_name_input.text().strip()
        username = self.username_input.text().strip()
        role = self.role_combo.currentText()
        phone = self.phone_input.text().strip()

        try:
            self.user_service.update_user(
                self._actor_id(),
                self.current_user_id,
                full_name=full_name,
                username=username,
                role=role,
                phone_number=phone,
                allow_discount_override=self.discount_override_check.isChecked(),
                allow_inventory_deletion=self.inventory_deletion_check.isChecked(),
                view_profit_reports=self.profit_reports_check.isChecked(),
                permissions=self._selected_permissions(),
            )
            self._show_message("Success", f"User '{username}' updated successfully.", QMessageBox.Icon.Information)
            self.load_users()
            self.clear_inputs()
            self.user_updated.emit()
        except sqlite3.IntegrityError:
            self._show_message("Input Error", f"Username '{username}' may already be in use by another account.", QMessageBox.Icon.Warning)
        except (ValueError, PermissionError) as error:
            self._show_message("Update Denied", str(error), QMessageBox.Icon.Warning)
        except sqlite3.Error as e:
            self._show_message("Database Error", f"Failed to update user: {e}", QMessageBox.Icon.Critical)
            
    def change_password(self):
        """Reset a selected user's password as an authenticated Admin."""
        if not self._ensure_admin():
            return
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

            try:
                self.user_service.change_password(
                    self._actor_id(), self.current_user_id, new_password
                )
                self._show_message("Success", f"Password for user '{username}' has been changed.", QMessageBox.Icon.Information)
                self.clear_inputs()
            except (ValueError, PermissionError) as error:
                self._show_message("Action Denied", str(error), QMessageBox.Icon.Warning)
            except sqlite3.Error as e:
                self._show_message("Database Error", f"Failed to change password: {e}", QMessageBox.Icon.Critical)

    def toggle_status(self):
        """Toggle status only after the service verifies an active Admin."""
        if not self._ensure_admin():
            return
        if self.current_user_id is None:
            self._show_message("Selection Error", "Please select a user to change their status.", QMessageBox.Icon.Warning)
            return

        try:
            new_status = self.user_service.toggle_status(
                self._actor_id(), self.current_user_id
            )
            self._show_message("Success", f"User status changed to '{new_status}'.", QMessageBox.Icon.Information)
            self.load_users()
            self.clear_inputs()
            self.user_updated.emit()
        except (ValueError, PermissionError) as error:
            self._show_message("Action Denied", str(error), QMessageBox.Icon.Warning)
        except sqlite3.Error as e:
            self._show_message("Database Error", f"Failed to toggle status: {e}", QMessageBox.Icon.Critical)

    def delete_user(self):
        """Delete a user through the Admin-authorized service."""
        if not self._ensure_admin():
            return
        if self.current_user_id is None:
            self._show_message("Selection Error", "Please select a user to delete.", QMessageBox.Icon.Warning)
            return

        try:
            user = self.user_service.get_user(
                self._actor_id(), self.current_user_id
            )
            if user is None:
                self._show_message(
                    "Selection Error",
                    "The selected user could not be found.",
                    QMessageBox.Icon.Warning,
                )
                return
            confirmation = QMessageBox.question(
                self,
                "Confirm Delete",
                f"Move user '{user['username']}' to the 30-day Recycle Bin?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if confirmation != QMessageBox.StandardButton.Yes:
                return
            with sqlite3.connect(self.db_path) as connection:
                delete_pin = request_delete_pin(
                    self,
                    DatabaseManager(connection=connection),
                )
            if delete_pin is None:
                return
            username = self.user_service.delete_user(
                self._actor_id(), self.current_user_id, delete_pin=delete_pin
            )
            self._show_message("Success", f"User '{username}' moved to the 30-day Recycle Bin.", QMessageBox.Icon.Information)
            self.load_users()
            self.clear_inputs()
            self.user_updated.emit()
        except (ValueError, PermissionError) as error:
            self._show_message("Action Denied", str(error), QMessageBox.Icon.Warning)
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
