import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

from views.main_window import MainDashboardView
from views.sales_window import SalesWindow
from views.system_settings_window import SystemSettingsWindow


class SettingsStore:
    def __init__(self):
        self.values = {"enable_voice_item_add": "false"}
        self.connection = sqlite3.connect(":memory:")

    def get_setting(self, key, default=""):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value


class WidgetState:
    def __init__(self):
        self.visible = False
        self.enabled = False

    def setVisible(self, visible):
        self.visible = bool(visible)

    def setEnabled(self, enabled):
        self.enabled = bool(enabled)


class SettingsHost:
    def __init__(self, store, sales_window):
        self.db = store
        self.active_windows = {"sales_counter": sales_window}

    def _launch_fresh(self, _key, factory, *, action=None):
        return factory()

    def _is_valid_qt_object(self, widget):
        return widget is not None

    def _set_sales_voice_item_add_enabled(self, enabled):
        return MainDashboardView._set_sales_voice_item_add_enabled(self, enabled)

    def _refresh_sales_preferences(self):
        return MainDashboardView._refresh_sales_preferences(self)

    def update_header_branding(self):
        pass


def _sales_state(store):
    sales = SimpleNamespace(
        db=store,
        voice_item_add_enabled=False,
        btn_voice_order=WidgetState(),
        voice_status_label=WidgetState(),
        voice_action=WidgetState(),
        cart=SimpleNamespace(rowCount=lambda: 1),
    )
    sales._setting_enabled = lambda key: SalesWindow._setting_enabled(sales, key)
    sales.set_voice_item_add_enabled = (
        lambda enabled: SalesWindow.set_voice_item_add_enabled(sales, enabled)
    )
    return sales


def test_ai_voice_toggle_updates_open_counter_and_saved_value(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    store = SettingsStore()
    sales = _sales_state(store)
    SalesWindow.refresh_runtime_settings(sales)
    assert not sales.btn_voice_order.visible

    host = SettingsHost(store, sales)
    settings = MainDashboardView.open_settings(host)
    settings.CONFIG_FILE = Path(tmp_path) / "config.json"
    monkeypatch.setattr(settings, "_active_model_name", lambda: "gemini-3.7-flash")
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Ok,
    )

    try:
        settings.enable_voice_item_add_check.setChecked(True)
        assert sales.voice_item_add_enabled
        assert sales.btn_voice_order.visible
        assert sales.voice_status_label.visible
        assert sales.voice_action.enabled

        settings._save_settings()
        assert store.get_setting("enable_voice_item_add") == "true"

        restarted_sales = _sales_state(store)
        SalesWindow.refresh_runtime_settings(restarted_sales)
        assert restarted_sales.btn_voice_order.visible

        settings.enable_voice_item_add_check.setChecked(False)
        assert not sales.voice_item_add_enabled
        assert not sales.btn_voice_order.visible
        assert not sales.voice_status_label.visible
        assert not sales.voice_action.enabled

        settings._save_settings()
        assert store.get_setting("enable_voice_item_add") == "false"
        SalesWindow.refresh_runtime_settings(restarted_sales)
        assert not restarted_sales.btn_voice_order.visible
    finally:
        settings.close()
        app.processEvents()
        store.connection.close()
