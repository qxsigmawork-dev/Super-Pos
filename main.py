import sys
import os
import shutil
import traceback
from datetime import datetime
from pathlib import Path
from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtCore import QObject, Qt
from views.login_window import LoginWindow
from views.main_window import MainWindow
from utils.auto_select_inputs import install_numeric_input_auto_select
from utils.db_path_resolver import get_resource_path
from utils.theme_manager import ThemeManager
from PySide6.QtGui import QIcon


def resource_path(relative_path):
    """Resolve paths for development runs and PyInstaller bundles."""
    try:
        base_path = sys._MEIPASS
    except AttributeError:
        base_path = os.path.dirname(os.path.abspath(__file__))

    return os.path.join(base_path, relative_path)


def global_exception_hook(exctype, value, tb):
    """
    Global crash handler: Catches unhandled exceptions and prevents
    the application from abruptly terminating.
    """
    error_msg = "".join(traceback.format_exception(exctype, value, tb))
    print(error_msg, file=sys.stderr)
    
    # Ensure logs directory exists
    os.makedirs("logs", exist_ok=True)
    try:
        with open("logs/crash_history.log", "a", encoding="utf-8") as f:
            f.write(f"--- CRASH LOG: {datetime.now().isoformat()} ---\n")
            f.write(error_msg)
            f.write("\n" + "="*50 + "\n")
    except Exception as log_err:
        print(f"Failed to write crash log: {log_err}")

    # Display user-friendly notification
    try:
        msg = QMessageBox()
        msg.setIcon(QMessageBox.Icon.Critical)
        msg.setWindowTitle("Unexpected Application Error")
        msg.setText("An unexpected error occurred in SuperPOS.")
        msg.setInformativeText("The details have been logged to logs/crash_history.log. You can continue using the software.")
        msg.setDetailedText(error_msg)
        msg.setStandardButtons(QMessageBox.StandardButton.Ok)
        msg.exec()
    except Exception:
        pass  # Prevent secondary crashes if GUI fails to render

def check_environment():
    """Verifies essential paths and creates required folders."""
    os.makedirs("logs", exist_ok=True)
    os.makedirs("backups", exist_ok=True)
    os.makedirs(r"C:\SuperPOS_Data", exist_ok=True)

    app_root_db = Path(__file__).resolve().parent / "super_pos.db"
    safe_db = Path(r"C:\SuperPOS_Data\super_pos.db")
    if app_root_db.exists() and not safe_db.exists():
        shutil.copy2(app_root_db, safe_db)
        print(f"[DB MIGRATION] Migrated local database to {safe_db}")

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
        self.main_window.logout_requested.connect(self.show_login_window)
        self.main_window.showMaximized()
    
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
    
    import ctypes
    try:
        # Explicitly set AppUserModelID so Windows taskbar groups and shows the
        # correct custom application icon. Wrap in try/except for cross-platform safety.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('mycompany.superpos.pos.10')
    except Exception:
        pass

    app = QApplication(sys.argv)
    # Resolve bundled/development resource path for the application icon.
    icon_path = resource_path("assets/app_icon.png")
    if os.path.exists(icon_path):
        app.setWindowIcon(QIcon(str(icon_path)))
    install_numeric_input_auto_select(app)
    ThemeManager.apply_theme(app, ThemeManager.get_saved_theme())
    app.setStyle('Fusion')
    print(f"Runtime database path: {get_resource_path('super_pos.db')}")
    
    controller = AppController(app)
    controller.run()
    
    sys.exit(app.exec())

if __name__ == "__main__":
    main()
