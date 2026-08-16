
import sys
import os
import json
import sqlite3
from datetime import datetime

from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import (
    QApplication, QDialog, QVBoxLayout, QHBoxLayout, QTextBrowser,
    QLineEdit, QPushButton, QLabel, QMessageBox, QFrame, QProgressDialog
)
from PySide6.QtGui import QFont, QIcon
from utils.db_path_resolver import get_resource_path

try:
    from google import genai
except Exception:  # pragma: no cover - optional dependency on first import
    genai = None

# Configuration file to store the API key
CONFIG_FILE = "config.json"

class GeminiWorker(QThread):
    """Worker thread to handle Gemini API calls asynchronously."""
    response_received = Signal(str)
    error_occurred = Signal(str)

    def __init__(self, api_key, model, conversation_history):
        super().__init__()
        self.api_key = api_key
        self.model = model
        self.conversation_history = conversation_history

    def run(self):
        try:
            if genai is None:
                raise RuntimeError("google-genai is not installed in this environment.")
            client = genai.Client(api_key=self.api_key)
            prompt = self.conversation_history[-1]['parts'][0]
            last_error = None
            for model_name in [
                "gemini-1.5-flash",
                "gemini-1.5-flash-latest",
                "gemini-1.5-pro",
                "gemini-1.5-flash-8b",
            ]:
                try:
                    response = client.models.generate_content(model=model_name, contents=prompt)
                    self.response_received.emit(getattr(response, "text", str(response)))
                    return
                except Exception as exc:
                    last_error = exc
            raise RuntimeError(str(last_error) if last_error else "No compatible Gemini model was available.")
        except Exception as e:
            self.error_occurred.emit(f"API Error: {e}")

