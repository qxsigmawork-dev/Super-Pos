"""Helpers for building URLs to the local WhatsApp bridge."""

import os


def whatsapp_bridge_url(endpoint: str) -> str:
    """Build a local bridge URL using the port selected during app startup."""
    port = os.environ.get("SUPERPOS_WHATSAPP_BRIDGE_PORT", "3000")
    return f"http://127.0.0.1:{port}/{endpoint.lstrip('/')}"
