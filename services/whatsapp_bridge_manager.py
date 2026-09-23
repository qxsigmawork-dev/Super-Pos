"""
WhatsApp Bridge Manager for SuperPOS
Manages the local headless WhatsApp microservice
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

try:
    import requests
except ImportError:
    requests = None


class WhatsAppBridgeManager:
    """Manages connection to local WhatsApp bridge microservice."""
    
    DEFAULT_BRIDGE_URL = "http://127.0.0.1:3000"
    DEFAULT_TIMEOUT = 5.0
    
    def __init__(self, bridge_url: str = DEFAULT_BRIDGE_URL, timeout: float = DEFAULT_TIMEOUT):
        """Initialize bridge manager.
        
        Args:
            bridge_url: Base URL of the WhatsApp bridge microservice
            timeout: Request timeout in seconds
        """
        self.bridge_url = bridge_url.rstrip('/')
        self.timeout = timeout
        self.logger = logging.getLogger(self.__class__.__name__)
    
    def is_available(self) -> bool:
        """Check if bridge is running and accessible.
        
        Returns:
            True if bridge responds to health check
        """
        if requests is None:
            return False
        
        try:
            response = requests.get(
                f"{self.bridge_url}/health",
                timeout=self.timeout
            )
            return response.status_code == 200
        except Exception as exc:
            self.logger.debug(f"Bridge health check failed: {exc}")
            return False
    
    def get_status(self) -> dict[str, Any]:
        """Get current WhatsApp connection status.
        
        Returns:
            Dict with keys: status (CONNECTED|DISCONNECTED), connected (bool), lastQRAvailable (bool)
        """
        if requests is None:
            return {"status": "error", "message": "requests library not available"}
        
        try:
            response = requests.get(
                f"{self.bridge_url}/status",
                timeout=self.timeout
            )
            
            if response.status_code == 200:
                return response.json()
            else:
                return {
                    "status": "error",
                    "message": f"HTTP {response.status_code}",
                    "connected": False
                }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "message": "Bridge not running",
                "connected": False
            }
        except Exception as exc:
            self.logger.error(f"Status check error: {exc}")
            return {
                "status": "error",
                "message": str(exc),
                "connected": False
            }
    
    def get_qr_code(self, format: str = "json") -> dict[str, Any] | bytes | None:
        """Get QR code for device pairing.
        
        Args:
            format: "json" for data URL or "png" for binary PNG image
            
        Returns:
            JSON dict with 'qr' key (base64 data URL), or PNG bytes, or None if unavailable
        """
        if requests is None:
            return None
        
        try:
            params = {} if format == "json" else {"format": "image"}
            response = requests.get(
                f"{self.bridge_url}/qr",
                params=params,
                timeout=self.timeout
            )
            
            if response.status_code == 200:
                if format == "png":
                    return response.content  # PNG bytes
                else:
                    return response.json()  # JSON with QR data URL
            else:
                self.logger.warning(f"QR code request failed: HTTP {response.status_code}")
                return None
        except Exception as exc:
            self.logger.debug(f"QR code request error: {exc}")
            return None
    
    def send_message(
        self,
        phone: str,
        message: str,
        retry: bool = False
    ) -> tuple[bool, str]:
        """Send WhatsApp message via bridge.
        
        Args:
            phone: Pakistani phone number (e.g., "923001234567" or "03001234567")
            message: Message text to send
            retry: If True, retry once on timeout
            
        Returns:
            Tuple of (success: bool, status_message: str)
        """
        if requests is None:
            return False, "requests library not available"
        
        if not phone or not message:
            return False, "Phone and message are required"
        
        try:
            payload = {
                "phone": str(phone).strip(),
                "message": str(message).strip()
            }
            
            response = requests.post(
                f"{self.bridge_url}/send",
                json=payload,
                timeout=self.timeout
            )
            
            data = response.json()
            
            if response.status_code == 200:
                return True, data.get("message", "Message sent")
            elif response.status_code == 503:
                # Bridge disconnected
                return False, data.get("message", "Bridge not connected")
            elif response.status_code == 400:
                # Invalid request
                return False, data.get("message", "Invalid phone or message")
            else:
                return False, f"HTTP {response.status_code}: {data.get('message', 'Unknown error')}"
                
        except requests.exceptions.Timeout:
            if retry:
                self.logger.debug("Request timeout, retrying once...")
                time.sleep(1)
                return self.send_message(phone, message, retry=False)
            return False, "Request timeout (bridge may be slow)"
        except requests.exceptions.ConnectionError:
            return False, "Bridge not running on 127.0.0.1:3000"
        except Exception as exc:
            self.logger.error(f"Send message error: {exc}")
            return False, str(exc)
    
    def wait_for_connection(self, timeout_seconds: float = 30.0) -> bool:
        """Wait for bridge to connect to WhatsApp.
        
        Args:
            timeout_seconds: Maximum seconds to wait
            
        Returns:
            True if connected, False if timeout
        """
        start_time = time.time()
        
        while time.time() - start_time < timeout_seconds:
            status = self.get_status()
            if status.get("connected"):
                self.logger.info("Bridge connected to WhatsApp")
                return True
            
            self.logger.debug(f"Waiting for connection (elapsed: {time.time() - start_time:.1f}s)")
            time.sleep(2)
        
        self.logger.warning(f"Bridge connection timeout after {timeout_seconds}s")
        return False
    
    def start_bridge_subprocess(self) -> Any:
        """Start the bridge as a subprocess (if running on Windows with Node.js installed).
        
        Returns:
            subprocess.Popen object, or None if not available
        """
        try:
            import subprocess
            from pathlib import Path
            
            script_path = Path(__file__).parent / "whatsapp_bridge.js"
            if not script_path.exists():
                self.logger.error(f"Bridge script not found: {script_path}")
                return None
            
            self.logger.info(f"Starting bridge process: {script_path}")
            process = subprocess.Popen(
                ["node", str(script_path)],
                cwd=str(script_path.parent),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1
            )
            
            time.sleep(2)  # Give it time to start
            return process
        except Exception as exc:
            self.logger.error(f"Failed to start bridge subprocess: {exc}")
            return None


# ==================== CONVENIENCE FUNCTIONS ====================

def check_bridge_status() -> dict[str, Any]:
    """Quick status check of WhatsApp bridge.
    
    Returns:
        Status dict
    """
    manager = WhatsAppBridgeManager()
    return manager.get_status()


def send_via_bridge(phone: str, message: str) -> tuple[bool, str]:
    """Quick send via bridge with default settings.
    
    Args:
        phone: Pakistani phone number
        message: Message text
        
    Returns:
        Tuple of (success, message)
    """
    manager = WhatsAppBridgeManager()
    return manager.send_message(phone, message)


def get_bridge_qr() -> dict[str, Any] | None:
    """Get QR code for pairing.
    
    Returns:
        JSON dict with 'qr' key (base64 data URL) or None
    """
    manager = WhatsAppBridgeManager()
    return manager.get_qr_code(format="json")


if __name__ == "__main__":
    # Test script
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
    
    manager = WhatsAppBridgeManager()
    
    print("\n=== WhatsApp Bridge Manager Test ===\n")
    
    # Check availability
    print("1. Checking bridge availability...")
    available = manager.is_available()
    print(f"   Bridge available: {available}\n")
    
    if not available:
        print("   Bridge is not running on http://127.0.0.1:3000")
        print("   Start it with: node whatsapp_bridge.js\n")
        exit(1)
    
    # Get status
    print("2. Getting bridge status...")
    status = manager.get_status()
    print(f"   Status: {json.dumps(status, indent=2)}\n")
    
    # Check connection
    if not status.get("connected"):
        print("3. Waiting for WhatsApp connection...")
        print("   (You may need to scan the QR code)\n")
        
        print("4. Getting QR code...")
        qr = manager.get_qr_code()
        if qr:
            print(f"   QR available: {qr.get('status')}")
            print(f"   Message: {qr.get('message')}")
        else:
            print("   QR not available yet\n")
    
    print("\n=== Test Complete ===\n")
