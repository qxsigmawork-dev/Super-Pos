import sys
import os
import shutil
import threading
import traceback
from datetime import datetime
from pathlib import Path

try:
    import uvicorn
except ImportError:  # Optional in this rollback environment
    uvicorn = None

from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtCore import QObject, Qt

try:
    from api_server import app as fastapi_app
except Exception:
    fastapi_app = None

from views.login_window import LoginWindow
from views.main_window import MainWindow
# ActivationWindow was removed during rollback; bypass activation gating so app starts.
from utils.auto_select_inputs import install_numeric_input_auto_select
from utils.db_path_resolver import get_resource_path
from utils.theme_manager import ThemeManager
from PySide6.QtGui import QIcon
from database.db_manager import DatabaseManager
from db_helper import DB_PATH


def run_api() -> None:
    """Run the local FastAPI server without blocking the Qt UI thread."""
    if uvicorn is None or fastapi_app is None:
        print("FastAPI server skipped: API dependencies are not installed in this environment.")
        return
    uvicorn.run(fastapi_app, host="0.0.0.0", port=8000)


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

class AppController(QObject):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.login_window = None
        self.main_window = None
        self.app.setQuitOnLastWindowClosed(False)

    def run(self):
        self.show_login_window()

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
    
    try:
        # Explicitly set AppUserModelID so Windows taskbar groups and shows the
        # correct custom application icon. Wrap in try/except for cross-platform safety.
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('italiodigital.superpos.app.v1')
    except Exception:
        pass

    app = QApplication(sys.argv)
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

    api_thread = threading.Thread(target=run_api, daemon=True)
    api_thread.start()

    sys.exit(app.exec())

if __name__ == "__main__":
    main()
