from __future__ import annotations

import os
import time
import json
from datetime import datetime

try:
    import cv2
except ImportError:  # Optional camera dependency not installed in this rollback environment
    cv2 = None

import shiboken6
from pathlib import Path
from typing import Optional

from services.cctv_service import build_rtsp_candidates, ping_dvr, set_rtsp_capture_environment

from PySide6.QtCore import Qt, QThread, Signal, QSize, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QWidget, QLabel, QPushButton, QComboBox, QHBoxLayout, QVBoxLayout,
    QFileDialog, QMessageBox, QSizePolicy, QDialog, QFormLayout, QLineEdit,
    QSpinBox, QDialogButtonBox, QGridLayout
)

from utils.db_path_resolver import get_resource_path


class VideoCaptureThread(QThread):
    """Runs OpenCV VideoCapture in a separate thread and emits QImage frames."""

    frame_ready = Signal(QImage)
    status = Signal(str)

    def __init__(self, rtsp_url: str, parent=None):
        if cv2 is None:
            raise RuntimeError("OpenCV is not installed; Dahua camera support is unavailable.")
        super().__init__(parent)
        self.rtsp_url = rtsp_url
        self._running = False
        self._cap: Optional[cv2.VideoCapture] = None

    def run(self) -> None:
        self._running = True
        reconnect_delay = 2.0
        set_rtsp_capture_environment()
        while self._running:
            try:
                if self._cap is None or not self._cap.isOpened():
                    self.status.emit("Connecting...")
                    self._cap = cv2.VideoCapture(self.rtsp_url, cv2.CAP_FFMPEG)
                    self._cap.setExceptionMode(True)
                    try:
                        self._cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                    except Exception:
                        pass

                if not self._cap or not self._cap.isOpened():
                    self.status.emit("Camera Reconnecting...")
                    time.sleep(reconnect_delay)
                    continue

                ret, frame = self._cap.read()
                if not ret or frame is None:
                    self.status.emit("Camera Reconnecting...")
                    try:
                        self._cap.release()
                    except Exception:
                        pass
                    self._cap = None
                    time.sleep(reconnect_delay)
                    continue

                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                h, w, ch = rgb.shape
                bytes_per_line = ch * w
                qimg = QImage(rgb.data, w, h, bytes_per_line, QImage.Format.Format_RGB888)
                qimg = qimg.copy()
                self.frame_ready.emit(qimg)
                self.status.emit("Connected")
                time.sleep(0.01)
            except socket.timeout:
                self.status.emit("Camera IP unreachable across router subnet")
                try:
                    if self._cap:
                        self._cap.release()
                except Exception:
                    pass
                self._cap = None
                time.sleep(reconnect_delay)
            except Exception as exc:
                msg = str(exc)
                if "unreachable" in msg.lower() or "timeout" in msg.lower() or "network" in msg.lower():
                    self.status.emit("Camera IP unreachable across router subnet")
                else:
                    self.status.emit(f"Error: {exc}")
                try:
                    if self._cap:
                        self._cap.release()
                except Exception:
                    pass
                self._cap = None
                time.sleep(reconnect_delay)

        try:
            if self._cap:
                self._cap.release()
        except Exception:
            pass

    def stop(self) -> None:
        self._running = False
        self.wait(2000)


