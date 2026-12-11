"""Reliable WhatsApp URL/API dispatch used by checkout and the messaging hub."""
from __future__ import annotations

import logging
import re
import shutil
import time
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any

try:
    import requests
except ImportError:
    requests = None

from PySide6.QtCore import QObject, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from utils.db_path_resolver import get_db_connection
from utils.whatsapp_bridge_client import whatsapp_bridge_url

SESSION_DIRECTORY = Path(r"C:\SuperPOS_Data\whatsapp_session")
WHATSAPP_WEB_URL = "https://web.whatsapp.com/"
WHATSAPP_LOG_FILE = Path(r"C:\SuperPOS_Data\whatsapp_log.txt")
_ACTIVE_DISPATCH_WORKERS: set["WhatsAppDispatchWorker"] = set()


def _log(message: str, level: int = logging.INFO) -> None:
    """Write diagnostics without ever interrupting a sale."""
    try:
        WHATSAPP_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with WHATSAPP_LOG_FILE.open("a", encoding="utf-8") as log_file:
            log_file.write(f"{timestamp} {logging.getLevelName(level)} {message}\n")
    except Exception:
        pass


def format_pakistan_phone(phone_str: Any) -> str | None:
    """Return a Pakistan mobile number as international digits, e.g. 923001234567."""
    raw = str(phone_str or "").strip()
    if not raw:
        return None
    digits = re.sub(r"[^0-9]", "", raw).lstrip("0")
    if len(digits) < 10:
        return None
    if digits.startswith("92"):
        return digits if len(digits) >= 12 and digits[2:3] == "3" else None
    # Standard local form is 3XXXXXXXXX after its leading zero is stripped.
    # Accept eleven digits too for legacy records containing an extra local digit.
    if digits.startswith("3") and len(digits) in (10, 11):
        return f"92{digits}"
    return None


normalize_phone = format_pakistan_phone


def _get_db_setting(key: str, default: str = "", db_manager: Any = None) -> str:
    conn, close_conn = None, False
    try:
        candidate = getattr(db_manager, "connection", db_manager)
        if candidate is not None and hasattr(candidate, "execute"):
            conn = candidate
        else:
            conn, close_conn = get_db_connection(), True
        conn.execute("CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT)")
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return str(row[0]) if row and row[0] is not None else default
    except Exception as exc:
        _log(f"Could not read WhatsApp setting '{key}': {exc}", logging.WARNING)
        return default
    finally:
        if close_conn and conn is not None:
            try: conn.close()
            except Exception: pass


def _try_local_bridge(phone: str, message: str) -> bool:
    """Try to send via local headless WhatsApp bridge (Baileys microservice).
    
    The bridge provides silent, non-blocking message dispatch on its selected local port.
    If unavailable or disconnected, returns False so fallback mechanisms can take over.
    """
    if requests is None:
        return False
    
    try:
        bridge_url = whatsapp_bridge_url("send-message")
        _log(f"Attempting local WhatsApp bridge for {phone}.")
        response = requests.post(
            bridge_url,
            json={"number": phone, "message": message},
            timeout=5  # Quick timeout to not block checkout
        )
        
        if response.status_code == 200:
            _log(f"Local bridge accepted message for {phone} (HTTP {response.status_code}).")
            return True
        elif response.status_code == 503:
            # Bridge disconnected - fallback to browser
            _log(f"Local bridge disconnected for {phone} (HTTP 503); using fallback.", logging.WARNING)
            return False
        else:
            _log(f"Local bridge rejected request for {phone} (HTTP {response.status_code}).", logging.WARNING)
            return False
            
    except requests.exceptions.ConnectionError:
        # Bridge not running - fallback gracefully
        _log("Local WhatsApp bridge is not running; using browser fallback.", logging.INFO)
        return False
    except requests.exceptions.Timeout:
        # Bridge timeout - don't wait, fallback immediately
        _log(f"Local bridge timeout for {phone}; using browser fallback.", logging.WARNING)
        return False
    except Exception as exc:
        _log(f"Local bridge error for {phone}: {exc}; using fallback.", logging.WARNING)
        return False


def _open_whatsapp_url(phone: str, message: str) -> bool:
    """Open WhatsApp Web in browser as fallback when bridge is unavailable."""
    url = f"https://web.whatsapp.com/send?phone={phone}&text={urllib.parse.quote(message)}"
    try:
        opened = bool(QDesktopServices.openUrl(QUrl(url)))
        if not opened:
            opened = bool(webbrowser.open(url, new=2, autoraise=False))
        _log(f"WhatsApp browser fallback {'opened' if opened else 'failed'} for {phone}.")
        return opened
    except Exception as exc:
        _log(f"WhatsApp browser fallback failed for {phone}: {exc}", logging.ERROR)
        return False


