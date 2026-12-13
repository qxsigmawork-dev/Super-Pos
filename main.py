import atexit
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import traceback
import urllib.request
from datetime import datetime
from pathlib import Path


def _configure_windowed_stdio() -> None:
    """Keep print-based startup diagnostics safe and available without a console."""
    if sys.stdout is not None and sys.stderr is not None:
        return

    log_root = Path(
        os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    )
    log_path = log_root / "SuperPOS" / "logs" / "startup.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        stream = log_path.open("a", encoding="utf-8", buffering=1)
    except OSError:
        stream = open(os.devnull, "w", encoding="utf-8", buffering=1)
    sys.stdout = stream
    sys.stderr = stream


_configure_windowed_stdio()

from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtCore import QObject, Qt

from views.login_window import LoginWindow
from views.main_window import MainWindow
from views.activation_window import ActivationWindow, is_activated
from views.setup_admin_window import SetupAdminWindow, has_registered_users
from views.system_settings_window import (
    wait_for_google_drive_workers,
    wait_for_update_workers,
)
from views.database_hub_widget import wait_for_database_drive_workers
from utils.auto_select_inputs import install_numeric_input_auto_select
from utils.theme_manager import ThemeManager
from PySide6.QtGui import QIcon
from database.db_manager import DatabaseManager
from db_helper import DB_PATH
from services.google_drive_backup import backup_on_app_exit
from utils.floating_avatar import AssistantSpeechThread

bridge_process = None


def get_resource_path(relative_path: str) -> str:
    """Resolve bundled resources in PyInstaller builds and source runs."""
    if hasattr(sys, "_MEIPASS"):
        base_path = sys._MEIPASS
    else:
        base_path = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base_path, relative_path)


def _whatsapp_bridge_directory() -> str:
    """Find the bundled bridge beside the source entry point or executable."""
    roots = [os.path.dirname(os.path.abspath(__file__))]
    if getattr(sys, "frozen", False):
        roots = [get_resource_path(""), os.path.dirname(os.path.abspath(sys.executable))]

    for root in roots:
        candidate = os.path.join(root, "whatsapp_bridge")
        if os.path.isfile(os.path.join(candidate, "server.js")):
            return candidate
    return os.path.join(roots[0], "whatsapp_bridge")


def _whatsapp_bridge_log_path() -> Path:
    log_root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return log_root / "SuperPOS" / "logs" / "whatsapp_bridge.log"


def _bridge_health(port: int) -> bool:
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/health",
            timeout=0.5,
        ) as response:
            health = json.loads(response.read().decode("utf-8"))
        if not isinstance(health, dict):
            return False
        return health.get("service") == "superpos-whatsapp-bridge" and health.get("api_version", 0) >= 3
    except (OSError, ValueError):
        return False


def _legacy_bridge_status(port: int) -> str | None:
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/status",
            timeout=0.5,
        ) as response:
            status = json.loads(response.read().decode("utf-8"))
        if not isinstance(status, dict):
            return None
        return status.get("status")
    except (OSError, ValueError):
        return None


def _select_whatsapp_bridge_port() -> tuple[int, bool]:
    for port in range(3000, 3011):
        if _bridge_health(port):
            return port, True

        legacy_status = _legacy_bridge_status(port)
        if legacy_status in {"connected", "waiting_for_scan"}:
            return port, True

    for port in range(3000, 3011):
        with socket.socket() as port_probe:
            try:
                port_probe.bind(("127.0.0.1", port))
                if port != 3000:
                    print(
                        f"Port 3000 is unavailable; starting the WhatsApp bridge "
                        f"on port {port}."
                    )
                return port, False
            except OSError:
                continue

    with socket.socket() as fallback_probe:
        fallback_probe.bind(("127.0.0.1", 0))
        fallback_port = fallback_probe.getsockname()[1]
    print(
        "Ports 3000-3010 are unavailable; "
        f"starting the WhatsApp bridge on port {fallback_port}."
    )
    return fallback_port, False


