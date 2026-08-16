"""Application-wide, persistent visual themes for SuperPOS."""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication


CONFIG_FILE = Path(__file__).resolve().parent.parent / "config.json"

DARK_THEME = """
QWidget { background:#F8FAFC; color:#1E293B; font-family:'Segoe UI', Arial, sans-serif; font-size:13px; }
QMainWindow, QDialog { background:#F8FAFC; }
QFrame, QGroupBox { background:#FFFFFF; border:1px solid #00D2FF; border-radius:10px; }
QGroupBox::title { color:#06B6D4; subcontrol-origin:margin; subcontrol-position:top left; padding:0 5px; font-weight:700; }
QLabel { background:transparent; color:#1E293B; }
QLabel.secondary, QLabel#subtitle, QLabel#StatSubtitle, QLabel#StatMetricMuted { color:#475569; }
QPushButton { background:#2563EB; color:#FFFFFF; border:0; border-radius:8px; padding:10px 16px; font-weight:700; }
QPushButton:hover { background:#1D4ED8; }
QPushButton:pressed { background:#1E40AF; }
QPushButton:disabled { background:#94A3B8; color:#E2E8F0; }
QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox, QDateEdit { background:#FFFFFF; color:#1E293B; border:1px solid #94A3B8; border-radius:6px; padding:8px; font-weight:600; }
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QDateEdit:focus { border:2px solid #2563EB; background:#FFFFFF; }
QComboBox::drop-down { border:0; }
QComboBox QAbstractItemView { background:#FFFFFF; color:#1E293B; border:1px solid #CBD5E1; selection-background-color:#DBEAFE; selection-color:#1E293B; }
QTableWidget { background:#FFFFFF; alternate-background-color:#F1F5F9; color:#0F172A; border:1px solid #E2E8F0; border-radius:7px; gridline-color:#94A3B8; selection-background-color:#DBEAFE; selection-color:#1E293B; }
QTableWidget::item { padding:8px; border:1px solid #F1F5F9; color:#0F172A; }
QTableWidget::item:alternate { background-color:#F1F5F9; }
QTableWidget::item:selected { background:#DBEAFE; color:#1E293B; }
QTableView { background:#FFFFFF; alternate-background-color:#F1F5F9; color:#0F172A; border:1px solid #E2E8F0; border-radius:7px; gridline-color:#94A3B8; }
QTableView::item { padding:8px; border:1px solid #F1F5F9; }
QTableView::item:selected { background:#DBEAFE; color:#1E293B; }
QHeaderView::section { background:#1E3A8A; color:#FFFFFF; border:0; padding:12px; font-weight:800; height:35px; }
QHeaderView::section:hover { background:#1E40AF; }
QTabWidget::pane { background:#FFFFFF; border:1px solid #E2E8F0; border-radius:8px; }
QTabBar::tab { background:#F8FAFC; color:#475569; border:1px solid #E2E8F0; padding:10px 16px; border-bottom:0; }
QTabBar::tab:selected { background:#FFFFFF; color:#2563EB; font-weight:800; }
QScrollBar:vertical { background:#F1F5F9; width:12px; border-radius:6px; }
QScrollBar::handle:vertical { background:#94A3B8; min-height:30px; border-radius:6px; }
QFrame#StatisticsPanel { background:#ECFEFF; border:1px solid #00D2FF; border-radius:12px; }
QLabel#StatHeader { color:#06B6D4; font-size:16pt; font-weight:800; }
QLabel#StatMetric, QLabel#CardValue { color:#0F172A; font-weight:600; }
QFrame#ModuleCard, QPushButton#LaunchTile { background:#FFFFFF; border:2px solid #00D2FF; border-radius:12px; color:#0F172A; font-weight:bold; }
QFrame#ModuleCard:hover, QPushButton#LaunchTile:hover { background:#ECFEFF; border:2px solid #06B6D4; }
QPushButton#LogoutButton, QPushButton#RefreshButton { background:#2563EB; color:#FFFFFF; border:1px solid #2563EB; border-radius:7px; padding:8px 18px; font-weight:800; }
QPushButton#LogoutButton:hover, QPushButton#RefreshButton:hover { background:#1D4ED8; }
QFrame#TopBar { border-bottom:1px solid #2563EB; background:#FFFFFF; }
QFrame#FooterBar { background:#FFFFFF; border-top:1px solid #E2E8F0; }
QLabel#FooterText { color:#475569; font-size:12px; font-weight:700; }
QLabel { color:#0F172A; }
QFormLayout QLabel { color:#1E293B; font-weight:bold; }
"""

LIGHT_THEME = DARK_THEME


class ThemeManager:
    """Single source of truth for applying and persisting application themes."""

    THEMES = {"Dark Theme": DARK_THEME, "Light Theme": LIGHT_THEME}

    @classmethod
    def canonical_name(cls, theme_name: str) -> str:
        return {"dark": "Dark Theme", "dark theme": "Dark Theme", "light": "Light Theme", "light theme": "Light Theme"}.get(str(theme_name).strip().lower(), "Dark Theme")

    @classmethod
    def get_saved_theme(cls) -> str:
        qsettings_theme = QSettings("SuperPOS", "SuperPOS").value("theme", "")
        if qsettings_theme:
            return cls.canonical_name(qsettings_theme)
        try:
            with CONFIG_FILE.open(encoding="utf-8") as config_file:
                return cls.canonical_name(json.load(config_file).get("theme", "Dark Theme"))
        except (OSError, json.JSONDecodeError):
            return "Dark Theme"

    @classmethod
    def save_theme(cls, theme_name: str) -> str:
        canonical = cls.canonical_name(theme_name)
        QSettings("SuperPOS", "SuperPOS").setValue("theme", canonical)
        try:
            config = json.loads(CONFIG_FILE.read_text(encoding="utf-8")) if CONFIG_FILE.exists() else {}
        except (OSError, json.JSONDecodeError):
            config = {}
        config["theme"] = canonical
        CONFIG_FILE.write_text(json.dumps(config, indent=4), encoding="utf-8")
        return canonical

    @classmethod
    def apply_theme(cls, app: QApplication, theme_name: str) -> None:
        app.setStyleSheet(cls.THEMES[cls.canonical_name(theme_name)])


def get_saved_theme() -> str: return ThemeManager.get_saved_theme()
def save_theme_preference(theme_name: str) -> str: return ThemeManager.save_theme(theme_name)
def apply_theme(app: QApplication, theme_name: str) -> None: ThemeManager.apply_theme(app, theme_name)
