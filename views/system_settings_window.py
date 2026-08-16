
import sys
import json
from pathlib import Path
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QComboBox, QCheckBox, QGridLayout, QGroupBox,
    QMessageBox, QDialog, QDialogButtonBox, QTabWidget, QFormLayout,
    QTextEdit, QSpinBox, QDoubleSpinBox, QFileDialog
)
from PySide6.QtPrintSupport import QPrinterInfo
from PySide6.QtCore import Qt, Signal, QSettings
from PySide6.QtGui import QFont, QIcon
from utils.db_path_resolver import get_resource_path
from utils.theme_manager import apply_theme, save_theme_preference

class SystemSettingsWindow(QWidget):
    """
    A comprehensive system settings module for Super Stationers & Sports.
    Allows configuration of shop metadata, hardware, sales rules, and backups.
    Settings are persisted to a JSON file.
    """
    settings_saved = Signal()
    CONFIG_FILE = Path(__file__).resolve().parent.parent / "config.json"

    DEFAULT_SETTINGS = {
        "shop_name": "Super Stationers & Sports",
        "branch_name": "LALAMUSA",
        "phone_numbers": "",
        "address": "",
        "receipt_header": "",
        "receipt_footer": "Goods once sold cannot be returned or exchanged.",
        "thermal_printer": "A6S",
        "label_printer": "A6S",
        "thermal_paper_size": "80mm",
        "thermal_paper_width_mm": 80.0,
        "thermal_content_width_mm": 76.0,
        "thermal_left_margin_mm": 0.0,
        "thermal_right_margin_mm": 0.0,
        "thermal_font_size_pt": 9.0,
        "thermal_line_height": 1.15,
        "a5_printer": "HP LaserJet 1018",
        "a5_orientation": "Portrait",
        "print_strategy": "Ask Every Checkout",
        "auto_print_receipt": False,
        "open_cash_drawer": True,
        "scanner_beep": False,
        "default_discount_percent": 0.0,
        "enable_gst": False,
        "gst_percent": 0.0,
        "low_stock_limit": 5,
        "backup_path": str(Path.home() / "SuperPOS_Backups"),
        "backup_frequency": "On Session Close",
        "theme": "Dark Theme",
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self._init_ui()
        self._load_settings()

    def _init_ui(self):
        """Initializes the user interface."""
        self.setWindowTitle("System Settings")
        self.setWindowIcon(QIcon(str(get_resource_path("assets/settings.png"))))
        self.setMinimumSize(800, 600)

        main_layout = QVBoxLayout(self)
        
        self.tabs = QTabWidget()
        main_layout.addWidget(self.tabs)

        # Create tabs
        self.tabs.addTab(self._create_shop_tab(), "Shop Metadata & Terms")
        self.tabs.addTab(self._create_printer_tab(), "Printing & Hardware")
        self.tabs.addTab(self._create_rules_tab(), "Sales, Tax & Stock Rules")
        self.tabs.addTab(self._create_backup_tab(), "Database & Backup")
        self.tabs.addTab(self._create_appearance_tab(), "Appearance")
        
        # Action buttons
        button_layout = QHBoxLayout()
        self.save_btn = QPushButton("Save All Settings")
        self.save_btn.clicked.connect(self._save_settings)
        
        self.reset_btn = QPushButton("Reset to Defaults")
        self.reset_btn.clicked.connect(self._reset_to_defaults)
        
        button_layout.addStretch()
        button_layout.addWidget(self.save_btn)
        button_layout.addWidget(self.reset_btn)
        main_layout.addLayout(button_layout)

    def _create_appearance_tab(self):
        """Creates the 'Appearance' tab for theme settings."""
        widget = QWidget()
        layout = QFormLayout(widget)

        self.theme_combo = QComboBox()
        self.theme_combo.addItems(["Dark Theme", "Light Theme"])
        self.theme_combo.currentTextChanged.connect(self._on_theme_changed)

        layout.addRow("Application Theme:", self.theme_combo)
        
        return widget

    def _on_theme_changed(self, theme_name: str) -> None:
        """Apply and persist the selected application theme immediately."""
        normalized = theme_name.strip().lower().replace(" theme", "")
        if normalized not in {"light", "dark"}:
            normalized = "dark"

        manager_name = f"{normalized.title()} Theme"
        app = QApplication.instance()
        if app is not None:
            apply_theme(app, normalized)

        QSettings("SuperPOS", "SuperPOS").setValue("theme", normalized)
        save_theme_preference(manager_name)

    def _create_shop_tab(self):
        """Creates the 'Shop Metadata' tab."""
        widget = QWidget()
        layout = QFormLayout(widget)
        layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.shop_name_input = QLineEdit()
        self.branch_name_input = QLineEdit()
        self.phone_numbers_input = QLineEdit()
        self.address_input = QLineEdit()
        self.receipt_header_input = QTextEdit()
        self.receipt_header_input.setFixedHeight(80)
        self.receipt_footer_input = QTextEdit()
        self.receipt_footer_input.setFixedHeight(80)

        layout.addRow("Business Name:", self.shop_name_input)
        layout.addRow("Branch / Location:", self.branch_name_input)
        layout.addRow("Contact Phone Numbers:", self.phone_numbers_input)
        layout.addRow("Shop Address:", self.address_input)
        layout.addRow("Receipt Header Note:", self.receipt_header_input)
        layout.addRow("Custom Receipt Footer:", self.receipt_footer_input)
        
        return widget

    def _get_active_printer_names(self):
        """Return only printers that are currently online/ready for use."""
        active = []
        try:
            for printer_info in QPrinterInfo.availablePrinters():
                name = (printer_info.printerName() or "").strip()
                if not name:
                    continue
                state_value = getattr(printer_info, "state", None)
                if callable(state_value):
                    state = state_value()
                else:
                    state = state_value
                if state is not None:
                    normalized = str(state).lower()
                    if "offline" in normalized or "error" in normalized or "not available" in normalized:
                        continue
                active.append(name)
        except Exception:
            active = [name for name in QPrinterInfo.availablePrinterNames() if name]
        return active or [name for name in QPrinterInfo.availablePrinterNames() if name]

    def _create_printer_tab(self):
        """Creates the 'Printing & Hardware' tab."""
        widget = QWidget()
        layout = QGridLayout(widget)

        printers = self._get_active_printer_names()

        # Thermal Printer Group
        thermal_group = QGroupBox("Thermal Printer Settings (for Receipts)")
        thermal_layout = QFormLayout(thermal_group)
        self.thermal_printer_combo = QComboBox()
        self.thermal_printer_combo.addItems(printers)
        self.label_printer_combo = QComboBox()
        self.label_printer_combo.addItems(printers)
        self.thermal_paper_size_combo = QComboBox()
        self.thermal_paper_size_combo.addItems(["80mm", "58mm"])
        self.thermal_paper_width_spin = QDoubleSpinBox()
        self.thermal_paper_width_spin.setRange(40.0, 120.0)
        self.thermal_paper_width_spin.setDecimals(1)
        self.thermal_paper_width_spin.setSuffix(" mm")
        self.thermal_content_width_spin = QDoubleSpinBox()
        self.thermal_content_width_spin.setRange(1.0, 120.0)
        self.thermal_content_width_spin.setDecimals(1)
        self.thermal_content_width_spin.setSuffix(" mm")
        self.thermal_left_margin_spin = QDoubleSpinBox()
        self.thermal_left_margin_spin.setRange(0.0, 50.0)
        self.thermal_left_margin_spin.setDecimals(1)
        self.thermal_left_margin_spin.setSuffix(" mm")
        self.thermal_right_margin_spin = QDoubleSpinBox()
        self.thermal_right_margin_spin.setRange(0.0, 50.0)
        self.thermal_right_margin_spin.setDecimals(1)
        self.thermal_right_margin_spin.setSuffix(" mm")
        self.thermal_font_size_spin = QDoubleSpinBox()
        self.thermal_font_size_spin.setRange(5.0, 18.0)
        self.thermal_font_size_spin.setDecimals(1)
        self.thermal_font_size_spin.setSuffix(" pt")
        thermal_layout.addRow("Select Thermal Printer:", self.thermal_printer_combo)
        thermal_layout.addRow("Select Label Printer:", self.label_printer_combo)
        thermal_layout.addRow("Paper preset:", self.thermal_paper_size_combo)
        thermal_layout.addRow("Paper width:", self.thermal_paper_width_spin)
        thermal_layout.addRow("Print/content width:", self.thermal_content_width_spin)
        thermal_layout.addRow("Left offset:", self.thermal_left_margin_spin)
        thermal_layout.addRow("Right margin:", self.thermal_right_margin_spin)
        thermal_layout.addRow("Receipt text size:", self.thermal_font_size_spin)
        
        # A5 Printer Group
        a5_group = QGroupBox("A5 Page Printer Settings (for Invoices)")
        a5_layout = QFormLayout(a5_group)
        self.a5_printer_combo = QComboBox()
        self.a5_printer_combo.addItems(printers)
        self.a5_orientation_combo = QComboBox()
        self.a5_orientation_combo.addItems(["Portrait", "Landscape"])
        a5_layout.addRow("Select Laser/Inkjet Printer:", self.a5_printer_combo)
        a5_layout.addRow("Page Orientation:", self.a5_orientation_combo)
        
        # Strategy and Peripherals Group
        strategy_group = QGroupBox("Print Strategy & Peripherals")
        strategy_layout = QFormLayout(strategy_group)
        self.print_strategy_combo = QComboBox()
        self.print_strategy_combo.addItems(["Always Thermal", "Always A5", "Ask Every Checkout"])
        self.auto_print_check = QCheckBox("Auto-print receipt after every checkout")
        self.cash_drawer_check = QCheckBox("Send 'Open Cash Drawer' signal after checkout")
        self.scanner_beep_check = QCheckBox("Play beep sound on barcode scan")
        strategy_layout.addRow("Default Print Strategy:", self.print_strategy_combo)
        strategy_layout.addRow(self.auto_print_check)
        strategy_layout.addRow(self.cash_drawer_check)
        strategy_layout.addRow(self.scanner_beep_check)

        layout.addWidget(thermal_group, 0, 0)
        layout.addWidget(a5_group, 0, 1)
        layout.addWidget(strategy_group, 1, 0, 1, 2)

        return widget

    def _create_rules_tab(self):
        """Creates the 'Sales, Tax & Stock Rules' tab."""
        widget = QWidget()
        layout = QFormLayout(widget)

        self.default_discount_spinbox = QDoubleSpinBox()
        self.default_discount_spinbox.setSuffix(" %")
        self.default_discount_spinbox.setRange(0, 100)

        self.enable_gst_check = QCheckBox("Enable Sales Tax / GST calculation on sales")
        self.gst_percent_spinbox = QDoubleSpinBox()
        self.gst_percent_spinbox.setSuffix(" %")
        self.gst_percent_spinbox.setRange(0, 100)
        
        self.low_stock_limit_spinbox = QSpinBox()
        self.low_stock_limit_spinbox.setRange(0, 999)
        self.low_stock_limit_spinbox.setSuffix(" items")

        layout.addRow("Global Default Discount:", self.default_discount_spinbox)
        layout.addRow(self.enable_gst_check)
        layout.addRow("Sales Tax / GST Percentage:", self.gst_percent_spinbox)
        layout.addRow("Global Low Stock Alert Limit (triggers at or below):", self.low_stock_limit_spinbox)
        
        return widget

    def _create_backup_tab(self):
        """Creates the 'Database & Backup' tab."""
        widget = QWidget()
        layout = QFormLayout(widget)

        path_layout = QHBoxLayout()
        self.backup_path_input = QLineEdit()
        self.backup_path_input.setReadOnly(True)
        self.backup_path_btn = QPushButton("Browse...")
        self.backup_path_btn.clicked.connect(self._select_backup_path)
        path_layout.addWidget(self.backup_path_input)
        path_layout.addWidget(self.backup_path_btn)

        self.backup_frequency_combo = QComboBox()
        self.backup_frequency_combo.addItems(["On Session Close", "Daily at Night", "Manual Only"])
        
        layout.addRow("Auto-Backup Folder Path:", path_layout)
        layout.addRow("Backup Frequency:", self.backup_frequency_combo)
        
        return widget

    def _apply_stylesheet(self):
        """Applies the Navy Blue theme stylesheet matching main application."""
        self.setFont(QFont('Segoe UI', 10))
        stylesheet = """
            SystemSettingsWindow, QDialog {
                background-color: #F8FAFC;
                color: #0F172A;
            }
            QTabWidget::pane {
                border: 2px solid #E2E8F0;
                border-top: 0px;
                background-color: #FFFFFF;
            }
            QTabBar::tab {
                background: #F1F5F9;
                border: 2px solid #E2E8F0;
                border-bottom: 0px;
                padding: 10px 20px;
                font-weight: 700;
                color: #475569;
            }
            QTabBar::tab:selected {
                background: #1E3A8A;
                color: #FFFFFF;
                border-bottom: 2px solid #1E3A8A;
            }
            QTabBar::tab:!selected {
                margin-top: 4px;
                background: #F1F5F9;
            }
            QGroupBox {
                background-color: transparent;
                border: 1px solid #E2E8F0;
                border-radius: 8px;
                margin-top: 10px;
                font-weight: 700;
                color: #0F172A;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top left;
                padding: 0 10px;
                margin-left: 10px;
            }
            QLabel {
                font-weight: 600;
                padding-top: 5px;
                color: #0F172A;
            }
            QLineEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {
                background-color: #FFFFFF;
                border: 1px solid #94A3B8;
                border-radius: 4px;
                padding: 5px;
                color: #0F172A;
                font-weight: 600;
            }
            QLineEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
                border: 2px solid #2563EB;
            }
            QPushButton {
                background-color: #1E3A8A;
                color: #FFFFFF;
                border: none;
                padding: 10px;
                border-radius: 5px;
                font-weight: 700;
            }
            QPushButton:hover {
                background-color: #2563EB;
            }
            QCheckBox {
                spacing: 10px;
                color: #0F172A;
            }
            QMessageBox {
                background-color: #F8FAFC;
            }
        """
        self.setStyleSheet(stylesheet)

    def _select_backup_path(self):
        """Opens a dialog to select a directory for backups."""
        path = QFileDialog.getExistingDirectory(self, "Select Backup Folder", self.backup_path_input.text())
        if path:
            self.backup_path_input.setText(path)
            
    def _gather_current_settings(self):
        """Gathers all settings from the UI into a dictionary."""
        return {
            "shop_name": self.shop_name_input.text(),
            "branch_name": self.branch_name_input.text(),
            "phone_numbers": self.phone_numbers_input.text(),
            "address": self.address_input.text(),
            "receipt_header": self.receipt_header_input.toPlainText(),
            "receipt_footer": self.receipt_footer_input.toPlainText(),
            "thermal_printer": self.thermal_printer_combo.currentText(),
            "label_printer": self.label_printer_combo.currentText(),
            "thermal_paper_size": self.thermal_paper_size_combo.currentText(),
            "thermal_paper_width_mm": self.thermal_paper_width_spin.value(),
            "thermal_content_width_mm": self.thermal_content_width_spin.value(),
            "thermal_left_margin_mm": self.thermal_left_margin_spin.value(),
            "thermal_right_margin_mm": self.thermal_right_margin_spin.value(),
            "thermal_font_size_pt": self.thermal_font_size_spin.value(),
            "thermal_line_height": 1.15,
            "a5_printer": self.a5_printer_combo.currentText(),
            "a5_orientation": self.a5_orientation_combo.currentText(),
            "print_strategy": self.print_strategy_combo.currentText(),
            "auto_print_receipt": self.auto_print_check.isChecked(),
            "open_cash_drawer": self.cash_drawer_check.isChecked(),
            "scanner_beep": self.scanner_beep_check.isChecked(),
            "default_discount_percent": self.default_discount_spinbox.value(),
            "enable_gst": self.enable_gst_check.isChecked(),
            "gst_percent": self.gst_percent_spinbox.value(),
            "low_stock_limit": self.low_stock_limit_spinbox.value(),
            "backup_path": self.backup_path_input.text(),
            "backup_frequency": self.backup_frequency_combo.currentText(),
            "theme": self.theme_combo.currentText(),
        }

    def _populate_ui_from_settings(self, settings):
        """Populates the UI fields from a settings dictionary."""
        self.shop_name_input.setText(settings["shop_name"])
        self.branch_name_input.setText(settings["branch_name"])
        self.phone_numbers_input.setText(settings["phone_numbers"])
        self.address_input.setText(settings["address"])
        self.receipt_header_input.setPlainText(settings["receipt_header"])
        self.receipt_footer_input.setPlainText(settings["receipt_footer"])
        self.thermal_printer_combo.setCurrentText(settings["thermal_printer"])
        self.label_printer_combo.setCurrentText(settings.get("label_printer", settings["thermal_printer"]))
        self.thermal_paper_size_combo.setCurrentText(settings["thermal_paper_size"])
        self.thermal_paper_width_spin.setValue(float(settings.get("thermal_paper_width_mm", 80.0)))
        self.thermal_content_width_spin.setValue(float(settings.get("thermal_content_width_mm", min(settings.get("thermal_paper_width_mm", 80.0), 76.0))))
        self.thermal_left_margin_spin.setValue(float(settings.get("thermal_left_margin_mm", 0.0)))
        self.thermal_right_margin_spin.setValue(float(settings.get("thermal_right_margin_mm", 0.0)))
        self.thermal_font_size_spin.setValue(float(settings.get("thermal_font_size_pt", 9.0)))
        self.a5_printer_combo.setCurrentText(settings["a5_printer"])
        self.a5_orientation_combo.setCurrentText(settings["a5_orientation"])
        self.print_strategy_combo.setCurrentText(settings["print_strategy"])
        self.auto_print_check.setChecked(settings["auto_print_receipt"])
        self.cash_drawer_check.setChecked(settings["open_cash_drawer"])
        self.scanner_beep_check.setChecked(settings["scanner_beep"])
        self.default_discount_spinbox.setValue(settings["default_discount_percent"])
        self.enable_gst_check.setChecked(settings["enable_gst"])
        self.gst_percent_spinbox.setValue(settings["gst_percent"])
        self.low_stock_limit_spinbox.setValue(settings["low_stock_limit"])
        self.backup_path_input.setText(settings["backup_path"])
        self.backup_frequency_combo.setCurrentText(settings["backup_frequency"])
        self.theme_combo.setCurrentText(settings.get("theme", "Dark Theme"))

    def _load_settings(self):
        """Loads settings from config.json or uses defaults."""
        try:
            if self.CONFIG_FILE.exists():
                with open(self.CONFIG_FILE, 'r', encoding='utf-8') as f:
                    settings = json.load(f)
                    # Ensure all keys from default are present
                    for key, value in self.DEFAULT_SETTINGS.items():
                        settings.setdefault(key, value)
            else:
                settings = self.DEFAULT_SETTINGS
                # Create the backup directory if it doesn't exist
                Path(settings["backup_path"]).mkdir(parents=True, exist_ok=True)
            
            self._populate_ui_from_settings(settings)
        except (json.JSONDecodeError, IOError) as e:
            QMessageBox.warning(self, "Load Error", f"Could not load settings file: {e}. Loading default settings.")
            self._populate_ui_from_settings(self.DEFAULT_SETTINGS)

    def _save_settings(self):
        """Saves the current settings to config.json."""
        current_settings = self._gather_current_settings()
        try:
            with open(self.CONFIG_FILE, 'w', encoding='utf-8') as f:
                json.dump(current_settings, f, indent=4)
            QMessageBox.information(self, "Success", "All settings have been saved successfully.")
            self.settings_saved.emit()
        except IOError as e:
            QMessageBox.critical(self, "Save Error", f"Could not save settings file: {e}")

    def _reset_to_defaults(self):
        """Resets the UI to the default settings after confirmation."""
        reply = QMessageBox.question(self, "Confirm Reset", 
                                     "Are you sure you want to reset all settings to their default values?",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                     QMessageBox.StandardButton.No)
        
        if reply == QMessageBox.StandardButton.Yes:
            self._populate_ui_from_settings(self.DEFAULT_SETTINGS)
            QMessageBox.information(self, "Reset", "Settings have been reset. Click 'Save All Settings' to make it permanent.")


if __name__ == '__main__':
    app = QApplication(sys.argv)
    main_window = SystemSettingsWindow()
    main_window.show()
    sys.exit(app.exec())