def start_whatsapp_bridge() -> None:
    """Start the local Baileys bridge without opening a console window."""
    global bridge_process
    if bridge_process is not None and bridge_process.poll() is None:
        return

    bridge_directory = _whatsapp_bridge_directory()
    server_file = os.path.join(bridge_directory, "server.js")
    if not os.path.isfile(server_file):
        print(f"WhatsApp bridge not started: server.js not found at {server_file}")
        return

    bridge_port, bridge_is_running = _select_whatsapp_bridge_port()
    os.environ["SUPERPOS_WHATSAPP_BRIDGE_PORT"] = str(bridge_port)
    if bridge_is_running:
        print(f"Using the WhatsApp bridge at 127.0.0.1:{bridge_port}.")
        return

    bundled_node = get_resource_path(os.path.join("node_runtime", "node.exe"))
    node_executable = bundled_node if os.path.isfile(bundled_node) else shutil.which("node")
    if not node_executable:
        print("WhatsApp bridge not started: Node.js runtime was not found.")
        return

    environment = os.environ.copy()
    environment["PORT"] = str(bridge_port)
    log_path = _whatsapp_bridge_log_path()
    if getattr(sys, "frozen", False):
        app_data = os.environ.get("APPDATA") or os.path.expanduser("~")
        auth_directory = os.path.join(app_data, "SuperPOS", "whatsapp_auth")
        os.makedirs(auth_directory, exist_ok=True)
        environment["WHATSAPP_AUTH_DIR"] = auth_directory

    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as log_file:
            log_file.write(
                f"\n[{datetime.now().isoformat(timespec='seconds')}] "
                f"Starting WhatsApp bridge on 127.0.0.1:{bridge_port}.\n"
            )
            log_file.flush()
            bridge_process = subprocess.Popen(
                [node_executable, "server.js"],
                cwd=bridge_directory,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                creationflags=creation_flags,
            )
        print(
            f"Starting WhatsApp bridge on 127.0.0.1:{bridge_port}; "
            f"logs: {log_path}"
        )
    except OSError as error:
        bridge_process = None
        print(f"WhatsApp bridge could not be started: {error}")


def stop_whatsapp_bridge() -> None:
    """Stop the bridge process owned by this POS instance."""
    global bridge_process
    process = bridge_process
    bridge_process = None
    if process is None or process.poll() is not None:
        return

    try:
        process.terminate()
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
    except OSError as error:
        print(f"WhatsApp bridge shutdown failed: {error}")


atexit.register(stop_whatsapp_bridge)


def run_api() -> None:
    """Compatibility no-op; the standalone API server is disabled."""
    return


def prewarm_voice_stock() -> None:
    """Build the voice stock catalog without delaying the login window."""
    try:
        manager = DatabaseManager(db_path=DB_PATH)
        manager.get_voice_catalog_context()
        manager.connection.close()
    except Exception as error:
        print(f"Voice stock pre-warm skipped: {error}")


def get_icon_path(relative_path="assets/logo.ico"):
    """Resolve an icon path in development and PyInstaller bundle modes."""
    base_path = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_path, relative_path)


def resource_path(relative_path):
    """Resolve paths for development runs and PyInstaller bundles."""
    try:
        base_path = sys._MEIPASS
    except AttributeError:
        base_path = os.path.dirname(os.path.abspath(__file__))

    return os.path.join(base_path, relative_path)


def global_exception_hook(exctype, value, tb):
    """Write unhandled exceptions to disk and show a non-fatal message to the user."""
    error_msg = "".join(traceback.format_exception(exctype, value, tb))
    print(error_msg, file=sys.stderr)

    log_dir = Path(r"C:\SuperPOS_Data")
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "crash_log.txt"
    try:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(f"--- CRASH LOG: {datetime.now().isoformat()} ---\n")
            f.write(error_msg)
            f.write("\n" + "=" * 50 + "\n")
    except Exception as log_err:
        print(f"Failed to write crash log: {log_err}")

    try:
        msg = QMessageBox()
        msg.setIcon(QMessageBox.Icon.Critical)
        msg.setWindowTitle("Unexpected Application Error")
        msg.setText("SuperPOS ke andar ek unexpected error a gai.")
        msg.setInformativeText(
            "Issue ko crash_log.txt mein save kar diya gaya hai. Aap app ko continue kar sakte hain."
        )
        msg.setDetailedText(error_msg)
        msg.setStandardButtons(QMessageBox.StandardButton.Ok)
        msg.exec()
    except Exception:
        pass

def check_environment():
    """Verifies essential paths and creates required folders."""
    os.makedirs("logs", exist_ok=True)
    os.makedirs("backups", exist_ok=True)

    db_path = DB_PATH
    program_data_dir = os.path.dirname(db_path)
    os.makedirs(program_data_dir, exist_ok=True)

    safe_db = Path(db_path)
    safe_db.parent.mkdir(parents=True, exist_ok=True)
    if not safe_db.exists():
        safe_db.touch()
        print(f"[DB INIT] Created fresh database at {safe_db}")

    try:
        db_mgr = DatabaseManager(db_path=db_path)
        db_mgr.initialize_database()
        db_mgr.auto_patch_database()
        db_mgr.connection.close()
        print(f"[DB INIT] Database schema verified, initialized, and auto-patched at {safe_db}")
    except Exception as e:
        print(f"[DB INIT] Warning initializing database schema: {e}")

