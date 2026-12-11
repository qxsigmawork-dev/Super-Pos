"""Messaging center for customer accounts, quick messages, and WhatsApp setup."""

from __future__ import annotations

from io import BytesIO

from PySide6.QtCore import QMarginsF, Qt, QSize, Signal, QTimer, QThread
from PySide6.QtGui import QPageLayout, QPageSize, QPixmap, QTextDocument
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QHeaderView,
)

from utils.whatsapp_bridge_client import whatsapp_bridge_url


def _create_whatsapp_qr_pixmap(qr_value: str, max_size: QSize) -> QPixmap:
    import qrcode

    border = 4
    qr_code = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=1,
        border=border,
    )
    qr_code.add_data(qr_value)
    qr_code.make(fit=True)

    module_count = len(qr_code.modules) + 2 * border
    available_size = min(max_size.width(), max_size.height())
    qr_code.box_size = max(1, min(8, available_size // module_count))
    qr_image = qr_code.make_image(fill_color="black", back_color="white").convert("RGB")

    image_bytes = BytesIO()
    qr_image.save(image_bytes, format="PNG")
    pixmap = QPixmap()
    if not pixmap.loadFromData(image_bytes.getvalue(), "PNG"):
        raise ValueError("Qt could not decode the generated QR image.")
    if pixmap.width() > max_size.width() or pixmap.height() > max_size.height():
        raise ValueError("Generated QR image does not fit in the available frame.")
    return pixmap


class ApiRequestThread(QThread):
    """Run one HTTP request without blocking the Qt event loop."""

    result_ready = Signal(object, dict)

    def __init__(self, url: str, method: str = "GET", data: dict | None = None, parent=None):
        super().__init__(parent)
        self.url = url
        self.method = method.upper()
        self.data = data

    def run(self):
        try:
            import requests

            request = getattr(requests, self.method.lower())
            request_args = {"timeout": 2}
            if self.data is not None:
                request_args["json"] = self.data
            response = request(self.url, **request_args)
            response.raise_for_status()
            result = response.json()
            if not isinstance(result, dict):
                result = {"result": result}
            result.setdefault("http_status", response.status_code)
        except Exception as error:
            if (
                getattr(error, "response", None) is not None
                and error.response.status_code == 404
                and self.url.endswith("/connect")
            ):
                result = {
                    "status": "error",
                    "http_status": 404,
                    "message": (
                        "This WhatsApp bridge is outdated and does not support connection "
                        "setup. Close and reopen SuperPOS to start the updated bridge."
                    ),
                }
                self.result_ready.emit(self, result)
                return
            result = {"status": "error", "message": str(error)}
        self.result_ready.emit(self, result)


class MessagingWidget(QWidget):
    """Messaging UI for customer accounts, quick messages, and WhatsApp setup."""

    back_requested = Signal()

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.customer_rows = []
        self._api_threads = []
        self._api_request_callbacks = {}
        self._status_request_pending = False
        self._displayed_whatsapp_qr = ""
        self._logged_out_recovery_attempted = False
        self._last_whatsapp_status = ""

        self.setWindowTitle("Messages")
        self.resize(1200, 760)
        self.setStyleSheet(
            """
            QWidget {
                background-color: #F8FAFC;
                color: #0F172A;
                font-family: 'Segoe UI';
            }
            QTabWidget::pane {
                border: 1px solid #E2E8F0;
                border-radius: 12px;
                background: #FFFFFF;
            }
            QTabBar::tab {
                background: #E2E8F0;
                color: #334155;
                border: none;
                padding: 10px 18px;
                margin-right: 4px;
                border-top-left-radius: 8px;
                border-top-right-radius: 8px;
                font-weight: 600;
            }
            QTabBar::tab:selected {
                background: #2563EB;
                color: #FFFFFF;
            }
            QSplitter::handle {
                background: #E2E8F0;
            }
            QFrame#whatsappCard {
                background: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 16px;
            }
            QLabel {
                color: #0F172A;
            }
            QLineEdit, QTextEdit, QListWidget, QTableWidget {
                border: 1px solid #CBD5E1;
                border-radius: 10px;
                background: #FFFFFF;
                padding: 8px;
            }
            QLineEdit:focus, QTextEdit:focus, QListWidget:focus, QTableWidget:focus {
                border: 2px solid #60A5FA;
            }
            QPushButton {
                border: none;
                border-radius: 10px;
                padding: 10px 16px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #1D4ED8;
            }
            """
        )

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(18, 18, 18, 18)
        main_layout.setSpacing(12)

        self.back_button = QPushButton("← Back")
        self.back_button.setStyleSheet(
            "background-color: #E2E8F0; color: #0F172A; min-height: 36px; max-width: 120px;"
        )
        self.back_button.clicked.connect(self._request_back)
        main_layout.addWidget(self.back_button, 0, Qt.AlignmentFlag.AlignLeft)

        self.tabs = QTabWidget(self)
        self.tabs.setTabPosition(QTabWidget.TabPosition.North)
        self.tabs.setDocumentMode(True)

        self.khata_tab = self._build_khata_tab()
        self.quick_tab = self._build_quick_message_tab()
        self.whatsapp_setup_tab = self._build_whatsapp_setup_tab()

        self.tabs.addTab(self.khata_tab, "Khata & Bills")
        self.tabs.addTab(self.quick_tab, "Quick Message")
        self.tabs.addTab(self.whatsapp_setup_tab, "WhatsApp Setup")

        main_layout.addWidget(self.tabs)
        self._load_customers()

        self.whatsapp_status_timer = QTimer(self)
        self.whatsapp_status_timer.setInterval(3000)
        self.whatsapp_status_timer.timeout.connect(self._refresh_whatsapp_status)
        self.whatsapp_status_timer.start()
        self._refresh_whatsapp_status()

    def _build_whatsapp_setup_tab(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(32, 24, 32, 24)
        layout.setSpacing(12)
        layout.addStretch()

        card = QFrame()
        card.setObjectName("whatsappCard")
        card.setMaximumWidth(560)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(28, 24, 28, 24)
        card_layout.setSpacing(14)

        title = QLabel("Connect WhatsApp")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 22px; font-weight: 700; color: #0F172A;")
        instructions = QLabel(
            "<div style='line-height: 145%; padding: 6px 10px;'>"
            "Open WhatsApp on your phone, go to Linked devices, and scan the QR code below."
            "</div>"
        )
        instructions.setWordWrap(True)
        instructions.setAlignment(Qt.AlignmentFlag.AlignCenter)
        instructions.setMinimumHeight(58)
        instructions.setStyleSheet("font-size: 14px; color: #475569;")

        self.whatsapp_status_label = QLabel("Status: Checking...")
        self.whatsapp_status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.whatsapp_status_label.setWordWrap(True)
        self.whatsapp_status_label.setStyleSheet("font-size: 15px; font-weight: 700; color: #475569;")

        self.whatsapp_qr_label = QLabel()
        self.whatsapp_qr_label.setFixedSize(360, 360)
        self.whatsapp_qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.whatsapp_qr_label.setWordWrap(True)
        self.whatsapp_qr_label.setText("Waiting for WhatsApp QR code…")
        self.whatsapp_qr_label.setStyleSheet(
            "background: #FFFFFF; border: 2px solid #CBD5E1; border-radius: 12px;"
            "padding: 0px; color: #64748B; font-size: 14px;"
        )
        self.whatsapp_logout_button = QPushButton("Disconnect WhatsApp")
        self.whatsapp_logout_button.setStyleSheet(
            "background-color: #DC2626; color: white; min-height: 42px; max-width: 220px;"
        )
        self.whatsapp_logout_button.clicked.connect(self._logout_whatsapp)
        self.whatsapp_logout_button.hide()
        self.whatsapp_refresh_button = QPushButton("Refresh / Generate QR Code")
        self.whatsapp_refresh_button.setStyleSheet(
            "background-color: #2563EB; color: white; min-height: 42px; max-width: 260px;"
        )
        self.whatsapp_refresh_button.clicked.connect(self._handle_whatsapp_refresh)

        card_layout.addWidget(title)
        card_layout.addWidget(instructions)
        card_layout.addWidget(self.whatsapp_status_label)
        card_layout.addWidget(self.whatsapp_qr_label, 0, Qt.AlignmentFlag.AlignHCenter)
        card_layout.addWidget(self.whatsapp_refresh_button, 0, Qt.AlignmentFlag.AlignHCenter)
        card_layout.addWidget(self.whatsapp_logout_button, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(card, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch()
        return container

    def _start_api_request(self, url: str, method: str, data: dict | None, callback):
        request_thread = ApiRequestThread(url, method, data, self)
        self._api_threads.append(request_thread)
        self._api_request_callbacks[request_thread] = callback
        request_thread.result_ready.connect(self._handle_api_request_result)
        request_thread.finished.connect(self._cleanup_api_threads)
        request_thread.finished.connect(request_thread.deleteLater)
        request_thread.start()

    def _handle_api_request_result(self, request_thread, payload: dict):
        callback = self._api_request_callbacks.pop(request_thread, None)
        if callback:
            callback(payload)

    def _cleanup_api_threads(self):
        self._api_threads = [thread for thread in self._api_threads if thread.isRunning()]

    def _refresh_whatsapp_status(self):
        if self._status_request_pending:
            return
        self._status_request_pending = True
        self.whatsapp_refresh_button.setEnabled(False)
        self._start_api_request(
            whatsapp_bridge_url("status"),
            "GET",
            None,
            self._on_whatsapp_status_response,
        )

    def _connect_whatsapp(self):
        if self._status_request_pending:
            return
        self._status_request_pending = True
        self.whatsapp_refresh_button.setEnabled(False)
        self.whatsapp_status_label.setText("Starting WhatsApp connection…")
        self.whatsapp_qr_label.setPixmap(QPixmap())
        self.whatsapp_qr_label.setText("Requesting a fresh QR code…")
        self._start_api_request(
            whatsapp_bridge_url("connect"),
            "POST",
            {},
            self._on_whatsapp_connect_response,
        )

    def _handle_whatsapp_refresh(self):
        self._logged_out_recovery_attempted = False
        if self._last_whatsapp_status in {"connected", "waiting_for_scan"}:
            self._refresh_whatsapp_status()
        else:
            self._connect_whatsapp()

    def _on_whatsapp_connect_response(self, payload: dict):
        self._status_request_pending = False
        self.whatsapp_refresh_button.setEnabled(True)
        if payload.get("status") == "error":
            self._on_whatsapp_status_response(payload)
            return

        self._on_whatsapp_status_response(payload)
        if payload.get("status") not in {"connected", "waiting_for_scan"}:
            QTimer.singleShot(1000, self._refresh_whatsapp_status)

    def _on_whatsapp_status_response(self, payload: dict):
        self._status_request_pending = False
        self.whatsapp_refresh_button.setEnabled(True)
        if payload.get("status") == "error":
            self._displayed_whatsapp_qr = ""
            self.whatsapp_qr_label.setPixmap(QPixmap())
            self.whatsapp_qr_label.setText("WhatsApp connection is unavailable.")
            self.whatsapp_logout_button.hide()
            message = str(payload.get("message") or "The local WhatsApp bridge is not responding.")
            if payload.get("http_status") == 404:
                self.whatsapp_status_label.setText(message)
                self.whatsapp_status_label.setStyleSheet(
                    "font-size: 14px; font-weight: 600; color: #B45309;"
                )
                return
            self.whatsapp_status_label.setText(
                f"Bridge unavailable: {message}. Start the WhatsApp bridge, then refresh."
            )
            self.whatsapp_status_label.setStyleSheet(
                "font-size: 14px; font-weight: 600; color: #B45309;"
            )
            return

        status = payload.get("status", "disconnected")
        self._last_whatsapp_status = status
        qr_value = str(payload.get("qr") or "")
        if status == "connected":
            self._displayed_whatsapp_qr = ""
            self._logged_out_recovery_attempted = False
            self.whatsapp_qr_label.setPixmap(QPixmap())
            self.whatsapp_qr_label.setText("WhatsApp is connected.\nNo QR code is required.")
            self.whatsapp_status_label.setText("WhatsApp is Connected!")
            self.whatsapp_status_label.setStyleSheet(
                "font-size: 18px; font-weight: 700; color: #15803D;"
            )
            self.whatsapp_logout_button.show()
        elif status == "waiting_for_scan" and qr_value:
            self._logged_out_recovery_attempted = False
            self.whatsapp_status_label.setText("Status: Scan this QR code with WhatsApp")
            self.whatsapp_status_label.setStyleSheet(
                "font-size: 16px; font-weight: 700; color: #1E3A8A;"
            )
            self.whatsapp_logout_button.hide()
            if qr_value != getattr(self, "_displayed_whatsapp_qr", ""):
                try:
                    frame_size = QSize(
                        self.whatsapp_qr_label.width() - 8,
                        self.whatsapp_qr_label.height() - 8,
                    )
                    pixmap = _create_whatsapp_qr_pixmap(qr_value, frame_size)
                    self.whatsapp_qr_label.setPixmap(pixmap)
                    self.whatsapp_qr_label.setText("")
                    self._displayed_whatsapp_qr = qr_value
                except ImportError:
                    self.whatsapp_status_label.setText(
                        "QR rendering is unavailable. Install the project's qrcode and Pillow dependencies."
                    )
                    self.whatsapp_status_label.setStyleSheet(
                        "font-size: 14px; font-weight: 600; color: #B45309;"
                    )
                    self.whatsapp_qr_label.setPixmap(QPixmap())
                    self.whatsapp_qr_label.setText("QR code could not be generated.")
                    return
                except Exception as error:
                    self._displayed_whatsapp_qr = ""
                    self.whatsapp_qr_label.setPixmap(QPixmap())
                    self.whatsapp_qr_label.setText("QR code could not be rendered.")
                    self.whatsapp_status_label.setText(
                        f"Could not render WhatsApp QR code: {error}"
                    )
                    self.whatsapp_status_label.setStyleSheet(
                        "font-size: 14px; font-weight: 600; color: #B45309;"
                    )
                    return
        elif status == "waiting_for_scan":
            self.whatsapp_status_label.setText("Waiting for WhatsApp to provide a QR code…")
            self.whatsapp_status_label.setStyleSheet(
                "font-size: 15px; font-weight: 600; color: #1E3A8A;"
            )
            self.whatsapp_qr_label.setPixmap(QPixmap())
            self.whatsapp_qr_label.setText("QR code is being generated…")
            self.whatsapp_logout_button.hide()
        else:
            self._displayed_whatsapp_qr = ""
            self.whatsapp_qr_label.setPixmap(QPixmap())
            if status == "logged_out":
                self.whatsapp_qr_label.setText("Session expired. Refresh to create a new QR code.")
                status_text = "Logged out. Refresh to start a new WhatsApp login."
                if not self._logged_out_recovery_attempted:
                    self._logged_out_recovery_attempted = True
                    QTimer.singleShot(0, self._connect_whatsapp)
            elif status in {"connecting", "disconnected"}:
                bridge_error = str(payload.get("error") or "").strip()
                if bridge_error:
                    self.whatsapp_qr_label.setText(
                        "WhatsApp has not provided a QR code yet. Refresh to retry."
                    )
                    status_text = f"Connection issue: {bridge_error}"
                    self.whatsapp_status_label.setStyleSheet(
                        "font-size: 14px; font-weight: 600; color: #B45309;"
                    )
                else:
                    self.whatsapp_qr_label.setText(
                        "Connecting to WhatsApp and requesting a QR code…"
                    )
                    status_text = f"Status: {status.capitalize()}. Waiting for a QR code."
            else:
                self.whatsapp_qr_label.setText("No QR code is available for this connection state.")
                status_text = f"Status: {str(status).replace('_', ' ').capitalize()}"
            self.whatsapp_logout_button.hide()
            self.whatsapp_status_label.setText(status_text)
            if not (
                status in {"connecting", "disconnected"}
                and str(payload.get("error") or "").strip()
            ):
                self.whatsapp_status_label.setStyleSheet(
                    "font-size: 16px; font-weight: 600; color: #475569;"
                )

    def _logout_whatsapp(self):
        self.whatsapp_logout_button.setEnabled(False)
        self._start_api_request(
            whatsapp_bridge_url("logout"),
            "POST",
            {},
            self._on_whatsapp_logout_response,
        )

    def _on_whatsapp_logout_response(self, payload: dict):
        self.whatsapp_logout_button.setEnabled(True)
        if payload.get("status") == "success":
            self._displayed_whatsapp_qr = ""
            self.whatsapp_qr_label.setPixmap(QPixmap())
            self.whatsapp_qr_label.setText("Disconnected. Refresh to generate a new QR code.")
            self.whatsapp_logout_button.hide()
            self.whatsapp_status_label.setText("Status: Disconnected; session cleared.")
            self.whatsapp_status_label.setStyleSheet(
                "font-size: 16px; font-weight: 600; color: #475569;"
            )
            return
        QMessageBox.warning(
            self,
            "WhatsApp Logout Failed",
            payload.get("message", "Could not disconnect WhatsApp."),
        )

    def _request_back(self):
        self.back_requested.emit()

    @staticmethod
    def _format_phone_number(number: str | None) -> str:
        clean_num = str(number or "").strip().replace(" ", "").replace("-", "")
        if clean_num.startswith("03"):
            return "92" + clean_num[1:]
        if clean_num.startswith("+92"):
            return clean_num[1:]
        return clean_num

    def send_assistant_message(self, contact_name: str, message_body: str) -> tuple[bool, str]:
        """Fill and submit a quick message for one uniquely matched customer."""
        target = str(contact_name or "").strip().casefold()
        message = str(message_body or "").strip()
        if not target or not message:
            return False, "A contact and message are required."

        exact_matches = [
            customer for customer in self.customer_rows
            if str(customer.get("name") or "").strip().casefold() == target
        ]
        matches = exact_matches or [
            customer for customer in self.customer_rows
            if target in str(customer.get("name") or "").strip().casefold()
        ]
        if not matches:
            return False, f"No messaging contact named '{contact_name}' was found."
        if len(matches) != 1:
            return False, f"More than one contact matches '{contact_name}'. Please specify the full name."

        customer_name = str(matches[0].get("name") or contact_name)
        phone = self._format_phone_number(matches[0].get("phone"))
        if not phone:
            return False, f"{customer_name} does not have a valid phone number."
        if not self.send_quick_message_btn.isEnabled():
            return False, "A message is already being sent. Please wait."

        self.tabs.setCurrentWidget(self.quick_tab)
        self.quick_phone_input.setText(phone)
        self.quick_message_edit.setPlainText(message)
        self.send_quick_message_btn.click()
        return True, ""

    def showEvent(self, event):
        super().showEvent(event)
        self.customer_list.clear()
        self._load_customers()
        self._filter_customers(self.search_input.text())

    def _db_value(self, row, key):
        if row is None:
            return None
        if isinstance(row, dict):
            return row.get(key)
        if hasattr(row, "keys"):
            try:
                return row[key]
            except (KeyError, TypeError, IndexError):
                return None
        try:
            index = row.keys().index(key) if hasattr(row, "keys") else None
            if index is not None:
                return row[index]
        except Exception:
            pass
        try:
            return row[0]
        except Exception:
            return None

    def _db_fetchall(self, query, params=()):
        if self.db is None:
            return []
        try:
            if hasattr(self.db, "execute"):
                return self.db.execute(query, params).fetchall()
            if hasattr(self.db, "cursor"):
                return self.db.cursor().execute(query, params).fetchall()
        except Exception as exc:  # pragma: no cover - UI safety fallback
            print(f"MessagingWidget DB query failed: {exc}")
        return []

    def _build_khata_tab(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)

        left_panel = QWidget()
        left_panel.setObjectName("leftPanel")
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 8, 0)
        left_layout.setSpacing(10)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search Khata Customers...")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._filter_customers)
        left_layout.addWidget(self.search_input)

        self.customer_list = QListWidget()
        self.customer_list.setAlternatingRowColors(True)
        self.customer_list.setStyleSheet(
            """
            QListWidget {
                background: #FFFFFF;
                alternate-background-color: #E6F2FF;
                color: #0F172A;
                selection-background-color: #BFDBFE;
                selection-color: #0F172A;
                border: 1px solid #CBD5E1;
                border-radius: 10px;
            }
            QListWidget::item {
                padding: 8px 10px;
            }
            """
        )
        self.customer_list.itemClicked.connect(self._on_customer_selected)
        left_layout.addWidget(self.customer_list)

        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(8, 0, 0, 0)
        right_layout.setSpacing(12)

        summary_box = QWidget()
        summary_box.setStyleSheet(
            """
            QWidget {
                background: #F8FBFF;
                border: 1px solid #DBEAFE;
                border-radius: 12px;
            }
            """
        )
        summary_layout = QHBoxLayout(summary_box)
        summary_layout.setContentsMargins(16, 16, 16, 16)
        summary_layout.setSpacing(16)

        customer_title = QLabel("Customer Name")
        customer_title.setStyleSheet("font-size: 14px; font-weight: 700; color: #1E3A8A;")
        self.customer_name_label = QLabel("No customer selected")
        self.customer_name_label.setStyleSheet("font-size: 18px; font-weight: 700; color: #0F172A;")

        self.total_balance_label = QLabel("Total Balance Due: Rs. 0")
        self.total_balance_label.setStyleSheet("font-size: 12px; font-weight: 600; color: #DC2626;")
        self.total_paid_label = QLabel("Total Paid: Rs. 0")
        self.total_paid_label.setStyleSheet("font-size: 12px; font-weight: 600; color: #16A34A;")

        summary_layout.addWidget(customer_title)
        summary_layout.addWidget(self.customer_name_label)
        summary_layout.addStretch()
        summary_layout.addWidget(self.total_balance_label)
        summary_layout.addWidget(self.total_paid_label)

        right_layout.addWidget(summary_box)

        actions_row = QWidget()
        actions_layout = QHBoxLayout(actions_row)
        actions_layout.setContentsMargins(0, 0, 0, 0)
        actions_layout.setSpacing(10)

        self.send_statement_btn = QPushButton("Send Full Statement (WhatsApp)")
        self.send_statement_btn.setStyleSheet(
            "background-color: #2563EB; color: white; min-height: 42px;"
        )
        self.send_statement_btn.clicked.connect(self._send_statement_whatsapp)

        self.save_pdf_btn = QPushButton("Save Statement as PDF")
        self.save_pdf_btn.setStyleSheet(
            "background-color: #E2E8F0; color: #0F172A; min-height: 42px;"
        )
        self.save_pdf_btn.clicked.connect(lambda checked=False: self._save_statement_pdf())

        actions_layout.addWidget(self.send_statement_btn)
        actions_layout.addWidget(self.save_pdf_btn)
        actions_layout.addStretch()
        right_layout.addWidget(actions_row)

        self.bill_table = QTableWidget(0, 5)
        self.bill_table.setHorizontalHeaderLabels(["Bill No", "Date", "Total Amount", "Paid", "Action"])
        self.bill_table.setAlternatingRowColors(True)
        self.bill_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.bill_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.bill_table.verticalHeader().setDefaultSectionSize(42)
        self.bill_table.setColumnWidth(0, 110)
        self.bill_table.setColumnWidth(1, 150)
        self.bill_table.setColumnWidth(2, 150)
        self.bill_table.setColumnWidth(3, 120)
        self.bill_table.setColumnWidth(4, 170)
        self.bill_table.horizontalHeader().setMinimumSectionSize(80)
        self.bill_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        right_layout.addWidget(self.bill_table)

        self.statement_preview = QTextEdit()
        self.statement_preview.setReadOnly(True)
        self.statement_preview.setPlainText("Select a customer to view their khata summary.")
        self.statement_preview.setStyleSheet(
            "background-color: #F8FAFC; color: #1E293B; border: 1px solid #E2E8F0; border-radius: 10px;"
        )
        right_layout.addWidget(self.statement_preview)

        splitter.addWidget(left_panel)
        splitter.addWidget(right_panel)
        splitter.setSizes([300, 900])
        layout.addWidget(splitter)

        return container

    def _build_quick_message_tab(self) -> QWidget:
        container = QWidget()
        container.setStyleSheet(
            """
            QWidget {
                background: #FFFFFF;
            }
            QListWidget {
                background: #FFFFFF;
                alternate-background-color: #E6F2FF;
                color: #0F172A;
                selection-background-color: #BFDBFE;
                selection-color: #0F172A;
                border: 1px solid #CBD5E1;
                border-radius: 10px;
            }
            QListWidget::item {
                padding: 8px 10px;
            }
            """
        )
        layout = QVBoxLayout(container)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)

        templates_panel = QWidget()
        templates_layout = QVBoxLayout(templates_panel)
        templates_layout.setContentsMargins(0, 0, 8, 0)
        templates_layout.setSpacing(10)

        templates_label = QLabel("Quick Templates")
        templates_label.setStyleSheet("font-size: 13px; font-weight: 700; color: #334155;")
        templates_layout.addWidget(templates_label)

        self.quick_templates = QListWidget()
        self.quick_templates.setAlternatingRowColors(True)
        template_messages = [
            (
                "Payment Reminder",
                "Assalamualaikum, this is a friendly reminder about your outstanding balance. Please contact us to arrange payment. Thank you.",
            ),
            (
                "New Stock Arrival",
                "Assalamualaikum, new stock has arrived at our shop. Please get in touch or visit us to see what's available.",
            ),
            (
                "Eid Greeting",
                "Eid Mubarak to you and your family! Wishing you happiness, peace, and prosperity. Thank you for your continued support.",
            ),
            (
                "General Update",
                "Assalamualaikum, we have a quick update from our shop. Please contact us if you have any questions. Thank you.",
            ),
            (
                "Order Follow-up",
                "Hello, we're following up on your recent order. Please let us know if you need any assistance.",
            ),
        ]
        for title, message in template_messages:
            item = QListWidgetItem(title)
            item.setData(Qt.ItemDataRole.UserRole, message)
            self.quick_templates.addItem(item)
        self.quick_templates.itemClicked.connect(self._on_quick_template_selected)
        templates_layout.addWidget(self.quick_templates)

        form_widget = QWidget()
        form_layout = QVBoxLayout(form_widget)
        form_layout.setContentsMargins(0, 8, 0, 0)
        form_layout.setSpacing(14)

        phone_label = QLabel("Phone Number")
        phone_label.setStyleSheet("font-size: 12px; font-weight: 700; color: #334155;")
        self.quick_phone_input = QLineEdit()
        self.quick_phone_input.setObjectName("Quick_Message_Contact")
        self.quick_phone_input.setPlaceholderText("+92...")
        self.quick_phone_input.setMinimumHeight(42)

        message_label = QLabel("Message Content")
        message_label.setStyleSheet("font-size: 12px; font-weight: 700; color: #334155;")
        self.quick_message_edit = QTextEdit()
        self.quick_message_edit.setObjectName("Quick_Message_Body")
        self.quick_message_edit.setPlaceholderText("Write your message here...")
        self.quick_message_edit.setMinimumHeight(180)

        self.send_quick_message_btn = QPushButton("Send Message via WhatsApp")
        self.send_quick_message_btn.setObjectName("Send_Quick_Message")
        self.send_quick_message_btn.setStyleSheet(
            "background-color: #2563EB; color: white; min-height: 48px;"
        )
        self.send_quick_message_btn.clicked.connect(self._send_quick_message)

        form_layout.addWidget(phone_label)
        form_layout.addWidget(self.quick_phone_input)
        form_layout.addWidget(message_label)
        form_layout.addWidget(self.quick_message_edit)
        form_layout.addWidget(self.send_quick_message_btn)

        form_panel = QWidget()
        form_panel_layout = QVBoxLayout(form_panel)
        form_panel_layout.setContentsMargins(8, 0, 0, 0)
        form_panel_layout.addWidget(form_widget, 0, Qt.AlignmentFlag.AlignTop)
        form_panel_layout.addStretch()

        splitter.addWidget(templates_panel)
        splitter.addWidget(form_panel)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 7)
        splitter.setSizes([300, 700])
        layout.addWidget(splitter)

        return container

    def _on_quick_template_selected(self, item):
        message = item.data(Qt.ItemDataRole.UserRole)
        if message:
            self.quick_message_edit.setPlainText(message)

    def _load_customers(self):
        self.customer_list.clear()
        if self.db is None:
            self.customer_list.addItem("Database unavailable")
            return

        rows = self._db_fetchall(
            """
            SELECT c.id, c.name, c.phone,
                   COALESCE(SUM(l.debit - l.credit), 0) AS balance
            FROM customers c
            LEFT JOIN customer_ledger l ON l.customer_id = c.id
            GROUP BY c.id, c.name, c.phone
            ORDER BY c.name COLLATE NOCASE
            """
        )

        if not rows:
            self.customer_list.addItem("No customers found")
            return

        self.customer_rows = []
        for row in rows:
            customer = {
                "id": self._db_value(row, "id"),
                "name": self._db_value(row, "name"),
                "phone": self._db_value(row, "phone"),
                "balance": float(self._db_value(row, "balance") or 0.0),
            }
            self.customer_rows.append(customer)
            display_name = customer["name"] or "Unnamed Customer"
            if customer["phone"]:
                display_name = f"{display_name} ({customer['phone']})"
            item = QListWidgetItem(display_name)
            item.setData(Qt.ItemDataRole.UserRole, customer)
            self.customer_list.addItem(item)

        self.customer_list.setCurrentRow(0)
        current_item = self.customer_list.currentItem()
        if current_item is not None:
            self._on_customer_selected(current_item)

    def _filter_customers(self, text: str):
        query = text.strip().lower()
        for i in range(self.customer_list.count()):
            item = self.customer_list.item(i)
            if not item:
                continue
            item.setHidden(query not in item.text().lower())

    def _on_customer_selected(self, item):
        if item is None:
            return
        customer = item.data(Qt.ItemDataRole.UserRole)
        if not customer:
            return

        customer_id = customer.get("id")
        customer_name = customer.get("name") or "Unnamed Customer"
        balance = float(customer.get("balance") or 0.0)

        total_paid = 0.0
        if self.db is not None and customer_id is not None:
            paid_row = self._db_fetchall(
                "SELECT COALESCE(SUM(credit), 0) AS total_paid FROM customer_ledger WHERE customer_id = ?",
                (customer_id,),
            )
            if paid_row:
                total_paid = float(self._db_value(paid_row[0], "total_paid") or 0.0)

        self.customer_name_label.setText(customer_name)
        self.total_balance_label.setText(f"Total Balance Due: Rs. {balance:,.2f}")
        self.total_paid_label.setText(f"Total Paid: Rs. {total_paid:,.2f}")

        self.bill_table.setRowCount(0)
        if self.db is not None and customer_id is not None:
            invoice_rows = self._db_fetchall(
                """
                SELECT invoice_no,
                       created_at,
                       COALESCE(total_amount, net_total, gross_total, 0) AS total_amount,
                       COALESCE(paid_amount, 0) AS paid_amount
                FROM sales
                WHERE customer_id = ?
                ORDER BY created_at DESC, id DESC
                """,
                (customer_id,),
            )

            if invoice_rows:
                self.bill_table.setRowCount(len(invoice_rows))
                for row_index, invoice_row in enumerate(invoice_rows):
                    bill_no = self._db_value(invoice_row, "invoice_no") or "—"
                    created_at = self._db_value(invoice_row, "created_at") or "—"
                    total_amount = float(self._db_value(invoice_row, "total_amount") or 0.0)
                    paid_amount = float(self._db_value(invoice_row, "paid_amount") or 0.0)

                    self.bill_table.setItem(row_index, 0, QTableWidgetItem(str(bill_no)))
                    self.bill_table.setItem(row_index, 1, QTableWidgetItem(str(created_at)[:10]))
                    self.bill_table.setItem(row_index, 2, QTableWidgetItem(f"Rs. {total_amount:,.2f}"))
                    self.bill_table.setItem(row_index, 3, QTableWidgetItem(f"Rs. {paid_amount:,.2f}"))

                    bill_number = str(bill_no)
                    action_btn = QPushButton("View Bill")
                    action_btn.setMinimumWidth(105)
                    action_btn.setStyleSheet(
                        "background-color: #EFF6FF; color: #1D4ED8; border: 1px solid #BFDBFE; "
                        "border-radius: 4px; padding: 4px 8px; min-height: 28px; font-weight: 600;"
                    )
                    action_btn.clicked.connect(
                        lambda checked=False, selected_bill=bill_number: self._view_bill_details(selected_bill)
                    )
                    action_container = QWidget()
                    action_layout = QHBoxLayout(action_container)
                    action_layout.setContentsMargins(2, 0, 2, 0)
                    action_layout.setSpacing(0)
                    action_layout.addStretch()
                    action_layout.addWidget(action_btn)
                    action_layout.addStretch()
                    self.bill_table.setCellWidget(row_index, 4, action_container)
                    self.bill_table.setRowHeight(row_index, 40)

        statement_lines = [
            f"Customer: {customer_name}",
            f"Phone: {customer.get('phone') or 'Not saved'}",
            f"Outstanding balance: Rs. {balance:,.2f}",
            f"Total paid to date: Rs. {total_paid:,.2f}",
            "",
            "Recent khata summary:",
        ]
        if self.db is not None and customer_id is not None:
            ledger_rows = self._db_fetchall(
                """
                SELECT transaction_date, debit, credit, note, description
                FROM customer_ledger
                WHERE customer_id = ?
                ORDER BY transaction_date DESC, id DESC
                LIMIT 8
                """,
                (customer_id,),
            )
            for ledger_row in ledger_rows:
                date_value = (self._db_value(ledger_row, "transaction_date") or "")[:10]
                debit_value = float(self._db_value(ledger_row, "debit") or 0.0)
                credit_value = float(self._db_value(ledger_row, "credit") or 0.0)
                note = self._db_value(ledger_row, "note") or self._db_value(ledger_row, "description") or "Ledger entry"
                statement_lines.append(f"- {date_value}: +Rs. {debit_value:,.2f} / -Rs. {credit_value:,.2f} :: {note}")
        if not statement_lines[-1].startswith("- "):
            statement_lines.append("No ledger entries found for this customer yet.")
        self.statement_preview.setPlainText("\n".join(statement_lines))

    def _view_bill_details(self, bill_no: str) -> None:
        bill_rows = self._db_fetchall(
            """
            SELECT id, invoice_no, customer_name, created_at,
                   COALESCE(total_amount, net_total, gross_total, 0) AS total_amount,
                   COALESCE(paid_amount, 0) AS paid_amount
            FROM sales
            WHERE invoice_no = ?
            LIMIT 1
            """,
            (bill_no,),
        )
        if not bill_rows:
            QMessageBox.warning(self, "Bill Not Found", f"Could not find bill {bill_no}.")
            return

        bill = bill_rows[0]
        sale_id = self._db_value(bill, "id")
        items = self._db_fetchall(
            """
            SELECT item_name, quantity, unit_price, total
            FROM sale_items
            WHERE sale_id = ?
            ORDER BY id
            """,
            (sale_id,),
        )

        details = [
            f"Bill: {self._db_value(bill, 'invoice_no') or bill_no}",
            f"Customer: {self._db_value(bill, 'customer_name') or 'Customer'}",
            f"Date: {self._db_value(bill, 'created_at') or '—'}",
            "",
            "Items:",
        ]
        if items:
            for item in items:
                item_name = self._db_value(item, "item_name") or "Item"
                quantity = float(self._db_value(item, "quantity") or 0.0)
                unit_price = float(self._db_value(item, "unit_price") or 0.0)
                line_total = float(self._db_value(item, "total") or 0.0)
                details.append(
                    f"• {item_name} | Qty: {quantity:g} | "
                    f"Unit: Rs. {unit_price:,.2f} | Total: Rs. {line_total:,.2f}"
                )
        else:
            details.append("Item details are not available for this bill.")

        total_amount = float(self._db_value(bill, "total_amount") or 0.0)
        paid_amount = float(self._db_value(bill, "paid_amount") or 0.0)
        details.extend(
            [
                "",
                f"Total Bill: Rs. {total_amount:,.2f}",
                f"Paid: Rs. {paid_amount:,.2f}",
                f"Balance: Rs. {max(0.0, total_amount - paid_amount):,.2f}",
            ]
        )
        QMessageBox.information(self, f"Bill {bill_no} Details", "\n".join(details))

    def _send_statement_whatsapp(self, checked=False):
        from pathlib import Path
        import tempfile

        selected_item = self.customer_list.currentItem()
        customer = selected_item.data(Qt.ItemDataRole.UserRole) if selected_item else None
        if not customer:
            QMessageBox.warning(self, "No Customer Selected", "Select a customer before sending a statement.")
            return
        phone = self._format_phone_number(customer.get("phone"))
        if not phone:
            QMessageBox.warning(self, "Phone Number Missing", "This customer does not have a valid WhatsApp phone number saved.")
            return

        customer_name = str(customer.get("name") or "Customer")
        safe_name = "".join(character if character.isalnum() or character in "-_ " else "_" for character in customer_name).strip()
        output_directory = Path(tempfile.gettempdir()) / "SuperPOS" / "statements"
        output_directory.mkdir(parents=True, exist_ok=True)
        file_path = output_directory / f"Statement_{safe_name or 'Customer'}.pdf"
        generated_path = self._save_statement_pdf(output_path=file_path, show_success=False)
        if not generated_path:
            QMessageBox.warning(self, "PDF Generation Failed", "The customer statement could not be generated.")
            return

        self.send_statement_btn.setEnabled(False)

        def handle_response(payload: dict):
            Path(generated_path).unlink(missing_ok=True)
            self.send_statement_btn.setEnabled(True)
            if payload.get("status") == "success":
                QMessageBox.information(self, "Statement Sent", "Statement Sent via WhatsApp")
            else:
                QMessageBox.warning(
                    self,
                    "WhatsApp Send Failed",
                    payload.get("message", "The WhatsApp bridge rejected the statement."),
                )

        self._start_api_request(
            whatsapp_bridge_url("send-pdf"),
            "POST",
            {
                "number": phone,
                "pdf_path": str(Path(generated_path).resolve()),
                "caption": f"Account statement for {customer_name}",
                "filename": Path(generated_path).name,
            },
            handle_response,
        )

    def _save_statement_pdf(self, output_path=None, show_success=True):
        from datetime import datetime
        from html import escape
        import json
        from pathlib import Path

        selected_item = self.customer_list.currentItem()
        customer = selected_item.data(Qt.ItemDataRole.UserRole) if selected_item else None
        if not customer:
            QMessageBox.warning(self, "No Customer Selected", "Select a customer before saving a statement.")
            return

        customer_id = customer.get("id")
        customer_name = str(customer.get("name") or "Customer")
        phone = str(customer.get("phone") or "Not saved")
        shop_name = "Business Name"
        config_path = Path(__file__).resolve().parent.parent / "config.json"
        try:
            with config_path.open("r", encoding="utf-8") as config_file:
                shop_name = str(json.load(config_file).get("shop_name") or shop_name).strip()
        except (OSError, json.JSONDecodeError, AttributeError):
            pass
        safe_customer_name = "".join(
            character if character.isalnum() or character in "-_ " else "_"
            for character in customer_name
        ).strip()
        default_name = f"Statement_{safe_customer_name or 'Customer'}.pdf"
        if output_path is None:
            file_path, _ = QFileDialog.getSaveFileName(
                self,
                "Save PDF",
                default_name,
                "PDF Files (*.pdf)",
            )
            if not file_path:
                return None
        else:
            file_path = str(output_path)
        if not file_path.lower().endswith(".pdf"):
            file_path += ".pdf"

        ledger_totals = self._db_fetchall(
            """
            SELECT COALESCE(SUM(debit - credit), 0) AS balance_due,
                   COALESCE(SUM(credit), 0) AS total_paid
            FROM customer_ledger
            WHERE customer_id = ?
            """,
            (customer_id,),
        )
        balance_due = float(self._db_value(ledger_totals[0], "balance_due") or 0.0) if ledger_totals else 0.0
        total_paid = float(self._db_value(ledger_totals[0], "total_paid") or 0.0) if ledger_totals else 0.0

        ledger_rows = self._db_fetchall(
            """
            SELECT l.transaction_date, l.invoice_no, l.debit, l.credit,
                   l.note, l.description,
                   s.invoice_no AS sale_invoice_no
            FROM customer_ledger AS l
            LEFT JOIN sales AS s
                ON s.invoice_no = l.invoice_no AND s.customer_id = l.customer_id
            WHERE l.customer_id = ?
            ORDER BY l.transaction_date ASC, l.id ASC
            """,
            (customer_id,),
        )
        table_rows = []
        running_balance = 0.0
        for entry in ledger_rows:
            transaction_date = str(self._db_value(entry, "transaction_date") or "—")[:19]
            invoice_no = str(self._db_value(entry, "invoice_no") or "").strip()
            note = str(
                self._db_value(entry, "description")
                or self._db_value(entry, "note")
                or ""
            ).strip()
            debit = float(self._db_value(entry, "debit") or 0.0)
            credit = float(self._db_value(entry, "credit") or 0.0)
            running_balance += debit - credit

            if invoice_no.casefold() == "opening balance" or note.casefold() in {
                "opening balance",
                "previous udhar",
            }:
                description = "Opening Balance"
            elif self._db_value(entry, "sale_invoice_no"):
                description = f"Bill # {invoice_no}"
            elif invoice_no.upper().startswith("M-"):
                description = f"Manual Entry: {note or invoice_no}"
            elif credit > 0 and debit <= 0:
                description = "Payment Received"
            elif debit > 0:
                description = f"Manual Entry: {note or invoice_no or 'Ledger debit'}"
            else:
                description = note or invoice_no or "Ledger transaction"

            table_rows.append(
                "<tr>"
                f"<td>{escape(transaction_date)}</td>"
                f"<td>{escape(description)}</td>"
                f"<td class='amount'>Rs. {debit:,.2f}</td>"
                f"<td class='amount'>Rs. {credit:,.2f}</td>"
                f"<td class='amount'>Rs. {running_balance:,.2f}</td>"
                "</tr>"
            )
        if not table_rows:
            table_rows.append('<tr><td colspan="5" class="empty">No ledger transactions found.</td></tr>')

        generated_at = datetime.now().strftime("%d %b %Y, %I:%M %p")

        document = QTextDocument(self)
        document.setHtml(
            "<html><head><style>"
            "body { font-family: 'Segoe UI', Arial, sans-serif; font-size: 10pt; color: #1F2937; }"
            ".page { width: 100%; padding: 20px; }"
            ".shop-name { text-align: center; color: #4169E1; font-size: 28px; "
            "font-weight: bold; text-transform: uppercase; margin-bottom: 5px; }"
            ".statement-title { text-align: center; color: #374151; font-size: 15pt; "
            "font-weight: bold; margin: 0 0 18px; }"
            ".meta { margin: 4px 0; color: #374151; }"
            ".summary { margin: 20px 0; width: 100%; }"
            ".summary td { border: 1px solid #000; padding: 10px; width: 50%; }"
            ".summary-label { color: #4B5563; font-size: 9pt; }"
            ".summary-value { font-size: 13pt; font-weight: bold; margin-top: 4px; }"
            "table { width: 100%; border-collapse: collapse; margin-top: 20px; }"
            "th { background-color: #4169E1; color: white; padding: 10px; border: 1px solid #ddd; }"
            "td { padding: 10px; border: 1px solid #ddd; text-align: left; }"
            "td.amount { text-align: right; white-space: nowrap; }"
            ".empty { text-align: center; color: #6B7280; }"
            "</style></head><body><div class='page'>"
            f"<div class='shop-name'>{escape(shop_name.upper())}</div>"
            "<div class='statement-title'>CUSTOMER ACCOUNT STATEMENT</div>"
            f"<p class='meta'><b>Customer:</b> {escape(customer_name)}</p>"
            f"<p class='meta'><b>Phone:</b> {escape(phone)}</p>"
            f"<p class='meta'><b>Generated:</b> {escape(generated_at)}</p>"
            "<table class='summary'><tr>"
            "<td><div class='summary-label'>Total Balance Due</div>"
            f"<div class='summary-value'>Rs. {balance_due:,.2f}</div></td>"
            "<td><div class='summary-label'>Total Paid</div>"
            f"<div class='summary-value'>Rs. {total_paid:,.2f}</div></td>"
            "</tr></table>"
            "<table><thead><tr>"
            "<th>Date</th><th>Description / Details</th>"
            "<th>Amount / Debit</th><th>Paid / Credit</th><th>Balance</th>"
            f"</tr></thead><tbody>{''.join(table_rows)}</tbody></table>"
            "</div></body></html>"
        )

        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(file_path)
        printer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
        printer.setPageMargins(QMarginsF(15, 15, 15, 15), QPageLayout.Unit.Millimeter)
        document.setPageSize(printer.pageRect(QPrinter.Unit.Point).size())
        document.print_(printer)
        if show_success:
            QMessageBox.information(
                self,
                "PDF Saved",
                f"Customer statement saved to:\n{file_path}",
            )
        return file_path

    def _send_quick_message(self, checked=False):
        phone = self._format_phone_number(self.quick_phone_input.text())
        message = self.quick_message_edit.toPlainText().strip()
        if not phone or not message:
            QMessageBox.warning(self, "Missing Details", "Enter a phone number and message before sending.")
            return

        self.send_quick_message_btn.setEnabled(False)

        def handle_response(payload: dict):
            self.send_quick_message_btn.setEnabled(True)
            if payload.get("status") == "success":
                QMessageBox.information(self, "Message Sent", "WhatsApp message sent successfully.")
            else:
                QMessageBox.warning(
                    self,
                    "WhatsApp Send Failed",
                    payload.get("message", "The WhatsApp bridge rejected the message."),
                )

        self._start_api_request(
            whatsapp_bridge_url("send-message"),
            "POST",
            {"number": phone, "message": message},
            handle_response,
        )


if __name__ == "__main__":
    import sys

    app = QApplication(sys.argv)
    widget = MessagingWidget(db=None)
    widget.show()
    sys.exit(app.exec())