def send_whatsapp_invoice_or_msg(phone: Any, message: str, db_manager: Any = None) -> bool:
    """Dispatch WhatsApp message with intelligent fallback chain:
    
    1. Try the local headless Baileys bridge
    2. Try configured external API (if any)
    3. Fallback to browser-based WhatsApp Web opener
    
    Never blocks the caller; all failures fall through gracefully.
    """
    formatted_phone = format_pakistan_phone(phone)
    safe_message = str(message or "").strip()
    if not formatted_phone or not safe_message:
        _log(f"WhatsApp dispatch skipped: invalid phone or empty message (phone={phone!r}).", logging.WARNING)
        return False
    
    # === STEP 1: Try local headless bridge ===
    if _try_local_bridge(formatted_phone, safe_message):
        return True
    
    # === STEP 2: Try configured external API ===
    api_url = _get_db_setting("whatsapp_api_url", db_manager=db_manager).strip()
    if api_url and requests is not None:
        try:
            _log(f"Posting WhatsApp message to configured API for {formatted_phone}.")
            response = requests.post(api_url, json={"phone": formatted_phone, "message": safe_message}, timeout=10)
            response.raise_for_status()
            _log(f"WhatsApp API accepted message for {formatted_phone} (HTTP {response.status_code}).")
            return True
        except Exception as exc:
            _log(f"WhatsApp API failed for {formatted_phone}; trying browser fallback: {exc}", logging.WARNING)
    elif api_url:
        _log("WhatsApp API configured but requests is unavailable; trying browser fallback.", logging.WARNING)
    
    # === STEP 3: Fallback to browser-based WhatsApp Web ===
    _log(f"Using browser fallback for {formatted_phone} (bridge and API unavailable).")
    return _open_whatsapp_url(formatted_phone, safe_message)


def send_whatsapp_message_direct(phone: Any, message: str) -> bool:
    formatted_phone = format_pakistan_phone(phone)
    return bool(formatted_phone and str(message or "").strip() and _open_whatsapp_url(formatted_phone, str(message).strip()))


def send_whatsapp_message(phone: Any, message: str) -> bool:
    return send_whatsapp_invoice_or_msg(phone, message)


class WhatsAppSessionManager:
    """Manages the optional persistent Playwright WhatsApp Web profile."""
    def __init__(self, session_directory: Path | str = SESSION_DIRECTORY): self.session_directory = Path(session_directory)

    @staticmethod
    def _playwright():
        from playwright.sync_api import sync_playwright
        return sync_playwright

    def _launch_context(self, playwright, *, headless: bool):
        self.session_directory.mkdir(parents=True, exist_ok=True)
        return playwright.chromium.launch_persistent_context(user_data_dir=str(self.session_directory), headless=headless, viewport={"width": 1280, "height": 900})

    @staticmethod
    def _is_logged_in(page) -> bool: return page.locator("#pane-side, [data-testid='chat-list']").count() > 0

    def check_status(self) -> tuple[bool, str]:
        if not self.session_directory.exists(): return False, "No saved WhatsApp session. Scan the QR code first."
        try:
            with self._playwright()() as playwright:
                context = self._launch_context(playwright, headless=True)
                try:
                    page = context.pages[0] if context.pages else context.new_page()
                    page.goto(WHATSAPP_WEB_URL, wait_until="domcontentloaded", timeout=45_000); page.wait_for_timeout(3_000)
                    return (True, "Active WhatsApp session found.") if self._is_logged_in(page) else (False, "Session is not logged in. Scan the QR code to link WhatsApp.")
                finally: context.close()
        except Exception as exc: return False, str(exc)

    def login_with_qr(self, timeout_seconds: int = 600) -> tuple[bool, str]:
        try:
            with self._playwright()() as playwright:
                context = self._launch_context(playwright, headless=False)
                try:
                    page = context.pages[0] if context.pages else context.new_page(); page.goto(WHATSAPP_WEB_URL, wait_until="domcontentloaded", timeout=45_000)
                    deadline = time.monotonic() + timeout_seconds
                    while time.monotonic() < deadline:
                        if self._is_logged_in(page): return True, "WhatsApp linked successfully. The session is saved on this PC."
                        page.wait_for_timeout(1_000)
                    return False, "QR login timed out. Please try again and scan the code promptly."
                finally: context.close()
        except Exception as exc: return False, str(exc)

    def logout(self) -> tuple[bool, str]:
        if not self.session_directory.exists(): return True, "No saved WhatsApp session to disconnect."
        try: shutil.rmtree(self.session_directory); return True, "WhatsApp session disconnected and local session data removed."
        except OSError as exc: return False, f"Could not remove the session. Close any WhatsApp login browser first: {exc}"