class CameraSettingsDialog(QDialog):
    """Dialog for configuring Dahua DVR/NVR camera settings."""

    def __init__(self, current_config: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Camera Settings")
        self.setMinimumWidth(400)
        self.config = current_config.copy() if current_config else {}
        self._build_ui()

    def _build_ui(self) -> None:
        """Build the settings form."""
        layout = QFormLayout(self)
        layout.setSpacing(12)

        # IP Address
        self.ip_input = QLineEdit()
        self.ip_input.setPlaceholderText("e.g. 192.168.1.108")
        self.ip_input.setText(self.config.get("ip", ""))
        layout.addRow("DVR/NVR IP Address:", self.ip_input)

        # RTSP Port
        self.port_input = QSpinBox()
        self.port_input.setRange(1, 65535)
        self.port_input.setValue(self.config.get("port", 554))
        layout.addRow("RTSP Port:", self.port_input)

        # Username
        self.username_input = QLineEdit()
        self.username_input.setPlaceholderText("e.g. admin")
        self.username_input.setText(self.config.get("username", "admin"))
        layout.addRow("Username:", self.username_input)

        # Password
        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText("Password")
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.setText(self.config.get("password", ""))
        layout.addRow("Password:", self.password_input)

        # Total Channels
        self.channels_input = QComboBox()
        self.channels_input.addItems(["4", "8", "16"])
        current_channels = self.config.get("total_channels", 4)
        self.channels_input.setCurrentText(str(current_channels))
        layout.addRow("Total Channels:", self.channels_input)

        # Test Connection Button
        self.test_btn = QPushButton("🔍 Test Connection")
        self.test_btn.clicked.connect(self._test_connection)
        layout.addRow(self.test_btn)

        self.ping_btn = QPushButton("📡 Ping DVR")
        self.ping_btn.clicked.connect(self._ping_dvr)
        layout.addRow(self.ping_btn)

        # Dialog buttons
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def _ping_dvr(self) -> None:
        """Check whether the DVR/NVR is reachable across current router/subnet boundaries."""
        ip = self.ip_input.text().strip()
        port = self.port_input.value()
        if not ip:
            QMessageBox.warning(self, "Validation", "Please enter DVR/NVR IP address.")
            return

        ok, message = ping_dvr(ip, port, timeout=1.5)
        if ok:
            QMessageBox.information(self, "DVR Reachability", f"✅ DVR reachable at {ip}:{port}.\n\n{message}")
        else:
            QMessageBox.warning(self, "DVR Reachability", f"⚠ {message}\n\nCheck router routing, subnet mismatch, or firewall rules before starting the stream.")

    def _test_connection(self) -> None:
        """Test RTSP connection with current settings."""
        ip = self.ip_input.text().strip()
        port = self.port_input.value()
        username = self.username_input.text().strip() or "admin"
        password = self.password_input.text().strip()

        if not ip:
            QMessageBox.warning(self, "Validation", "Please enter DVR/NVR IP address.")
            return

        ok, message = ping_dvr(ip, port, timeout=1.5)
        if not ok:
            QMessageBox.warning(self, "Network Check", f"Camera IP unreachable across router subnet\n\n{message}")
            return

        rtsp_urls = build_rtsp_candidates(ip, port, username, password, 1)
        msg = "\n\n".join(rtsp_urls)
        QMessageBox.information(
            self,
            "Test Connection",
            f"Reachability OK. Trying these fallback RTSP URLs:\n\n{msg}",
        )

    def get_config(self) -> dict:
        """Return the configuration dictionary."""
        return {
            "ip": self.ip_input.text().strip(),
            "port": self.port_input.value(),
            "username": self.username_input.text().strip() or "admin",
            "password": self.password_input.text().strip(),
            "total_channels": int(self.channels_input.currentText()),
        }


class DahuaCameraWidget(QWidget):
    """Standalone PySide6 widget to view Dahua RTSP streams with multi-camera support.

    Supports:
    - Camera settings configuration (IP, port, username, password, channels)
    - Persistent config storage (camera_config.json)
    - Grid view (4 cameras) and single view (click to enlarge)
    - RTSP stream auto-generation and error handling
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Dahua Camera Viewer")
        self.camera_config = {}
        self.capture_threads: dict[int, VideoCaptureThread] = {}
        self._current_channel = 1
        self._view_mode = "single"  # "single" or "grid"
        self._last_frames: dict[int, QImage] = {}
        
        self._load_camera_config()
        self._build_ui()
        
        # Auto-load config channels on startup
        if self.camera_config:
            self._update_channel_combo()

    def _load_camera_config(self) -> None:
        """Load camera configuration from camera_config.json."""
        import json
        from utils.db_path_resolver import get_resource_path
        
        config_file = get_resource_path("camera_config.json")
        try:
            if config_file.exists():
                with open(config_file, "r", encoding="utf-8") as f:
                    self.camera_config = json.load(f)
        except (OSError, json.JSONDecodeError):
            self.camera_config = {}

    def _save_camera_config(self) -> None:
        """Save camera configuration to camera_config.json."""
        import json
        from utils.db_path_resolver import get_resource_path
        
        config_file = get_resource_path("camera_config.json")
        try:
            with open(config_file, "w", encoding="utf-8") as f:
                json.dump(self.camera_config, f, indent=2)
        except OSError as e:
            QMessageBox.warning(self, "Config Save Error", f"Failed to save camera config: {e}")

    def _build_ui(self) -> None:
        """Build the main UI layout."""
        self.setMinimumSize(1000, 700)
        
        # Top toolbar
        toolbar = QHBoxLayout()
        
        self.channel_combo = QComboBox()
        self.channel_combo.setMinimumWidth(150)
        
        self.connect_btn = QPushButton("▶ Connect")
        self.disconnect_btn = QPushButton("⏹ Disconnect")
        self.snapshot_btn = QPushButton("📷 Snapshot")
        self.fullscreen_btn = QPushButton("⛶ Fullscreen")
        self.grid_view_btn = QPushButton("🔲 Grid View")
        self.single_view_btn = QPushButton("🖼 Single View")
        self.settings_btn = QPushButton("⚙ Settings")
        
        toolbar.addWidget(QLabel("Camera:"))
        toolbar.addWidget(self.channel_combo)
        toolbar.addWidget(self.connect_btn)
        toolbar.addWidget(self.disconnect_btn)
        toolbar.addWidget(self.snapshot_btn)
        toolbar.addWidget(self.fullscreen_btn)
        toolbar.addWidget(self.grid_view_btn)
        toolbar.addWidget(self.single_view_btn)
        toolbar.addStretch()
        toolbar.addWidget(self.settings_btn)
        
        # Video display area
        self.video_container = QWidget()
        self.video_layout = QVBoxLayout(self.video_container)
        self.video_layout.setContentsMargins(0, 0, 0, 0)
        self.video_layout.setSpacing(2)
        
        # Single view placeholder
        self.video_label = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.video_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.video_label.setStyleSheet("background: black; color: #00D2FF; font-weight: bold; font-size: 14px;")
        self.video_label.setText("Select camera and click Connect")
        
        self.overlay_label = QLabel(self.video_container)
        self.overlay_label.setStyleSheet("background: rgba(0,0,0,0.6); color: #00D2FF; padding: 8px; border-radius: 4px; font-weight: bold;")
        self.overlay_label.hide()
        self.overlay_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.video_layout.addWidget(self.video_label, 1)
        self.video_layout.addWidget(self.overlay_label)
        
        # Grid view labels (hidden by default)
        self.grid_labels: dict[int, QLabel] = {}
        
        # Main layout
        layout = QVBoxLayout(self)
        layout.addLayout(toolbar)
        layout.addWidget(self.video_container, 1)
        
        # Connect signals
        self.connect_btn.clicked.connect(self.on_connect)
        self.disconnect_btn.clicked.connect(self.on_disconnect)
        self.snapshot_btn.clicked.connect(self.on_snapshot)
        self.fullscreen_btn.clicked.connect(self.on_fullscreen_toggle)
        self.grid_view_btn.clicked.connect(self.on_grid_view)
        self.single_view_btn.clicked.connect(self.on_single_view)
        self.settings_btn.clicked.connect(self.on_settings)
        self.channel_combo.currentIndexChanged.connect(self.on_channel_changed)
        
        self._is_fullscreen = False

    def _update_channel_combo(self) -> None:
        """Update channel combo based on total channels from config."""
        self.channel_combo.blockSignals(True)
        self.channel_combo.clear()
        
        total_channels = self.camera_config.get("total_channels", 4)
        for i in range(1, total_channels + 1):
            self.channel_combo.addItem(f"Channel {i}", i)
        
        self.channel_combo.blockSignals(False)

    def _generate_rtsp_url(self, channel: int) -> Optional[str]:
        """Generate the most reliable RTSP URL from camera config, with dual fallbacks."""
        if not self.camera_config:
            return None

        ip = self.camera_config.get("ip")
        port = self.camera_config.get("port", 554)
        username = self.camera_config.get("username", "admin")
        password = self.camera_config.get("password", "")

        if not ip:
            return None

        candidates = build_rtsp_candidates(ip, port, username, password, channel)
        reachable = None
        for candidate in candidates:
            if ping_dvr(ip, port, timeout=1.0)[0]:
                reachable = candidate
                break
        return reachable or candidates[0]

    def set_rtsp_url(self, url_template: str) -> None:
        """(Deprecated) Set an RTSP URL template. Use camera_config.json instead."""
        pass  # Now using camera_config.json

    def on_channel_changed(self, index: int) -> None:
        """Handle channel selection change."""
        if index >= 0:
            self._current_channel = self.channel_combo.currentData()

    def on_settings(self) -> None:
        """Open camera settings dialog."""
        dialog = CameraSettingsDialog(self.camera_config, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.camera_config = dialog.get_config()
            self._save_camera_config()
            self._update_channel_combo()
            self._show_info("Settings saved successfully!")

    def on_connect(self) -> None:
        """Connect to the selected camera channel."""
        if not self.camera_config.get("ip"):
            QMessageBox.warning(
                self,
                "Camera Not Configured",
                "Please configure camera settings first. Click ⚙ Settings button."
            )
            return
        
        channel = self.channel_combo.currentData()
        if channel is None:
            return
        
        self._current_channel = channel
        rtsp_url = self._generate_rtsp_url(channel)
        
        if not rtsp_url:
            QMessageBox.warning(self, "RTSP Error", "Failed to generate RTSP URL. Check camera settings.")
            return
        
        self._show_info(f"Connecting to Channel {channel}...")
        self.start_capture(channel, rtsp_url)

    def on_disconnect(self) -> None:
        """Disconnect from all cameras."""
        self.stop_all_captures()
        self.overlay_label.hide()
        self.video_label.setText("Disconnected")

    def on_snapshot(self) -> None:
        """Take a snapshot from the currently selected camera."""
        if self._current_channel not in self._last_frames or self._last_frames[self._current_channel] is None:
            QMessageBox.information(self, "Snapshot", "No frame available. Connect to a camera first.")
            return
        
        folder = get_resource_path("snapshots")
        folder.mkdir(exist_ok=True)
        filename = folder / f"snapshot_ch{self._current_channel}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        self._last_frames[self._current_channel].save(str(filename))
        QMessageBox.information(self, "Snapshot Saved", f"Saved to: {filename}")

    def on_fullscreen_toggle(self) -> None:
        """Toggle fullscreen mode."""
        if self._is_fullscreen:
            self.showNormal()
            self._is_fullscreen = False
            self.fullscreen_btn.setText("⛶ Fullscreen")
        else:
            self.showFullScreen()
            self._is_fullscreen = True
            self.fullscreen_btn.setText("⛶ Exit Fullscreen")

    def _recreate_overlay_label(self) -> None:
        """Recreate the overlay label if the native Qt object was already deleted."""
        try:
            if hasattr(self, "overlay_label") and self.overlay_label is not None:
                try:
                    self.overlay_label.deleteLater()
                except RuntimeError:
                    pass
        except Exception:
            pass

        self.overlay_label = QLabel(self.video_container)
        self.overlay_label.setStyleSheet("background: rgba(0,0,0,0.6); color: #00D2FF; padding: 8px; border-radius: 4px; font-weight: bold;")
        self.overlay_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.overlay_label.hide()
        self.video_layout.addWidget(self.overlay_label)

    def _clear_video_layout(self) -> None:
        """Remove all child widgets from the video layout without leaving stale Qt handles."""
        while self.video_layout.count():
            item = self.video_layout.takeAt(0)
            if item is None:
                continue
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.grid_labels.clear()

    def _cleanup_capture_threads(self) -> None:
        """Stop all capture threads before rebuilding the video surface."""
        for channel, thread in list(self.capture_threads.items()):
            if thread is None:
                continue
            try:
                thread.stop()
                thread.quit()
                thread.wait(250)
            except Exception:
                pass
            self.capture_threads.pop(channel, None)

    def on_grid_view(self) -> None:
        """Switch to grid view (4 cameras)."""
        self._view_mode = "grid"
        self._cleanup_capture_threads()
        self._clear_video_layout()
        self._setup_grid_view()
        self._connect_grid_cameras()

    def on_single_view(self) -> None:
        """Switch to single view."""
        self._view_mode = "single"
        self.stop_all_captures()
        self._setup_single_view()

    def _show_info(self, text: str) -> None:
        """Show info message on overlay."""
        try:
            if not hasattr(self, "overlay_label") or self.overlay_label is None:
                raise RuntimeError("overlay label missing")
            if shiboken6.isValid(self.overlay_label) is False:
                raise RuntimeError("overlay label invalid")
            self.overlay_label.setText(text)
        except RuntimeError:
            self._recreate_overlay_label()
            self.overlay_label.setText(text)
        except Exception:
            try:
                if hasattr(self, "overlay_label") and self.overlay_label is not None:
                    self.overlay_label.setText(text)
            except Exception:
                self._recreate_overlay_label()
                self.overlay_label.setText(text)

        try:
            self.overlay_label.adjustSize()
            self.overlay_label.move(12, 12)
            self.overlay_label.show()
            QTimer.singleShot(3000, self.overlay_label.hide)
        except RuntimeError:
            self._recreate_overlay_label()
            self.overlay_label.setText(text)
            self.overlay_label.adjustSize()
            self.overlay_label.move(12, 12)
            self.overlay_label.show()
            QTimer.singleShot(3000, self.overlay_label.hide)

    def _setup_grid_view(self) -> None:
        """Setup 4-camera grid layout."""
        # Clear video layout
        while self.video_layout.count():
            self.video_layout.takeAt(0).widget().deleteLater()
        
        self.grid_labels.clear()
        
        # Create 2x2 grid
        grid_widget = QWidget()
        grid = QGridLayout(grid_widget)
        grid.setSpacing(4)
        grid.setContentsMargins(4, 4, 4, 4)
        
        total_channels = self.camera_config.get("total_channels", 4)
        
        for i in range(1, min(5, total_channels + 1)):  # Max 4 for grid view
            label = QLabel()
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setStyleSheet("background: black; color: #00D2FF; font-size: 12px; border: 1px solid #00D2FF;")
            label.setText(f"Channel {i}\nConnecting...")
            label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            label.setCursor(Qt.CursorShape.PointingHandCursor)
            
            # Store channel number for click handling
            label.channel = i
            label.mousePressEvent = lambda ev, ch=i: self._on_grid_label_clicked(ch)
            
            self.grid_labels[i] = label
            row = (i - 1) // 2
            col = (i - 1) % 2
            grid.addWidget(label, row, col)
        
        self.video_layout.addWidget(grid_widget)

    def _on_grid_label_clicked(self, channel: int) -> None:
        """Handle grid label click to switch to single view."""
        self.on_single_view()
        self.channel_combo.setCurrentIndex(channel - 1)
        self.on_connect()

    def _setup_single_view(self) -> None:
        """Setup single camera view."""
        # Clear video layout
        while self.video_layout.count():
            self.video_layout.takeAt(0).widget().deleteLater()
        
        self.grid_labels.clear()
        
        self.video_label.setStyleSheet("background: black; color: #00D2FF; font-weight: bold; font-size: 14px;")
        self.video_label.setText("Select camera and click Connect")
        self.video_layout.addWidget(self.video_label, 1)

    def _connect_grid_cameras(self) -> None:
        """Connect to all cameras in grid view."""
        self._cleanup_capture_threads()

        if not self.camera_config.get("ip"):
            self._show_info("⚠ Camera not configured. Click ⚙ Settings.")
            return

        total_channels = self.camera_config.get("total_channels", 4)
        for channel in range(1, min(5, total_channels + 1)):
            rtsp_url = self._generate_rtsp_url(channel)
            if rtsp_url:
                self.start_capture(channel, rtsp_url)

    def start_capture(self, channel: int, rtsp_url: str) -> None:
        """Start video capture for a channel."""
        if channel in self.capture_threads and self.capture_threads[channel]:
            try:
                self.capture_threads[channel].stop()
            except Exception:
                pass
        
        thread = VideoCaptureThread(rtsp_url, parent=self)
        thread.frame_ready.connect(lambda img, ch=channel: self._on_frame(ch, img))
        thread.status.connect(lambda msg, ch=channel: self._on_status(ch, msg))
        thread.start()
        
        self.capture_threads[channel] = thread

    def stop_all_captures(self) -> None:
        """Stop all video captures."""
        for thread in self.capture_threads.values():
            if thread:
                try:
                    thread.stop()
                except Exception:
                    pass
        self.capture_threads.clear()
        self._last_frames.clear()

    def _on_frame(self, channel: int, qimg: QImage) -> None:
        """Handle frame received from capture thread."""
        self._last_frames[channel] = qimg
        
        if self._view_mode == "single" and channel == self._current_channel:
            pix = QPixmap.fromImage(qimg)
            target = self.video_label.size()
            if target.width() > 0 and target.height() > 0:
                scaled = pix.scaled(target, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                self.video_label.setPixmap(scaled)

        elif self._view_mode == "grid" and channel in self.grid_labels:
            pix = QPixmap.fromImage(qimg)
            target = self.grid_labels[channel].size()
            if target.width() > 0 and target.height() > 0:
                scaled = pix.scaled(target, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                self.grid_labels[channel].setPixmap(scaled)

    def _on_status(self, channel: int, text: str) -> None:
        """Handle status message from capture thread."""
        if text.lower().startswith("connected"):
            if self._view_mode == "single":
                self.overlay_label.hide()
            elif channel in self.grid_labels:
                self.grid_labels[channel].setText(f"Channel {channel}\n✓ Connected")
        
        elif text.lower().startswith("connecting"):
            if self._view_mode == "single":
                self._show_info(f"📡 Connecting to Channel {channel}...")
            elif channel in self.grid_labels:
                self.grid_labels[channel].setText(f"Channel {channel}\nConnecting...")
        
        elif "error" in text.lower() or "offline" in text.lower():
            msg = f"Channel {channel}: Camera Offline or Wrong Credentials"
            if self._view_mode == "single":
                self._show_info(f"⚠ {msg}")
            elif channel in self.grid_labels:
                self.grid_labels[channel].setText(f"Channel {channel}\n⚠ Offline")

    def resizeEvent(self, event) -> None:
        """Handle window resize."""
        super().resizeEvent(event)
        if self.overlay_label.isVisible():
            self.overlay_label.move(12, 12)

    def closeEvent(self, event) -> None:
        """Clean up on close."""
        self.stop_all_captures()
        super().closeEvent(event)


if __name__ == "__main__":
    # Quick manual test harness
    from PySide6.QtWidgets import QApplication
    import sys

    app = QApplication(sys.argv)
    w = DahuaCameraWidget()
    # Camera settings are now configured via the Settings dialog
    # Click "⚙ Settings" to configure IP, port, username, password, and channels
    w.show()
    sys.exit(app.exec())
