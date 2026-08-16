from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
import webbrowser
from typing import Any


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
