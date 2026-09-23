from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime
from typing import Any

from PySide6.QtCore import QObject, Signal, QThread


def _normalize_phone(phone: Any) -> str | None:
    """Normalize a local phone number to WhatsApp's international format."""
    if phone is None:
        return None
    digits = "".join(ch for ch in str(phone) if ch.isdigit())
    if not digits:
        return None
    if len(digits) == 10 and digits.startswith("3"):
        return f"92{digits}"
    if len(digits) == 11 and digits.startswith("03"):
        return f"92{digits[1:]}"
    if len(digits) == 12 and digits.startswith("923"):
        return digits
    if len(digits) > 12 and digits.startswith("92"):
        return digits
    return None


def _build_whatsapp_urls(phone: Any, message: str) -> list[str]:
    normalized = _normalize_phone(phone)
    if not normalized:
        return []
    encoded = urllib.parse.quote(message)
    urls = [
        f"https://web.whatsapp.com/send?phone={normalized}&text={encoded}",
        f"whatsapp://send?phone={normalized}&text={encoded}",
    ]
    return urls


def send_whatsapp_message(phone: Any, message: str) -> bool:
    """Send a WhatsApp message using a background API endpoint when active, else browser fallback.

    Primary route: POST to a configured local bridge endpoint if available.
    Fallback route: Web WhatsApp or native WhatsApp URI schema.
    """
    if not phone or not message:
        return False

    endpoint = os.environ.get("SUPERPOS_WHATSAPP_API")
    if endpoint:
        try:
            payload = json.dumps({"phone": _normalize_phone(phone), "message": message}).encode("utf-8")
            req = urllib.request.Request(
                endpoint,
                data=payload,
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5):
                return True
        except Exception:
            pass

    urls = _build_whatsapp_urls(phone, message)
    for url in urls:
        try:
            webbrowser.open(url, new=2, autoraise=False)
            return True
        except Exception:
            continue
    return False


class WhatsAppDispatchWorker(QObject):
    """
    Background worker for silent batch WhatsApp message dispatch.
    Runs in a separate QThread to avoid blocking the UI.
    
    Emits:
    - progress(int current, int total): Track dispatch progress
    - log_message(str): Real-time log messages
    - finished(int total_sent): Dispatch completion signal
    """
    progress = Signal(int, int)  # (current, total)
    log_message = Signal(str)     # log message
    finished = Signal(int)        # total_sent

    def __init__(self, payloads: list[dict], delay_seconds: float = 3.5):
        """
        Initialize the worker.
        
        Args:
            payloads: List of dicts with keys: 'name', 'phone', 'message'
            delay_seconds: Safe delay between messages (3-5 seconds recommended)
        """
        super().__init__()
        self.payloads = payloads
        self.delay_seconds = max(1.0, min(delay_seconds, 10.0))  # Clamp 1-10 seconds

    def run(self):
        """Execute the background dispatch routine."""
        total = len(self.payloads)
        sent = 0

        self.log_message.emit(f"🚀 Starting dispatch of {total} message(s)...")

        for idx, payload in enumerate(self.payloads, start=1):
            try:
                name = payload.get("name", "Recipient")
                phone = payload.get("phone", "")
                message = payload.get("message", "")

                if not phone or not message:
                    self.log_message.emit(f"⚠️  [{idx}/{total}] Skipped {name}: Missing phone or message")
                    self.progress.emit(idx, total)
                    continue

                # Attempt to send
                success = send_whatsapp_message(phone, message)

                if success:
                    self.log_message.emit(f"✅ [{idx}/{total}] Sent to {name} ({phone}) successfully")
                    sent += 1
                else:
                    self.log_message.emit(f"❌ [{idx}/{total}] Failed to send to {name} ({phone})")

                self.progress.emit(idx, total)

                # Safe delay between messages (except after the last one)
                if idx < total:
                    time.sleep(self.delay_seconds)

            except Exception as exc:
                self.log_message.emit(f"❌ [{idx}/{total}] Exception: {exc}")
                self.progress.emit(idx, total)

        self.log_message.emit(f"✅ Dispatch Complete: {sent}/{total} message(s) sent successfully")
        self.finished.emit(sent)

