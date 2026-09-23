# SuperPOS WhatsApp Bridge - Quick Start Guide

## 5-Minute Setup

### 1. Install Node.js (if not already installed)
- Download from: https://nodejs.org/ (v18 or later)
- Run installer, accept defaults
- Restart your computer (or terminal)

### 2. Install Dependencies
Open Command Prompt/PowerShell in the SuperPOS folder:
```bash
cd c:\Users\HamidZafar\OneDrive\Desktop\SuperPOS
npm install
```

### 3. Start the Bridge
**Option A - Simple:**
```bash
node whatsapp_bridge.js
```

**Option B - Using the batch script:**
- Double-click: `start_whatsapp_bridge.bat`

**Option C - Auto-start on Windows boot:**
- See WHATSAPP_BRIDGE_SETUP.md (Task Scheduler section)

You should see:
```
[2024-01-15T14:23:45.000Z] [INFO] WhatsApp Bridge listening on http://127.0.0.1:3000
[2024-01-15T14:23:45.125Z] [INFO] WhatsApp connection initialized (headless mode)
```

### 4. Link Your WhatsApp Device
1. Open browser: `http://127.0.0.1:3000/qr`
2. You'll see a QR code
3. On your phone: WhatsApp → Settings → Linked Devices → Link a Device
4. Scan the QR code

Wait for connection. You should see:
```
[2024-01-15T14:24:10.456Z] [INFO] WhatsApp connected successfully
```

### 5. Test the Connection
**In Python:**
```python
from services.whatsapp_bridge_manager import check_bridge_status
status = check_bridge_status()
print(status)  # Should show: {"status": "CONNECTED", "connected": true, ...}
```

**Or in browser:**
- http://127.0.0.1:3000/status

### 6. Start Using It
When you print/save an invoice in SuperPOS, it will:
1. ✅ Try sending via the headless bridge (silent, fast)
2. 🔄 If bridge is not connected, try external API (if configured)
3. 🌐 If both fail, open WhatsApp Web in browser (fallback)

**The cashier is NEVER blocked.** All operations are non-blocking background tasks.

---

## Verification Checklist

- [ ] Bridge is running (you see console output)
- [ ] Device is linked (you scanned the QR code)
- [ ] Status shows CONNECTED (http://127.0.0.1:3000/status)
- [ ] Test message sent successfully via Python or cURL
- [ ] SuperPOS recognizes the bridge and doesn't open browser

---

## Common Issues & Solutions

### "npm: command not found"
- Node.js not installed or not in PATH
- Install from https://nodejs.org/
- Restart computer after install

### "Port 3000 already in use"
- Another process is using it
- Change `PORT = 3000` in `whatsapp_bridge.js` to another port (e.g., 3001)

### Bridge won't connect after QR scan
- Check internet connection
- Verify WhatsApp works on your phone
- Delete session: `rm -r "%APPDATA%\SuperPOS_WhatsApp_Auth"`
- Restart bridge and re-scan QR

### Messages still opening browser
- Verify bridge is CONNECTED
- Check `C:\SuperPOS_Data\whatsapp_log.txt` for errors
- Restart SuperPOS application

---

## File Locations

| File | Purpose |
|------|---------|
| `whatsapp_bridge.js` | Node.js bridge service |
| `package.json` | Node.js dependencies |
| `start_whatsapp_bridge.bat` | Windows startup script |
| `WHATSAPP_BRIDGE_SETUP.md` | Full setup guide |
| `services/whatsapp_service.py` | Python integration |
| `services/whatsapp_bridge_manager.py` | Python bridge manager |

## Log Files

- **Bridge logs:** `%APPDATA%\SuperPOS_WhatsApp_Bridge.log`
- **Python logs:** `C:\SuperPOS_Data\whatsapp_log.txt`

---

## Next Steps

1. Configure auto-start (see WHATSAPP_BRIDGE_SETUP.md)
2. Test with actual invoices
3. Monitor logs for smooth operation
4. Enable debug logging if needed (see full guide)

---

## Support

- **Full Guide:** `WHATSAPP_BRIDGE_SETUP.md`
- **Troubleshooting:** See "Troubleshooting" section in full guide
- **API Reference:** See "API Endpoints" section in full guide

---

**That's it! Your WhatsApp Bridge is ready to use.** 🚀
