# Dahua Camera Widget - Quick Reference

## Settings Configuration Dialog

**Location:** Click "⚙ Settings" button in the camera toolbar

**Configuration Fields:**
- **DVR/NVR IP Address:** e.g., `192.168.1.108`
- **RTSP Port:** Default `554` (adjustable 1-65535)
- **Username:** Default `admin`
- **Password:** Your DVR/NVR password (masked)
- **Total Channels:** Choose 4, 8, or 16 channels

**Data Persistence:**
- Settings auto-saved to `camera_config.json`
- Loaded automatically on widget startup
- Format: JSON with ip, port, username, password, total_channels

## RTSP URL Generation

**Automatic Generation:**
```
rtsp://{username}:{password}@{ip}:{port}/cam/realmonitor?channel={channel_no}&subtype=0
```

**Example:**
```
rtsp://admin:password123@192.168.1.108:554/cam/realmonitor?channel=1&subtype=0
```

## View Modes

### Single View (Default)
- Display one camera at a time
- Select channel via dropdown
- Click "▶ Connect" to start streaming
- Auto-hiding status overlay shows connection state

### Grid View (4 Cameras)
- Click "🔲 Grid View" button
- Displays 2x2 grid layout (up to 4 channels)
- All channels auto-connect simultaneously
- Click any grid cell to enlarge in single view
- Shows individual channel status (Connected/Offline/Connecting)

## Toolbar Buttons

| Button | Action |
|--------|--------|
| ▶ Connect | Start streaming selected channel (single view) |
| ⏹ Disconnect | Stop all streams |
| 📷 Snapshot | Save current frame to `snapshots/` folder |
| ⛶ Fullscreen | Toggle fullscreen display |
| 🔲 Grid View | Show 4 cameras in 2x2 grid layout |
| 🖼 Single View | Show one camera, click to enlarge |
| ⚙ Settings | Open configuration dialog |

## Error Handling

**Connecting to Camera...**
- Automatically retries with 2-second delay between attempts
- Status shown on overlay (3 second auto-hide)

**Camera Offline or Wrong IP/Password**
- Red status indicator in grid view
- Warning message in single view
- Suggests checking Settings configuration

**Connection Success**
- Grid: Displays "✓ Connected" status
- Single: Overlay auto-hides, video streams normally

## Notes

- **Subtype:** Fixed to `0` (main stream) for performance
- **FPS:** Optimized for low-latency, ~100fps frame capture
- **Multi-threading:** Each channel runs in separate background thread
- **Resource cleanup:** Auto-stops all threads on widget close