class AppController(QObject):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.activation_window = None
        self.setup_admin_window = None
        self.login_window = None
        self.main_window = None
        self.greeting_speech_thread = None
        self.app.setQuitOnLastWindowClosed(False)

    def run(self):
        if is_activated():
            self._route_post_activation()
        else:
            self.show_activation_window()

    def _route_post_activation(self):
        """If users table is empty, launch SetupAdminWindow; otherwise LoginWindow."""
        if not has_registered_users(DB_PATH):
            self.show_setup_admin_window()
        else:
            self.show_login_window()

    def show_activation_window(self):
        self.activation_window = ActivationWindow()
        self.activation_window.activation_successful.connect(self.on_activation_success)
        self.activation_window.setAttribute(Qt.WA_DeleteOnClose)
        self.activation_window.destroyed.connect(self.on_activation_window_closed)
        self.activation_window.show()

    def on_activation_success(self):
        if self.activation_window:
            try:
                self.activation_window.destroyed.disconnect(self.on_activation_window_closed)
            except Exception:
                pass
            self.activation_window = None
        self._route_post_activation()

    def on_activation_window_closed(self):
        if self.setup_admin_window is None and self.login_window is None and self.main_window is None:
            self.app.quit()

    def show_setup_admin_window(self):
        self.setup_admin_window = SetupAdminWindow(database=DB_PATH)
        self.setup_admin_window.setup_successful.connect(self.on_setup_admin_success)
        self.setup_admin_window.setAttribute(Qt.WA_DeleteOnClose)
        self.setup_admin_window.destroyed.connect(self.on_setup_admin_window_closed)
        self.setup_admin_window.show()

    def on_setup_admin_success(self, user_info):
        if self.setup_admin_window:
            try:
                self.setup_admin_window.destroyed.disconnect(self.on_setup_admin_window_closed)
            except Exception:
                pass
            self.setup_admin_window = None
        self.show_login_window()

    def on_setup_admin_window_closed(self):
        if self.login_window is None and self.main_window is None:
            self.app.quit()

    def show_login_window(self):
        if self.main_window:
            self.main_window.close()
            self.main_window = None

        self.login_window = LoginWindow()
        self.login_window.login_successful.connect(self.show_main_window)
        # If the user closes the login window, quit the app
        self.login_window.setAttribute(Qt.WA_DeleteOnClose)
        self.login_window.destroyed.connect(self.on_login_window_closed)
        self.login_window.show()

    def show_main_window(self, user_info):
        # The login window closes itself on success, which will trigger on_login_window_closed.
        # Disconnect the slot to prevent quitting.
        self.login_window.destroyed.disconnect(self.on_login_window_closed)
        self.login_window = None

        self.main_window = MainWindow(user_info)
        self.main_window.setWindowIcon(QIcon(get_icon_path("assets/logo.ico")))
        if self.main_window.windowIcon().isNull():
            self.main_window.setWindowIcon(QIcon(get_icon_path("assets/app_logo.ico")))
        self.main_window.logout_requested.connect(self.show_login_window)
        self.main_window.showFullScreen()
        self.greeting_speech_thread = AssistantSpeechThread(
            "Welcome to SuperPOS.",
            self,
        )
        self.greeting_speech_thread.finished.connect(
            lambda worker=self.greeting_speech_thread: self._greeting_speech_finished(worker)
        )
        self.greeting_speech_thread.start()

    def _greeting_speech_finished(self, worker: AssistantSpeechThread) -> None:
        if self.greeting_speech_thread is worker:
            self.greeting_speech_thread = None
        worker.deleteLater()
    
    def on_login_window_closed(self):
        # This slot is connected only when the login window is shown.
        # If the main window has not been created by then, it means the user
        # closed the login screen, so we should quit.
        if self.main_window is None:
            self.app.quit()

def main():
    # Set the anti-crash exception interceptor
    sys.excepthook = global_exception_hook
    
    check_environment()
    start_whatsapp_bridge()
    
    try:
        # Explicitly set AppUserModelID so Windows taskbar groups and shows the
        # correct custom application icon. Wrap in try/except for cross-platform safety.
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('italiodigital.superpos.app.v1')
    except Exception:
        pass

    app = QApplication(sys.argv)
    app.aboutToQuit.connect(wait_for_google_drive_workers)
    app.aboutToQuit.connect(wait_for_update_workers)
    app.aboutToQuit.connect(wait_for_database_drive_workers)
    app.aboutToQuit.connect(lambda: backup_on_app_exit(DB_PATH))
    app.aboutToQuit.connect(stop_whatsapp_bridge)
    app.setWindowIcon(QIcon(get_icon_path("assets/logo.ico")))
    if app.windowIcon().isNull():
        app.setWindowIcon(QIcon(get_icon_path("assets/app_logo.ico")))
    install_numeric_input_auto_select(app)
    ThemeManager.apply_theme(app, ThemeManager.get_saved_theme())
    app.setStyle('Fusion')
    print(f"Runtime database path: {DB_PATH}")

    # Activation screen is unavailable after rollback; skip license gate to keep app usable.
    threading.Thread(target=prewarm_voice_stock, daemon=True).start()

    controller = AppController(app)
    controller.run()

    sys.exit(app.exec())

if __name__ == "__main__":
    main()
