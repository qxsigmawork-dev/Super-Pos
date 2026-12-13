from __future__ import annotations

import hashlib
import secrets

from PySide6.QtWidgets import QInputDialog, QMessageBox, QWidget


PIN_ENABLED_SETTING = "delete_pin_enabled"
PIN_HASH_SETTING = "delete_pin_hash"


def hash_delete_pin(pin: str) -> str:
    pin = str(pin)
    if not pin.isdigit() or not 4 <= len(pin) <= 12:
        raise ValueError("Delete PIN must contain 4 to 12 digits.")
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), bytes.fromhex(salt), 200_000)
    return f"pbkdf2_sha256$200000${salt}${digest.hex()}"


def verify_pin_hash(pin: str, stored_hash: str) -> bool:
    try:
        algorithm, iterations, salt, expected = stored_hash.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac(
            "sha256", str(pin).encode("utf-8"), bytes.fromhex(salt), int(iterations)
        ).hex()
        return secrets.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def request_delete_pin(parent: QWidget, db_manager) -> str | None:
    enabled = str(db_manager.get_setting(PIN_ENABLED_SETTING, "false")).lower() == "true"
    if not enabled:
        return ""
    stored_hash = db_manager.get_setting(PIN_HASH_SETTING, "")
    if not stored_hash:
        QMessageBox.warning(parent, "Delete PIN", "Delete PIN verification is enabled but no PIN is configured. Set a PIN in System Settings.")
        return None
    pin, accepted = QInputDialog.getText(
        parent,
        "Delete PIN Required",
        "Enter the delete PIN to continue:",
        QInputDialog.EchoMode.Password,
    )
    if not accepted:
        return None
    if not verify_pin_hash(pin, stored_hash):
        QMessageBox.warning(parent, "Incorrect PIN", "The delete PIN is incorrect. Nothing was deleted.")
        return None
    return pin


def require_delete_pin(parent: QWidget, db_manager) -> bool:
    return request_delete_pin(parent, db_manager) is not None