class AIAssistantWindow(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("SuperPOS Business Advisor (Powered by Gemini)")
        self.setMinimumSize(700, 800)
        self.setStyleSheet(self._get_stylesheet())

        self.api_key = self._load_api_key()
        self.model = None
        self.conversation_history = []
        
        # --- Main Layout ---
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(15, 15, 15, 15)

        # --- API Key Section ---
        api_key_layout = QHBoxLayout()
        self.api_key_input = QLineEdit()
        self.api_key_input.setPlaceholderText("Enter your Google Gemini API Key...")
        self.api_key_input.setText(self.api_key)
        self.api_key_input.setEchoMode(QLineEdit.Password)
        save_key_btn = QPushButton("Save Key")
        save_key_btn.clicked.connect(self.save_api_key)
        api_key_layout.addWidget(QLabel("API Key:"))
        api_key_layout.addWidget(self.api_key_input)
        api_key_layout.addWidget(save_key_btn)
        self.layout.addLayout(api_key_layout)

        # --- Chat Display ---
        self.chat_display = QTextBrowser()
        self.chat_display.setReadOnly(True)
        self.chat_display.setOpenExternalLinks(True)
        self.layout.addWidget(self.chat_display)

        # --- Message Input Section ---
        input_layout = QHBoxLayout()
        self.message_input = QLineEdit()
        self.message_input.setPlaceholderText("Ask your business assistant...")
        self.message_input.returnPressed.connect(self.send_message)
        self.send_btn = QPushButton("Send")
        self.send_btn.clicked.connect(self.send_message)
        input_layout.addWidget(self.message_input)
        input_layout.addWidget(self.send_btn)
        self.layout.addLayout(input_layout)

        self._initialize_assistant()

    def _get_stylesheet(self):
        return """
            QDialog {
                background-color: #F8FAFC;
                color: #1E293B;
            }
            QTextBrowser {
                background-color: #FFFFFF;
                border: 1px solid #94A3B8;
                border-radius: 8px;
                font-size: 14px;
                color: #1E293B;
            }
            QLineEdit {
                background-color: #FFFFFF;
                border: 1px solid #94A3B8;
                border-radius: 5px;
                padding: 8px;
                color: #1E293B;
                font-weight: 600;
            }
            QPushButton {
                background-color: #2563EB;
                color: #FFFFFF;
                font-weight: bold;
                border: none;
                border-radius: 5px;
                padding: 8px 16px;
            }
            QPushButton:hover {
                background-color: #1D4ED8;
            }
            QLabel {
                font-size: 14px;
                color: #1E293B;
            }
        """

    def _load_api_key(self):
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, 'r') as f:
                config = json.load(f)
                return config.get("gemini_api_key", "")
        return ""

    def save_api_key(self):
        self.api_key = self.api_key_input.text()
        if not self.api_key:
            QMessageBox.warning(self, "API Key Missing", "Please enter a valid API key.")
            return

        config = {}
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, 'r') as f:
                config = json.load(f)
        
        config["gemini_api_key"] = self.api_key
        
        with open(CONFIG_FILE, 'w') as f:
            json.dump(config, f, indent=4)
        
        QMessageBox.information(self, "API Key Saved", "Your Gemini API key has been saved.")
        self._initialize_assistant()
    
    def _initialize_assistant(self):
        if not self.api_key:
            self.chat_display.setHtml("<p style='color: #ffcc00;'>Please enter and save your Google Gemini API key to activate the assistant.</p>")
            self.send_btn.setEnabled(False)
            return

        try:
            if genai is None:
                raise RuntimeError("google-genai is not installed in this environment.")
            client = genai.Client(api_key=self.api_key)
            self.model = client
            self.send_btn.setEnabled(True)
            self.generate_initial_context()
        except Exception as e:
            self.chat_display.setHtml(f"<p style='color: #ff3366;'>Initialization failed: {e}</p>")
            self.send_btn.setEnabled(False)

    def generate_initial_context(self):
        self.progress = QProgressDialog("Fetching store data for context...", None, 0, 0, self)
        self.progress.setWindowModality(Qt.WindowModal)
        self.progress.show()

        try:
            db_path = get_resource_path("super_pos.db")
            if not os.path.exists(db_path):
                raise FileNotFoundError(f"Database file not found at: {db_path}")
                
            conn = sqlite3.connect(db_path)
            cursor = conn.cursor()

            # 1. Today's Total Sales
            today = datetime.now().strftime('%Y-%m-%d')
            cursor.execute("SELECT SUM(net_total) FROM sales_invoices WHERE date = ?", (today,))
            total_sales = cursor.fetchone()[0] or 0

            # 2. Low Stock Items Count
            cursor.execute("SELECT COUNT(*) FROM inventory WHERE current_stock <= min_alert_level")
            low_stock_count = cursor.fetchone()[0] or 0

            # 3. Top 3 Selling Products Today
            cursor.execute("""
                SELECT p.product_name, SUM(si.quantity) as total_quantity
                FROM sales_items si
                JOIN inventory p ON si.product_id = p.id
                JOIN sales_invoices s ON si.invoice_id = s.id
                WHERE s.date = ?
                GROUP BY p.product_name
                ORDER BY total_quantity DESC
                LIMIT 3
            """, (today,))
            top_products = cursor.fetchall()
            top_products_str = ", ".join([f"{name} ({qty})" for name, qty in top_products]) if top_products else "None"

            conn.close()

            system_prompt = f"""
            You are 'SuperPOS Business Advisor', an expert AI assistant integrated into the SuperPOS software.
            Your persona is helpful, insightful, and professional. You provide smart sales tips, stock ordering advice, and answer business questions.
            You can communicate fluently in both English and Urdu.

            Current Store Snapshot for {today}:
            - Today's Total Sales: {total_sales:,.2f}
            - Items at or below minimum stock level: {low_stock_count}
            - Today's Top Selling Products: {top_products_str}

            Based on this context, greet the user and offer an initial insight.
            """
            
            self.conversation_history = [{'role': 'user', 'parts': [system_prompt]}]
            self._start_gemini_worker()

        except Exception as e:
            self.progress.close()
            self.handle_error(f"Failed to create context: {e}")
            self.conversation_history.append({'role': 'user', 'parts': ["Hello"]})
            self._start_gemini_worker()


    def send_message(self):
        user_message = self.message_input.text().strip()
        if not user_message:
            return

        self.chat_display.append(f"<p style='color: #87ceeb;'><b>You:</b> {user_message}</p>")
        self.message_input.clear()
        
        self.conversation_history.append({'role': 'user', 'parts': [user_message]})
        self._start_gemini_worker()

    def _start_gemini_worker(self):
        self.send_btn.setEnabled(False)
        self.worker = GeminiWorker(self.api_key, self.model, self.conversation_history)
        self.worker.response_received.connect(self.handle_response)
        self.worker.error_occurred.connect(self.handle_error)
        self.worker.finished.connect(self.on_worker_finished)
        self.worker.start()

    def handle_response(self, response_text):
        if hasattr(self, 'progress') and self.progress.isVisible():
            self.progress.close()
        
        self.chat_display.append(f"<p style='color: #98fb98;'><b>Advisor:</b> {response_text}</p>")
        self.conversation_history.append({'role': 'model', 'parts': [response_text]})
    
    def handle_error(self, error_message):
        if hasattr(self, 'progress') and self.progress.isVisible():
            self.progress.close()

        error_html = f"<p style='color: #ff3366;'><b>Error:</b> {error_message}</p>"
        self.chat_display.append(error_html)

    def on_worker_finished(self):
        self.send_btn.setEnabled(True)
        self.message_input.setFocus()


if __name__ == '__main__':
    app = QApplication(sys.argv)
    # This is for testing; in production, the parent will be the main window
    window = AIAssistantWindow()
    window.show()
    sys.exit(app.exec())
