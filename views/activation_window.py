import hashlib
import json
import os
import subprocess
import uuid
from pathlib import Path
from typing import Callable

try:
    from PySide6.QtCore import Qt, Signal
    from PySide6.QtGui import QColor, QFont
    from PySide6.QtWidgets import (
        QApplication,
        QFrame,
        QGraphicsDropShadowEffect,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )
except ImportError:
    from PyQt5.QtCore import Qt, pyqtSignal as Signal
    from PyQt5.QtGui import QColor, QFont
    from PyQt5.QtWidgets import (
        QApplication,
        QFrame,
        QGraphicsDropShadowEffect,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"
ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
LICENSE_SECRET = "ITALO-DIGITAL-SECRET"


def get_hardware_id() -> str:
    """Generate a stable, unique Hardware ID based on the system's motherboard/system UUID or MAC address."""
    raw_id = ""
    # Try querying Motherboard/System UUID on Windows
    try:
        cmd = "powershell -NoProfile -Command \"(Get-CimInstance -ClassName Win32_ComputerSystemProduct).UUID\""
        out = subprocess.check_output(cmd, shell=True, stderr=subprocess.DEVNULL, timeout=2).decode().strip()
        if out and "ERROR" not in out.upper() and len(out) > 8:
            raw_id = out
    except Exception:
        pass

    if not raw_id:
        try:
            out = subprocess.check_output("wmic csproduct get uuid", shell=True, stderr=subprocess.DEVNULL, timeout=2).decode().strip()
            lines = [l.strip() for l in out.splitlines() if l.strip() and "UUID" not in l.upper()]
            if lines and lines[0]:
                raw_id = lines[0]
        except Exception:
            pass

    # Fallback to physical MAC address node
    if not raw_id:
        raw_id = str(uuid.getnode())

    digest = hashlib.sha256(raw_id.encode("utf-8")).hexdigest().upper()
    return f"{digest[:4]}-{digest[4:8]}-{digest[8:12]}"


def generate_expected_license_key(hardware_id: str) -> str:
    """Generate expected 16-character license key formatted as XXXX-XXXX-XXXX-XXXX."""
    clean_hw = hardware_id.strip().upper()
    raw_hash = hashlib.sha256(f"{clean_hw}-{LICENSE_SECRET}".encode("utf-8")).hexdigest()[:16].upper()
    return f"{raw_hash[:4]}-{raw_hash[4:8]}-{raw_hash[8:12]}-{raw_hash[12:16]}"


def is_activated() -> bool:
    """Check whether the software is activated and matches the current PC's Hardware ID."""
    current_hw_id = get_hardware_id()
    expected_key = generate_expected_license_key(current_hw_id)

    # Check config.json first
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if data.get("is_activated", False):
                    saved_hw_id = str(data.get("hardware_id", "")).strip().upper()
                    saved_key = str(data.get("license_key", "")).strip().upper()
                    if saved_hw_id == current_hw_id and saved_key == expected_key:
                        return True
        except Exception:
            pass

    # Check .env
    if ENV_PATH.exists():
        try:
            env_vars = {}
            with open(ENV_PATH, "r", encoding="utf-8") as f:
                for line in f:
                    clean = line.strip()
                    if "=" in clean and not clean.startswith("#"):
                        k, v = clean.split("=", 1)
                        env_vars[k.strip()] = v.strip()

            is_act = env_vars.get("IS_ACTIVATED", "").lower() in ("true", "1", "yes")
            saved_hw = env_vars.get("HW_ID", "").strip().upper()
            saved_key = env_vars.get("LICENSE_KEY", "").strip().upper()

            if is_act and saved_hw == current_hw_id and saved_key == expected_key:
                return True
        except Exception:
            pass

    return False


def set_activated_state(activated: bool = True, key: str = "", hardware_id: str = "") -> None:
    """Persist the activation status, hardware ID, and license key to config.json and .env."""
    if not hardware_id:
        hardware_id = get_hardware_id()

    # Persist in config.json
    try:
        config_data = {}
        if CONFIG_PATH.exists():
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                config_data = json.load(f)
        config_data["is_activated"] = activated
        config_data["hardware_id"] = hardware_id
        if key:
            config_data["license_key"] = key
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(config_data, f, indent=4)
    except Exception as e:
        print(f"Error saving activation to config.json: {e}")

    # Persist in .env
    try:
        lines = []
        if ENV_PATH.exists():
            with open(ENV_PATH, "r", encoding="utf-8") as f:
                lines = f.readlines()

        keys_to_set = {
            "IS_ACTIVATED": str(activated),
            "HW_ID": hardware_id,
            "LICENSE_KEY": key,
        }

        updated_keys = set()
        new_lines = []
        for line in lines:
            stripped = line.strip()
            handled = False
            for k, v in keys_to_set.items():
                if stripped.startswith(f"{k}="):
                    new_lines.append(f"{k}={v}\n")
                    updated_keys.add(k)
                    handled = True
                    break
            if not handled:
                new_lines.append(line)

        for k, v in keys_to_set.items():
            if k not in updated_keys:
                new_lines.append(f"{k}={v}\n")

        with open(ENV_PATH, "w", encoding="utf-8") as f:
            f.writelines(new_lines)
    except Exception as e:
        print(f"Error saving activation to .env: {e}")


class ActivationWindow(QWidget):
    """Hardware-bound anti-piracy activation window with sleek dark and neon blue styling."""

    activation_successful = Signal()

    def __init__(self, parent=None, on_success: Callable[[], None] | None = None):
        super().__init__(parent)
        self.setWindowTitle("SuperPOS | Hardware License Activation")
        self.setObjectName("activationRoot")

        # Frameless and translucent desktop-floating styling
        self.setWindowFlags(Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.StrongFocus)
        self._on_success = on_success

        self.hardware_id = get_hardware_id()
        self._build_ui()
        self.setWindowState(Qt.WindowFullScreen)
        self._center_card()

    def _build_ui(self) -> None:
        self.setStyleSheet("""
            QWidget#activationRoot { background: transparent; }
            QFrame#activationCard {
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
            QLabel#fieldLabel {
                color: #60a5fa;
                font-size: 11px;
                font-weight: 700;
                letter-spacing: 1px;
                border: none;
                background: transparent;
            }
            QLineEdit#hwIdDisplay {
                background: #0b1324;
                color: #38bdf8;
                border: 1px solid #1e3a8a;
                border-radius: 7px;
                padding: 9px 12px;
                font-size: 14px;
                font-weight: bold;
                font-family: 'Consolas', 'Courier New', monospace;
                letter-spacing: 1.5px;
            }
            QPushButton#copyButton {
                background: #1e3a8a;
                color: #e0f2fe;
                border: 1px solid #3b82f6;
                border-radius: 7px;
                padding: 9px 14px;
                font-size: 12px;
                font-weight: 700;
            }
            QPushButton#copyButton:hover {
                background: #2563eb;
                color: #ffffff;
            }
            QLineEdit#keyInput {
                background: #172033;
                color: #f8fafc;
                border: 1px solid #475569;
                border-radius: 7px;
                padding: 11px;
                font-size: 14px;
                font-family: 'Consolas', 'Courier New', monospace;
                letter-spacing: 1.5px;
            }
            QLineEdit#keyInput:focus {
                border: 2px solid #2563eb;
                background: #1e293b;
            }
            QPushButton#activateButton {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1d4ed8, stop:1 #2563eb);
                color: white;
                border: 1px solid #3b82f6;
                border-radius: 7px;
                padding: 12px;
                font-size: 14px;
                font-weight: 800;
                letter-spacing: 1px;
            }
            QPushButton#activateButton:hover {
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

        # Main Card Frame
        self.card = QFrame(self)
        self.card.setObjectName("activationCard")
        self.card.setFixedSize(460, 560)

        # Neon Glow on Card
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(45)
        shadow.setOffset(0, 0)
        shadow.setColor(QColor(37, 99, 235, 230))
        self.card.setGraphicsEffect(shadow)

        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(36, 30, 36, 30)
        layout.setSpacing(10)

        # Title Label
        title_label = QLabel("Software Activation")
        title_label.setObjectName("titleLabel")
        title_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(title_label)

        layout.addSpacing(10)

        # Hardware ID Section
        hw_label = QLabel("YOUR HARDWARE ID")
        hw_label.setObjectName("fieldLabel")
        layout.addWidget(hw_label)

        hw_row = QHBoxLayout()
        hw_row.setSpacing(8)
        self.hw_input = QLineEdit(self.hardware_id)
        self.hw_input.setObjectName("hwIdDisplay")
        self.hw_input.setReadOnly(True)
        hw_row.addWidget(self.hw_input)

        self.copy_btn = QPushButton("Copy ID")
        self.copy_btn.setObjectName("copyButton")
        self.copy_btn.setCursor(Qt.PointingHandCursor)
        self.copy_btn.clicked.connect(self._copy_hw_id)
        hw_row.addWidget(self.copy_btn)
        layout.addLayout(hw_row)

        layout.addSpacing(8)

        # License Key Section
        key_label = QLabel("ENTER LICENSE KEY")
        key_label.setObjectName("fieldLabel")
        layout.addWidget(key_label)

        self.key_input = QLineEdit()
        self.key_input.setObjectName("keyInput")
        self.key_input.setPlaceholderText("XXXX-XXXX-XXXX-XXXX")
        self.key_input.returnPressed.connect(self.handle_activation)
        layout.addWidget(self.key_input)

        # Error / Status Label
        self.error_label = QLabel("")
        self.error_label.setObjectName("errorLabel")
        self.error_label.setAlignment(Qt.AlignCenter)
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        layout.addWidget(self.error_label)

        layout.addSpacing(10)

        # Activate Button
        self.activate_button = QPushButton("ACTIVATE")
        self.activate_button.setObjectName("activateButton")
        self.activate_button.clicked.connect(self.handle_activation)
        layout.addWidget(self.activate_button)

        layout.addSpacing(14)

        # Agency branding with neon blue glow
        agency_label = QLabel("ITALO\nDIGITAL")
        agency_label.setObjectName("agencyLabel")
        agency_label.setAlignment(Qt.AlignCenter)
        agency_glow = QGraphicsDropShadowEffect(agency_label)
        agency_glow.setColor(QColor("#007BFF"))
        agency_glow.setOffset(0, 0)
        agency_glow.setBlurRadius(18)
        agency_label.setGraphicsEffect(agency_glow)
        layout.addWidget(agency_label)

        layout.addStretch()

    def _copy_hw_id(self) -> None:
        clipboard = QApplication.clipboard()
        clipboard.setText(self.hardware_id)
        self.copy_btn.setText("Copied!")
        self.error_label.setStyleSheet("color: #38bdf8; font-size: 12px; font-weight: bold;")
        self.error_label.setText("Hardware ID copied to clipboard.")
        self.error_label.show()

    def _center_card(self) -> None:
        if hasattr(self, "card"):
            self.card.move((self.width() - self.card.width()) // 2, (self.height() - self.card.height()) // 2)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._center_card()

    def handle_activation(self) -> None:
        input_key = self.key_input.text().strip().upper()

        if not input_key:
            self._show_error("Please enter the license key provided by ITALO-DIGITAL.")
            return

        expected_key = generate_expected_license_key(self.hardware_id)

        # Format comparison (case-insensitive & whitespace-trimmed)
        if input_key == expected_key:
            self.error_label.hide()
            set_activated_state(True, input_key, self.hardware_id)
            if self._on_success:
                self._on_success()
            self.activation_successful.emit()
            self.close()
        else:
            self._show_error("Invalid license key for this machine! Please contact support.")
            self.key_input.selectAll()
            self.key_input.setFocus()

    def _show_error(self, message: str) -> None:
        self.error_label.setStyleSheet("color: #ef4444; font-size: 12px; font-weight: 700;")
        self.error_label.setText(message)
        self.error_label.show()


if __name__ == "__main__":
    import sys
    app = QApplication(sys.argv)
    window = ActivationWindow()
    window.showFullScreen()
    sys.exit(app.exec())