class WhatsAppDispatchWorker(QThread):
    """Safe background dispatcher that owns its QThread and never touches widgets."""
    item_processed = Signal(int, str, bool)
    log_emitted = Signal(str)
    progress = Signal(int, int)  # compatibility
    log_message = Signal(str)    # compatibility
    dispatch_finished = Signal(int)

    def __init__(self, payloads: list[dict], db_manager: Any = None, delay_seconds: float = 2.0, parent=None):
        super().__init__(parent); self.payloads = list(payloads or []); self.db_manager = db_manager; self.delay_seconds = max(2.0, float(delay_seconds or 2.0))
        _ACTIVE_DISPATCH_WORKERS.add(self)
        self.finished.connect(self._release)

    def _release(self) -> None:
        """Keep a detached worker alive until its native thread has stopped."""
        _ACTIVE_DISPATCH_WORKERS.discard(self)

    def _emit_log(self, text: str) -> None:
        _log(text); self.log_emitted.emit(text); self.log_message.emit(text)

    def run(self) -> None:
        total, sent = len(self.payloads), 0; self._emit_log(f"Starting WhatsApp dispatch of {total} message(s).")
        for row_index, payload in enumerate(self.payloads):
            name, phone, message = str(payload.get("name", "Recipient")), payload.get("phone", ""), payload.get("message", "")
            formatted = format_pakistan_phone(phone)
            if not formatted:
                status, success = f"Skipped {name}: invalid phone number.", False
            else:
                success = send_whatsapp_invoice_or_msg(formatted, message, self.db_manager)
                status = f"{'Dispatched' if success else 'Failed'} for {name} ({formatted})."
                if success: sent += 1
            self.item_processed.emit(row_index, status, success); self._emit_log(status); self.progress.emit(row_index + 1, total)
            if row_index < total - 1: self.msleep(int(self.delay_seconds * 1000))
        self._emit_log(f"WhatsApp dispatch complete: {sent}/{total} message(s) dispatched."); self.dispatch_finished.emit(sent)


class _QueuedMessageWorker(QThread):
    result = Signal(bool, str)

    def __init__(self, payload: dict[str, Any], parent=None):
        super().__init__(parent)
        self.payload = payload

    def run(self) -> None:
        if requests is None:
            self.result.emit(False, "The requests package is unavailable.")
            return

        number = self.payload["number"]
        pdf_path = self.payload.get("pdf_path")
        if pdf_path:
            endpoint = whatsapp_bridge_url("send-pdf")
            body = {
                "number": number,
                "pdf_path": str(Path(pdf_path).resolve()),
                "caption": self.payload["text"],
                "filename": Path(pdf_path).name,
            }
        else:
            endpoint = whatsapp_bridge_url("send-message")
            body = {"number": number, "message": self.payload["text"]}

        try:
            response = requests.post(endpoint, json=body, timeout=10)
            response.raise_for_status()
            result = response.json()
            if result.get("status") != "success":
                raise RuntimeError(result.get("message", "WhatsApp bridge rejected the message."))
            self.result.emit(True, f"WhatsApp bridge accepted a queued message for {number}.")
        except Exception as exc:
            self.result.emit(False, f"Queued WhatsApp message failed for {number}: {exc}")


class MessageQueueManager(QObject):
    """Dispatch bill messages to the local bridge at a controlled interval."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.queue: list[dict[str, Any]] = []
        self._workers: set[_QueuedMessageWorker] = set()
        self.timer = QTimer(self)
        self.timer.setInterval(15_000)
        self.timer.timeout.connect(self._send_next)
        self.timer.start()

    def enqueue(self, number: Any, text: str, pdf_path: str | Path | None = None) -> bool:
        formatted_number = format_pakistan_phone(number)
        safe_text = str(text or "").strip()
        if not formatted_number or not safe_text:
            return False

        self.queue.append({
            "number": formatted_number,
            "text": safe_text,
            "pdf_path": str(pdf_path) if pdf_path else None,
        })
        return True

    def _send_next(self) -> None:
        if not self.queue:
            return

        payload = self.queue.pop(0)
        worker = _QueuedMessageWorker(payload, self)
        self._workers.add(worker)
        worker.result.connect(lambda _success, message: _log(message))
        worker.finished.connect(lambda worker=worker: self._workers.discard(worker))
        worker.finished.connect(worker.deleteLater)
        worker.start()
