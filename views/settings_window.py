"""Compatibility settings window with persistent light/dark theme support."""
from PySide6.QtWidgets import QApplication

from views.system_settings_window import SystemSettingsWindow
from utils.theme_manager import ThemeManager


class SettingsWindow(SystemSettingsWindow):
    """Public settings-window name retained for existing imports."""

    def _on_theme_changed(self, selected_theme: str) -> None:
        """Restyle the entire running application as soon as the combo changes."""
        app = QApplication.instance()
        if app is not None:
            ThemeManager.apply_theme(app, selected_theme)
        ThemeManager.save_theme(selected_theme)
