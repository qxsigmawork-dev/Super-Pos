
import sys
import sqlite3
import webbrowser
import urllib.parse
from pathlib import Path

from utils.db_path_resolver import get_resource_path
from db_helper import DB_PATH
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QGroupBox, QMessageBox, QGridLayout, QComboBox,
    QTextEdit, QCompleter, QFormLayout
)
from PySide6.QtCore import Qt, Signal, QSortFilterProxyModel
from PySide6.QtGui import QFont, QIcon, QStandardItemModel, QStandardItem

class MessagingWindow(QWidget):
    """
    Messaging & WhatsApp Notifications module.
    Allows sending pre-filled WhatsApp messages to registered Khata customers.
    """
    DB_FILE = DB_PATH

    def __init__(self, parent=None):
        super().__init__(parent)
        self.customers_model = QStandardItemModel(self)
        self._init_ui()
        self._load_customers()

    def _init_ui(self):
        """Initializes the user interface."""
        self.setWindowTitle("Messaging & WhatsApp Notifications")
        self.setWindowIcon(QIcon(str(get_resource_path("assets/messaging.png"))))
        self.setMinimumSize(800, 600)

        main_layout = QVBoxLayout(self)

        # --- Customer Selection Panel ---
        customer_group = QGroupBox("Customer Selection & Quick Filter")
        customer_layout = QFormLayout(customer_group)
        
        self.customer_combo = QComboBox()
        self.customer_combo.setEditable(True)
        self.customer_combo.setModel(self.customers_model)
        self.customer_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.customer_combo.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.customer_combo.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.customer_combo.currentIndexChanged.connect(self._on_customer_selected)

        self.selected_name_label = QLabel("N/A")
        self.selected_phone_label = QLabel("N/A")
        self.selected_balance_label = QLabel("Rs. 0.00")
        
        customer_layout.addRow("Search Customer:", self.customer_combo)
        customer_layout.addRow(QLabel("Selected Customer:"))
        customer_layout.addRow("    Full Name:", self.selected_name_label)
        customer_layout.addRow("    Mobile Number:", self.selected_phone_label)
        customer_layout.addRow("    Current Balance:", self.selected_balance_label)

        # --- Message Composer ---
        composer_group = QGroupBox("Message Template Engine")
        composer_layout = QVBoxLayout(composer_group)

        self.template_combo = QComboBox()
        self.template_combo.addItems([
            "Khata Balance Reminder",
            "Payment Receipt Confirmation",
            "Custom Message"
        ])
        self.template_combo.currentIndexChanged.connect(self._on_template_selected)

        self.message_body_edit = QTextEdit()
        self.message_body_edit.setPlaceholderText("Select a template or type a custom message...")

        composer_layout.addWidget(QLabel("Select Message Template:"))
        composer_layout.addWidget(self.template_combo)
        composer_layout.addWidget(self.message_body_edit)

        # --- Dispatcher ---
        send_button = QPushButton("Send via WhatsApp Web")
        send_button.setIcon(QIcon(str(get_resource_path("assets/barcode.png")))) # Using barcode as placeholder for whatsapp icon
        send_button.clicked.connect(self._send_whatsapp_message)

        main_layout.addWidget(customer_group)
        main_layout.addWidget(composer_group)
        main_layout.addWidget(send_button, 0, Qt.AlignmentFlag.AlignRight)

        self._apply_stylesheet()

    def _apply_stylesheet(self):
        """Applies the light modern theme stylesheet."""
        self.setFont(QFont('Segoe UI', 10))
        stylesheet = """
            MessagingWindow {
                background-color: #F8FAFC;
                color: #1E293B;
            }
            QGroupBox {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 8px;
                margin-top: 10px;
                padding: 15px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top center;
                padding: 0 10px;
                font-weight: bold;
                color: #1E293B;
            }
            QLabel { font-weight: bold; color: #1E293B; }
            QLabel[objectName="value"] { 
                font-weight: normal; 
                color: #475569;
            }
            QComboBox, QTextEdit {
                background-color: #FFFFFF;
                border: 1px solid #94A3B8;
                border-radius: 6px;
                padding: 8px;
                color: #1E293B;
                font-weight: 600;
            }
            QComboBox:focus, QTextEdit:focus {
                border: 2px solid #2563EB;
            }
            QPushButton {
                background-color: #2563EB;
                color: #FFFFFF;
                border: none;
                padding: 10px 20px;
                border-radius: 5px;
                font-weight: bold;
                min-width: 200px;
            }
            QPushButton:hover { background-color: #1D4ED8; }
        """
        self.setStyleSheet(stylesheet)
        self.selected_name_label.setObjectName("value")
        self.selected_phone_label.setObjectName("value")
        self.selected_balance_label.setObjectName("value")
        self.selected_balance_label.setStyleSheet("color: #B91C1C; font-weight: bold;")


    def _load_customers(self):
        """Loads customers from the database into the QComboBox model."""
        try:
            with sqlite3.connect(DB_PATH) as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                query = """
                    SELECT c.id, c.name, c.phone,
                           COALESCE(SUM(l.debit - l.credit), 0) AS balance
                    FROM customers c
                    LEFT JOIN customer_ledger l ON l.customer_id = c.id
                    WHERE c.is_khata = 1
                    GROUP BY c.id
                    ORDER BY c.name COLLATE NOCASE
                """
                customers = cursor.execute(query).fetchall()

                self.customers_model.clear()
                for customer in customers:
                    item = QStandardItem(customer["name"])
                    item.setData(dict(customer), Qt.ItemDataRole.UserRole)
                    self.customers_model.appendRow(item)
            
            self.customer_combo.setCurrentIndex(0)

        except sqlite3.Error as e:
            QMessageBox.critical(self, "Database Error", f"Failed to load customers: {e}")
            
    def _on_customer_selected(self, index):
        """Handles customer selection change."""
        if index < 0:
            self.selected_name_label.setText("N/A")
            self.selected_phone_label.setText("N/A")
            self.selected_balance_label.setText("Rs. 0.00")
            return

        item = self.customer_combo.model().item(index, 0)
        if not item:
            self.selected_name_label.setText("N/A")
            self.selected_phone_label.setText("N/A")
            self.selected_balance_label.setText("Rs. 0.00")
            self.message_body_edit.clear()
            return

        customer_data = item.data(Qt.ItemDataRole.UserRole)
        
        self.selected_name_label.setText(customer_data["name"])
        self.selected_phone_label.setText(customer_data["phone"] or "Not available")
        self.selected_balance_label.setText(f"Rs. {customer_data['balance']:,.2f}")
        
        # Refresh message template
        self._on_template_selected(self.template_combo.currentIndex())

    def _on_template_selected(self, index):
        """Handles message template change."""
        template_name = self.template_combo.itemText(index)
        combo_index = self.customer_combo.currentIndex()

        if combo_index < 0:
            self.message_body_edit.clear()
            return
            
        customer_data = self.customer_combo.model().item(combo_index, 0).data(Qt.ItemDataRole.UserRole)
        customer_name = customer_data["name"]
        balance = f"{customer_data['balance']:,.2f}"

        message = ""
        shop_name = str(__import__('database.db_manager', fromlist=['get_shop_metadata']).get_shop_metadata().get('shop_name') or 'Business Name')
        if template_name == "Khata Balance Reminder":
            message = f"""Dear {customer_name},

Your remaining balance at {shop_name} is Rs. {balance}.

Kindly clear at your earliest. Thank you!"""
        elif template_name == "Payment Receipt Confirmation":
            # This would typically require an amount, so we leave it generic
            message = f"""Dear {customer_name},

This is to confirm we have received a payment from you. Your account balance has been updated.

Thank you for your business!
{shop_name}"""
        
        self.message_body_edit.setPlainText(message)

    def _format_phone_number(self, phone: str) -> str | None:
        """Formats a Pakistani phone number to the required +92 format."""
        if not phone:
            return None
        
        # Remove all non-digit characters
        digits = "".join(filter(str.isdigit, phone))
        
        if len(digits) == 10 and digits.startswith('3'): # 3xx-xxxxxxx
            return "92" + digits
        if len(digits) == 11 and digits.startswith('03'): # 03xx-xxxxxxx
            return "92" + digits[1:]
        if len(digits) == 12 and digits.startswith('923'): # 923xx-xxxxxxx
            return digits
            
        return None # Invalid format

    def _send_whatsapp_message(self):
        """Constructs the URL and opens WhatsApp Web."""
        combo_index = self.customer_combo.currentIndex()
        if combo_index < 0:
            QMessageBox.warning(self, "No Customer", "Please select a customer first.")
            return

        customer_data = self.customer_combo.model().item(combo_index, 0).data(Qt.ItemDataRole.UserRole)
        phone = customer_data.get("phone")
        
        formatted_phone = self._format_phone_number(phone)
        if not formatted_phone:
            msg = f"The phone number '{phone}' for {customer_data['name']} is invalid or not in a recognizable format."
            QMessageBox.critical(self, "Invalid Phone Number", msg)
            return

        message = self.message_body_edit.toPlainText().strip()
        if not message:
            QMessageBox.warning(self, "Empty Message", "Cannot send an empty message.")
            return
            
        encoded_message = urllib.parse.quote(message)
        url = f"https://web.whatsapp.com/send?phone={formatted_phone}&text={encoded_message}"

        try:
            webbrowser.open(url)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Could not open web browser: {e}")

if __name__ == '__main__':
    app = QApplication(sys.argv)
    if not MessagingWindow.DB_FILE.exists():
        msg = f"The database file was not found at:\n{MessagingWindow.DB_FILE}\n\nPlease create or restore the real SuperPOS database before using this tool."
        QMessageBox.critical(None, "Database Not Found", msg)
        sys.exit(1)
        
    main_window = MessagingWindow()
    main_window.show()
    sys.exit(app.exec())
