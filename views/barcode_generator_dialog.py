# -*- coding: utf-8 -*-
"""
Custom Barcode Generator Dialog

Date: July 21, 2026

This module provides a specialized dialog for generating, customizing, and printing
product barcodes with a live preview, following a professional POS aesthetic.

CRITICAL: This module requires the 'python-barcode' and 'Pillow' libraries.
Install them using pip:
pip install python-barcode Pillow
"""

import sys
import os
import sqlite3
import io
import random
import re

# Barcode rendering is optional. The dialog should still work for manual entry and
# barcode assignment even when the library is missing.
try:
    import barcode
    from barcode.writer import ImageWriter  # type: ignore
    BARCODE_BACKEND_AVAILABLE = True
except ImportError:
    barcode = None  # type: ignore[assignment]
    ImageWriter = None  # type: ignore[assignment]
    BARCODE_BACKEND_AVAILABLE = False

BARCODE_BACKEND_MESSAGE = (
    "Barcode image rendering is unavailable because 'python-barcode' or 'Pillow' is not installed. "
    "Install them with: pip install python-barcode Pillow"
)

from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QVBoxLayout, QLineEdit, QComboBox,
    QTableWidget, QTableWidgetItem, QAbstractItemView, QHeaderView, QFrame, QGroupBox,
    QLabel, QSpinBox, QDoubleSpinBox, QCheckBox, QPushButton, QWidget,
    QMessageBox, QGraphicsView, QGraphicsScene, QGraphicsPixmapItem, QFormLayout,
    QScrollArea, QSizePolicy
)
from PySide6.QtGui import QBrush, QFont, QPainter, QColor, QPixmap, QImage, QPen
from PySide6.QtCore import Qt, Signal, QRect, QRectF, QSettings
from PySide6.QtPrintSupport import QPrinter, QPrintDialog

from utils.hardware_manager import HardwareManager
from utils.db_path_resolver import get_resource_path
from db_helper import DB_PATH
from database.db_manager import get_shop_metadata

# --- Constants ---
DB_NAME = DB_PATH
BACKGROUND_COLOR = "#F8FAFC"
PANEL_COLOR = "#FFFFFF"
BORDER_COLOR = "#E2E8F0"
TEXT_COLOR = "#1E293B"
FONT_FAMILY = "Segoe UI"

class StickerPreviewWidget(QLabel):
    """Pixmap-backed sticker preview that is isolated inside a QLabel."""
    def __init__(self, parent=None):
        super().__init__(parent)
        shop_name = str(get_shop_metadata().get("shop_name") or "Business Name")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(f"background-color: {PANEL_COLOR}; border: 2px solid {BORDER_COLOR}; border-radius: 8px;")
        self.setMinimumSize(1, 1)
        self.setMaximumSize(350, 220)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)

        # Default properties
        self.properties = {
            'brand_text': shop_name,
            'product_name': "Select a Product",
            'barcode_data': "",
            'price': 0.0,
            'code_word': "",
            'show_price': True,
            'brand_font_size': 10,
            'barcode_font_size': 9,
            'product_font_size': 10,
            'price_font_size': 12,
            'barcode_width': 180,
            'barcode_height': 25,
            'label_width_mm': 30,
            'label_height_mm': 19,
        }
        self.barcode_backend_available = BARCODE_BACKEND_AVAILABLE

    @staticmethod
    def _safe_font(family: str, size: object, weight: int | None = None):
        """Create a Qt font with a sane minimum size so invalid values do not trigger warnings."""
        try:
            font_size = int(float(size))
        except (TypeError, ValueError):
            font_size = 10
        font_size = max(1, font_size)
        if weight is None:
            return QFont(family, font_size)
        return QFont(family, font_size, weight)

    def update_property(self, key, value):
        """Update a sticker property and trigger a redraw."""
        if key.endswith('_font_size'):
            try:
                value = int(float(value))
            except (TypeError, ValueError):
                value = 10
            value = max(1, value)
        self.properties[key] = value
        self.redraw_sticker()

    def get_scene_as_pixmap(self):
        """Create a fresh print-sized pixmap without using the widget painter."""
        width, height = 400, 200
        pixmap = QPixmap(width, height)
        pixmap.fill(Qt.GlobalColor.white)

        painter = QPainter(pixmap)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

            # Build barcode image using HardwareManager helper so it matches printed output
            hw = HardwareManager()
            barcode_w = int(self.properties.get('barcode_width', 180))
            barcode_h = int(self.properties.get('barcode_height', 50))
            try:
                barcode_img = hw._build_code128_image(self.properties.get('barcode_data', ''), min(barcode_w, width - 80), min(barcode_h, height - 58))
            except Exception:
                import traceback
                traceback.print_exc()
                barcode_img = None

            hw.draw_sticker_label(
                painter,
                QRectF(0, 0, width, height),
                barcode_img,
                self.properties.get('product_name', ''),
                float(self.properties.get('price', 0.0)),
                show_price=self.properties.get('show_price', True),
                code_word=str(self.properties.get('code_word', '') or ''),
                brand_text=self.properties.get('brand_text', ''),
                brand_font_size=self.properties.get('brand_font_size'),
                product_font_size=self.properties.get('product_font_size'),
                barcode_font_size=self.properties.get('barcode_font_size'),
                price_font_size=self.properties.get('price_font_size'),
            )
        finally:
            painter.end()
        return pixmap

    def redraw_sticker(self):
        """Draw the sticker on an image and display that image in this QLabel."""
        hw = HardwareManager()
        scale = 10
        canvas_w = max(1, int(float(self.properties.get('label_width_mm', 30)) * scale))
        canvas_h = max(1, int(float(self.properties.get('label_height_mm', 19)) * scale))
        stage = QPixmap(canvas_w, canvas_h)
        stage.fill(Qt.GlobalColor.transparent)
        painter = QPainter(stage)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            painter.setBrush(QBrush(QColor("#ffffff")))
            painter.setPen(QPen(QColor("#cbd5e1"), 1))
            painter.drawRoundedRect(2, 2, canvas_w - 4, canvas_h - 4, 8, 8)

            try:
                barcode_img = None
                if self.barcode_backend_available and barcode is not None and ImageWriter is not None and self.properties.get('barcode_data'):
                    barcode_w = int(self.properties.get('barcode_width', 180))
                    barcode_h = int(self.properties.get('barcode_height', 25))
                    barcode_img = hw._build_code128_image(self.properties.get('barcode_data', ''), min(barcode_w, canvas_w - 70), min(barcode_h, 48))
            except Exception:
                import traceback
                traceback.print_exc()
                barcode_img = None

            painter.setPen(Qt.GlobalColor.black)
            painter.setFont(QFont("Arial", int(self.properties.get('brand_font_size', 10)), QFont.Weight.Bold))
            painter.drawText(QRectF(4, 4, canvas_w - 8, canvas_h * 0.20), Qt.AlignmentFlag.AlignCenter, str(self.properties.get('brand_text', '')).upper())

            painter.setFont(QFont("Arial", int(self.properties.get('product_font_size', 12)), QFont.Weight.Bold))
            product_name = str(self.properties.get('product_name', '') or 'Enter Product...')
            painter.drawText(QRectF(4, canvas_h * 0.22, canvas_w - 8, canvas_h * 0.25), Qt.AlignmentFlag.AlignCenter, product_name)

            if barcode_img is not None:
                barcode_pixmap = QPixmap.fromImage(barcode_img) if isinstance(barcode_img, QImage) else barcode_img
                painter.drawPixmap(QRectF(canvas_w * 0.1, canvas_h * 0.48, canvas_w * 0.8, canvas_h * 0.26).toRect(), barcode_pixmap)
            else:
                painter.setFont(QFont("Arial", 9))
                painter.drawText(QRectF(4, canvas_h * 0.48, canvas_w - 8, canvas_h * 0.26), Qt.AlignmentFlag.AlignCenter, str(self.properties.get('barcode_data', '')))

            if self.properties.get('show_price', True):
                price_text = f"Rs. {float(self.properties.get('price', 0.0)):,.2f}"
                code_word = str(self.properties.get('code_word', '') or '')
                if code_word:
                    price_text += f" ({code_word})"
                painter.setFont(QFont("Arial", int(self.properties.get('price_font_size', 14)), QFont.Weight.Bold))
                painter.drawText(QRectF(4, canvas_h * 0.75, canvas_w - 8, canvas_h * 0.22), Qt.AlignmentFlag.AlignCenter, price_text)
        finally:
            painter.end()

        preview_pixmap = stage.scaled(
            self.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.setPixmap(preview_pixmap)

    def resizeEvent(self, event):
        """Regenerate the QLabel pixmap when the preview area changes size."""
        super().resizeEvent(event)
        self.redraw_sticker()

class BarcodeGeneratorDialog(QDialog):
    """
    Main dialog for barcode generation and management.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.current_product_id = None
        self.current_product_category = None
        self.setWindowTitle(f"Custom Barcode Generator - {get_shop_metadata().get('shop_name') or 'Business Name'}")
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowMinMaxButtonsHint)
        self.setMinimumSize(480, 700)
        self.resize(1024, 700)
        self.db_connection = self._connect_to_db()
        self.hw_manager = HardwareManager()
        # Use a dedicated settings group for barcode sticker configuration
        self.settings = QSettings("SuperPOS", "BarcodeStickerConfig")
        self._persistent_widget_refs = []

        self._apply_stylesheet()
        self._init_ui()
        self.showMaximized()
        self.load_barcode_settings()
        if self.db_connection:
            self._load_filters()
            self._load_products()
            self._populate_manual_category_input()
        
        self._clear_and_enable_manual_mode()

    def _connect_to_db(self):
        """Establish connection to the SQLite database."""
        try:
            if not os.path.exists(DB_NAME):
                QMessageBox.critical(self, "Database Not Found",
                                     f"The database file '{DB_NAME}' was not found. "
                                     f"Please ensure it is in the correct directory.")
                return None
            
            connection = sqlite3.connect(DB_NAME)
            connection.row_factory = sqlite3.Row
            return connection
        
        except sqlite3.Error as e:
            QMessageBox.critical(self, "Database Connection Error",
                                 f"Could not connect to the database '{DB_NAME}'.\nError: {e}")
            return None

    def _apply_stylesheet(self):
        """Apply the light modern theme stylesheet to the dialog."""
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {BACKGROUND_COLOR};
                color: {TEXT_COLOR};
                font-family: '{FONT_FAMILY}';
            }}
            QFrame {{
                background-color: {PANEL_COLOR};
                border: 1px solid {BORDER_COLOR};
                border-radius: 8px;
            }}
            QLabel {{
                color: {TEXT_COLOR};
                font-size: 11pt;
                border: none;
                background-color: transparent;
            }}
            QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
                background-color: #FFFFFF;
                color: {TEXT_COLOR};
                border: 1px solid {BORDER_COLOR};
                border-radius: 6px;
                padding: 8px;
                font-size: 10pt;
            }}
            QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
                border: 2px solid #2563EB;
            }}
            QComboBox::drop-down {{ border: none; }}
            QTableWidget {{
                background-color: {PANEL_COLOR};
                color: {TEXT_COLOR};
                border: 1px solid {BORDER_COLOR};
                gridline-color: #94A3B8;
                font-size: 10pt;
            }}
            QHeaderView::section {{
                background-color: #1E3A8A;
                color: #FFFFFF;
                padding: 12px;
                border: none;
                font-size: 10pt;
                font-weight: bold;
                height: 35px;
            }}
            QPushButton {{
                background-color: #2563EB;
                color: #FFFFFF;
                font-weight: bold;
                border-radius: 5px;
                padding: 8px 15px;
                font-size: 11pt;
            }}
            QPushButton:hover {{ background-color: #1D4ED8; }}
            QPushButton:pressed {{ background-color: #1E40AF; }}
            QCheckBox {{ font-size: 10pt; }}
            QGroupBox {{
                font-size: 11pt;
                font-weight: bold;
                color: {TEXT_COLOR};
                margin-top: 15px;
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                subcontrol-position: top left;
                padding: 0 5px;
            }}
            QCheckBox::indicator {{ width: 15px; height: 15px; }}
        """)

    def _init_ui(self):
        """Initialize the main UI layout and widgets."""
        main_layout = QHBoxLayout(self)
        main_layout.setContentsMargins(12, 12, 12, 12)
        main_layout.setSpacing(10)

        left_panel = self._create_left_panel()
        left_panel.setMinimumWidth(400)

        right_panel = self._create_right_panel()
        right_panel.setMinimumWidth(300)
        right_panel.setMaximumWidth(350)

        middle_panel = self._create_middle_panel()
        middle_panel.setMinimumWidth(380)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setWidget(middle_panel)

        main_layout.addWidget(left_panel, 2)
        main_layout.addWidget(scroll, 2)
        main_layout.addWidget(right_panel, 1)
        main_layout.setStretch(0, 2)
        main_layout.setStretch(1, 2)
        main_layout.setStretch(2, 1)

    def _create_left_panel(self):
        """Create the left panel containing search, filters, and product table."""
        panel = QFrame()
        layout = QVBoxLayout(panel)
        layout.setSpacing(10)

        filter_layout = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search By Barcode or Product Name...")
        self.search_input.textChanged.connect(self._load_products)
        filter_layout.addWidget(self.search_input)

        self.category_filter = QComboBox()
        self.category_filter.currentIndexChanged.connect(self._load_products)
        filter_layout.addWidget(self.category_filter)
        
        layout.addLayout(filter_layout)

        self.product_table = QTableWidget()
        self.product_table.setColumnCount(4)
        self.product_table.setHorizontalHeaderLabels(["Product Name", "Barcode", "Category", "Retail Price"])
        self.product_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.product_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.product_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.product_table.setShowGrid(True)
        self.product_table.verticalHeader().setVisible(False)
        self.product_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.product_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.product_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.product_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.product_table.itemSelectionChanged.connect(self._on_product_selected)
        layout.addWidget(self.product_table)

        return panel

    def _create_right_panel(self):
        """Create the dedicated right panel for the live sticker preview."""
        panel = QFrame()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        preview_label = QLabel("Live Sticker Preview")
        preview_label.setFont(QFont(FONT_FAMILY, 14, QFont.Weight.Bold))
        preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(preview_label)

        self.sticker_preview = StickerPreviewWidget()
        self.sticker_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sticker_preview.setMinimumHeight(220)
        self.sticker_preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        preview_center_layout = QHBoxLayout()
        preview_center_layout.addStretch()
        preview_center_layout.addWidget(self.sticker_preview)
        preview_center_layout.addStretch()
        layout.addLayout(preview_center_layout, 1)

        return panel

    def _create_middle_panel(self):
        """Create the scrollable middle panel for product and sticker controls."""
        panel = QFrame()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        # --- Manual/Details Section ---
        self.clear_button = QPushButton("Clear Form / New Product Entry")
        self.clear_button.clicked.connect(self._clear_and_enable_manual_mode)
        layout.addWidget(self.clear_button)

        details_group = QGroupBox("Product Details")
        details_group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        details_layout = QFormLayout(details_group)
        details_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        details_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.manual_product_name_input = QLineEdit()
        self.manual_product_name_input.setMinimumHeight(32)
        self.manual_product_name_input.textChanged.connect(
            lambda text: self.sticker_preview.update_property('product_name', text or "Product Name")
        )
        self.manual_category_input = QComboBox(); self.manual_category_input.setEditable(True)
        self.manual_category_input.setMinimumHeight(32)
        details_layout.addRow("Product Name:", self.manual_product_name_input)
        details_layout.addRow("Category:", self.manual_category_input)

        buy_price_widget, self.buy_price_spinbox = self._create_spinbox("Buy Price:", 0, 100000, is_double=True)
        retail_price_widget, self.retail_price_spinbox = self._create_spinbox("Retail Price:", 0, 100000, is_double=True)
        self.retail_price_spinbox.valueChanged.connect(lambda val: self.sticker_preview.update_property('price', val))
        details_layout.addRow(buy_price_widget, retail_price_widget)
        layout.addWidget(details_group)

        # --- Sticker Style Section ---
        style_group = QGroupBox("Sticker Style")
        style_group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        style_layout = QFormLayout(style_group)
        style_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        style_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        style_layout.setContentsMargins(10, 20, 10, 10)
        style_layout.setVerticalSpacing(8)

        self.price_print_checkbox = QCheckBox("Show Price on Sticker")
        self.price_print_checkbox.setChecked(True)
        self.price_print_checkbox.stateChanged.connect(
            lambda state: self._update_show_price(state == Qt.CheckState.Checked)
        )
        style_layout.addRow(self.price_print_checkbox)

        self.size_preset_combo = QComboBox()
        self.size_preset_combo.addItem("30mm x 19mm (Super Small - Default)", (30, 19))
        self.size_preset_combo.addItem("38mm x 25mm (Standard Book Price Tag)", (38, 25))
        self.size_preset_combo.addItem("40mm x 30mm (Medium Retail Tag)", (40, 30))
        self.size_preset_combo.addItem("50mm x 25mm (Jewelry / Barcode Tag)", (50, 25))
        self.size_preset_combo.addItem("50mm x 30mm (General Retail Tag)", (50, 30))
        self.size_preset_combo.addItem("Custom Size", (None, None))
        self.size_preset_combo.currentIndexChanged.connect(self._on_size_preset_changed)
        style_layout.addRow("Sticker Size Preset:", self.size_preset_combo)

        custom_size_widget = QWidget(self)
        custom_size_layout = QFormLayout(custom_size_widget)
        custom_size_layout.setContentsMargins(0, 0, 0, 0)
        custom_size_widget.setObjectName("custom_size_widget")
        self.width_mm_spinbox = QSpinBox()
        self.width_mm_spinbox.setRange(10, 120)
        self.width_mm_spinbox.setValue(30)
        self.width_mm_spinbox.valueChanged.connect(lambda val: self._update_label_size(val, self.height_mm_spinbox.value()))
        self.height_mm_spinbox = QSpinBox()
        self.height_mm_spinbox.setRange(10, 120)
        self.height_mm_spinbox.setValue(19)
        self.height_mm_spinbox.valueChanged.connect(lambda val: self._update_label_size(self.width_mm_spinbox.value(), val))
        custom_size_layout.addRow("Width mm:", self.width_mm_spinbox)
        custom_size_layout.addRow("Height mm:", self.height_mm_spinbox)
        style_layout.addRow("Custom Size:", custom_size_widget)

        self.txt_code_word = QLineEdit()
        self.txt_code_word.setMinimumHeight(32)
        self.txt_code_word.setObjectName("txt_code_word")
        self.txt_code_word.setPlaceholderText("e.g. ABC, X-12, or Secret Cost Code")
        self.txt_code_word.textChanged.connect(
            lambda text: self.sticker_preview.update_property('code_word', text.strip())
        )
        style_layout.addRow("Code Word / Secret Code:", self.txt_code_word)

        brand_font_widget, brand_font_spinbox = self._create_spinbox("Brand Font:", 6, 30, self.sticker_preview.properties['brand_font_size'])
        product_font_widget, product_font_spinbox = self._create_spinbox("Product Font:", 6, 30, self.sticker_preview.properties['product_font_size'])
        self.spin_brand_font = brand_font_spinbox
        self.spin_product_font = product_font_spinbox
        brand_font_spinbox.valueChanged.connect(lambda val: self.sticker_preview.update_property('brand_font_size', val))
        brand_font_spinbox.valueChanged.connect(lambda _: self.save_barcode_settings())
        product_font_spinbox.valueChanged.connect(lambda val: self.sticker_preview.update_property('product_font_size', val))
        product_font_spinbox.valueChanged.connect(lambda _: self.save_barcode_settings())
        style_layout.addRow(brand_font_widget, product_font_widget)

        barcode_font_widget, barcode_font_spinbox = self._create_spinbox("Barcode Font:", 6, 30, self.sticker_preview.properties['barcode_font_size'])
        price_font_widget, price_font_spinbox = self._create_spinbox("Price Font:", 6, 30, self.sticker_preview.properties['price_font_size'])
        self.spin_barcode_font = barcode_font_spinbox
        self.spin_price_font = price_font_spinbox
        barcode_font_spinbox.valueChanged.connect(lambda val: self.sticker_preview.update_property('barcode_font_size', val))
        barcode_font_spinbox.valueChanged.connect(lambda _: self.save_barcode_settings())
        price_font_spinbox.valueChanged.connect(lambda val: self.sticker_preview.update_property('price_font_size', val))
        price_font_spinbox.valueChanged.connect(lambda _: self.save_barcode_settings())
        style_layout.addRow(barcode_font_widget, price_font_widget)

        barcode_width_widget, barcode_width_spinbox = self._create_spinbox("Barcode Width:", 50, 400, self.sticker_preview.properties['barcode_width'])
        barcode_height_widget, barcode_height_spinbox = self._create_spinbox("Barcode Height:", 20, 200, self.sticker_preview.properties['barcode_height'])
        self.spin_barcode_width = barcode_width_spinbox
        self.spin_barcode_height = barcode_height_spinbox
        barcode_width_spinbox.valueChanged.connect(lambda val: self._update_barcode_dimension('barcode_width', val))
        barcode_width_spinbox.valueChanged.connect(lambda _: self.save_barcode_settings())
        barcode_height_spinbox.valueChanged.connect(lambda val: self._update_barcode_dimension('barcode_height', val))
        barcode_height_spinbox.valueChanged.connect(lambda _: self.save_barcode_settings())
        style_layout.addRow(barcode_width_widget, barcode_height_widget)

        layout.addWidget(style_group)

        layout.addStretch()

        # --- Action Buttons ---
        action_layout = QHBoxLayout()
        action_layout.setContentsMargins(0, 0, 0, 12)
        action_layout.setSpacing(10)
        action_layout.addWidget(QLabel("Print Copies:"))
        self.copies_spinbox = QSpinBox()
        self.copies_spinbox.setRange(1, 100)
        self.copies_spinbox.setValue(1)
        action_layout.addWidget(self.copies_spinbox)
        action_layout.addStretch()

        self.generate_button = QPushButton("Generate Barcode")
        self.generate_button.clicked.connect(self._handle_generate_button_click)
        self.print_button = QPushButton("Print Sticker")
        self.print_button.clicked.connect(self._print_sticker)
        action_layout.addWidget(self.generate_button)
        action_layout.addWidget(self.print_button)
        layout.addLayout(action_layout)
        
        return panel
    
    def _create_spinbox(self, label, min_val, max_val, default_val=0, is_double=False):
        """Helper to create a labeled spinbox and return its container and the spinbox itself."""
        container = QWidget(self)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        lbl = QLabel(label)
        lbl.setStyleSheet("font-size: 9pt; border: none;")
        layout.addWidget(lbl)
        if is_double:
            spinbox = QDoubleSpinBox(container)
            spinbox.setDecimals(2)
        else:
            spinbox = QSpinBox(container)
        spinbox.setRange(min_val, max_val)
        spinbox.setValue(default_val)
        spinbox.setMinimumHeight(32)
        spinbox.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout.addWidget(spinbox)
        self._persistent_widget_refs.append(container)
        return container, spinbox

    def _update_barcode_dimension(self, key, value):
        self.sticker_preview.update_property(key, value)

    def _update_label_size(self, width_mm, height_mm):
        width_mm = max(10, int(width_mm))
        height_mm = max(10, int(height_mm))
        self.sticker_preview.update_property('label_width_mm', width_mm)
        self.sticker_preview.update_property('label_height_mm', height_mm)
        self.settings.setValue('label_width_mm', width_mm)
        self.settings.setValue('label_height_mm', height_mm)
        self._sync_size_preset_selection(width_mm, height_mm)

    def _sync_size_preset_selection(self, width_mm, height_mm):
        for index in range(self.size_preset_combo.count()):
            value = self.size_preset_combo.itemData(index)
            if isinstance(value, tuple) and len(value) == 2 and value[0] is not None and value[1] is not None:
                if int(value[0]) == int(width_mm) and int(value[1]) == int(height_mm):
                    if self.size_preset_combo.currentIndex() != index:
                        self.size_preset_combo.blockSignals(True)
                        self.size_preset_combo.setCurrentIndex(index)
                        self.size_preset_combo.blockSignals(False)
                    return
        if self.size_preset_combo.currentText() != "Custom Size":
            self.size_preset_combo.blockSignals(True)
            self.size_preset_combo.setCurrentText("Custom Size")
            self.size_preset_combo.blockSignals(False)

    def _on_size_preset_changed(self, index):
        preset = self.size_preset_combo.itemData(index)
        if not isinstance(preset, tuple) or len(preset) != 2:
            return
        width_mm, height_mm = preset
        if width_mm is None or height_mm is None:
            return
        self.width_mm_spinbox.blockSignals(True)
        self.height_mm_spinbox.blockSignals(True)
        self.width_mm_spinbox.setValue(int(width_mm))
        self.height_mm_spinbox.setValue(int(height_mm))
        self.width_mm_spinbox.blockSignals(False)
        self.height_mm_spinbox.blockSignals(False)
        self._update_label_size(int(width_mm), int(height_mm))
        self.settings.setValue('sticker_size_preset', self.size_preset_combo.currentText())

    def _update_show_price(self, show_price):
        self.sticker_preview.update_property('show_price', show_price)
        self.save_barcode_settings()

    def _safe_set_value(self, widget, value):
        try:
            if widget is not None:
                widget.setValue(value)
        except RuntimeError:
            pass

    def _safe_set_checked(self, checkbox, value):
        try:
            if checkbox is not None:
                checkbox.setChecked(value)
        except RuntimeError:
            pass

    def save_barcode_settings(self):
        try:
            # Persist the primary sticker layout and font size settings
            if hasattr(self, 'spin_brand_font'):
                self.settings.setValue('brand_font', int(self.spin_brand_font.value()))
            if hasattr(self, 'spin_product_font'):
                self.settings.setValue('product_font', int(self.spin_product_font.value()))
            if hasattr(self, 'spin_barcode_font'):
                self.settings.setValue('barcode_font', int(self.spin_barcode_font.value()))
            if hasattr(self, 'spin_price_font'):
                self.settings.setValue('price_font', int(self.spin_price_font.value()))
            if hasattr(self, 'spin_barcode_width'):
                self.settings.setValue('barcode_width', int(self.spin_barcode_width.value()))
            if hasattr(self, 'spin_barcode_height'):
                self.settings.setValue('barcode_height', int(self.spin_barcode_height.value()))
            if hasattr(self, 'width_mm_spinbox'):
                self.settings.setValue('label_width_mm', int(self.width_mm_spinbox.value()))
            if hasattr(self, 'height_mm_spinbox'):
                self.settings.setValue('label_height_mm', int(self.height_mm_spinbox.value()))
            if hasattr(self, 'size_preset_combo'):
                self.settings.setValue('sticker_size_preset', self.size_preset_combo.currentText())
            if hasattr(self, 'price_print_checkbox'):
                self.settings.setValue('show_price', bool(self.price_print_checkbox.isChecked()))
        except RuntimeError:
            pass

    def load_barcode_settings(self):
        if not hasattr(self, 'spin_brand_font'):
            return

        # Temporarily block signals so initial population does not trigger autosave
        widgets_to_block = [
            self.spin_brand_font,
            self.spin_product_font,
            self.spin_barcode_font,
            self.spin_price_font,
            self.spin_barcode_width,
            self.spin_barcode_height,
            self.width_mm_spinbox,
            self.height_mm_spinbox,
            self.size_preset_combo,
            self.price_print_checkbox,
        ]
        prev_states = {}
        for w in widgets_to_block:
            try:
                prev_states[w] = w.blockSignals(True)
            except Exception:
                prev_states[w] = None

        try:
            # Load persisted values, falling back to sensible defaults
            self._safe_set_value(self.spin_brand_font, int(self.settings.value('brand_font', 10)))
            self._safe_set_value(self.spin_product_font, int(self.settings.value('product_font', 10)))
            self._safe_set_value(self.spin_barcode_font, int(self.settings.value('barcode_font', 9)))
            self._safe_set_value(self.spin_price_font, int(self.settings.value('price_font', 12)))
            self._safe_set_value(self.spin_barcode_width, int(self.settings.value('barcode_width', 180)))
            self._safe_set_value(self.spin_barcode_height, int(self.settings.value('barcode_height', 25)))
            width_mm = int(self.settings.value('label_width_mm', 30))
            height_mm = int(self.settings.value('label_height_mm', 19))
            self._safe_set_value(self.width_mm_spinbox, width_mm)
            self._safe_set_value(self.height_mm_spinbox, height_mm)
            preset_name = str(self.settings.value('sticker_size_preset', '30mm x 19mm (Super Small - Default)'))
            preset_index = self.size_preset_combo.findText(preset_name)
            if preset_index >= 0:
                self.size_preset_combo.setCurrentIndex(preset_index)
            else:
                self._sync_size_preset_selection(width_mm, height_mm)
            show_price_val = self.settings.value('show_price', True)
            if isinstance(show_price_val, str):
                show_price_val = show_price_val.lower() in ('1', 'true', 'yes')
            self._safe_set_checked(self.price_print_checkbox, bool(show_price_val))
        finally:
            # Restore previous signal states
            for w, prev in prev_states.items():
                try:
                    if prev is not None:
                        w.blockSignals(prev)
                except Exception:
                    pass

        # Update preview properties to match loaded settings and draw once
        self.sticker_preview.update_property('brand_font_size', self.spin_brand_font.value())
        self.sticker_preview.update_property('product_font_size', self.spin_product_font.value())
        self.sticker_preview.update_property('barcode_font_size', self.spin_barcode_font.value())
        self.sticker_preview.update_property('price_font_size', self.spin_price_font.value())
        self.sticker_preview.update_property('barcode_width', self.spin_barcode_width.value())
        self.sticker_preview.update_property('barcode_height', self.spin_barcode_height.value())
        self.sticker_preview.update_property('show_price', self.price_print_checkbox.isChecked())
        # Now perform the initial redraw using the loaded preferences
        try:
            self.sticker_preview.redraw_sticker()
        except Exception:
            pass

    def _populate_manual_category_input(self):
        """Populate the manual category entry dropdown."""
        if not self.db_connection: return
        try:
            cursor = self.db_connection.cursor()
            cursor.execute("SELECT DISTINCT category FROM products WHERE TRIM(category) <> '' ORDER BY category")
            categories = [row[0] for row in cursor.fetchall()]
            base_categories = ["Stationery", "Register", "Sports", "Books"]
            for cat in reversed(base_categories):
                if cat not in categories: categories.insert(0, cat)
            self.manual_category_input.addItems(categories)
        except sqlite3.Error as e:
            QMessageBox.critical(self, "Category Load Error", f"Failed to load category data for manual entry: {e}")

    def _load_filters(self):
        """Load category data from the DB into filter dropdowns."""
        if not self.db_connection: return
        try:
            cursor = self.db_connection.cursor()
            cursor.execute("SELECT DISTINCT category FROM products WHERE TRIM(category) <> '' ORDER BY category")
            categories = [row[0] for row in cursor.fetchall()]
            self.category_filter.addItems(["All Categories"] + categories)
        except sqlite3.Error as e:
            QMessageBox.critical(self, "Filter Load Error", f"Failed to load category data: {e}")

    def _load_products(self):
        """Load products from DB into the table, applying current filters."""
        if not self.db_connection: return
        try:
            search_text = self.search_input.text().strip()
            category = self.category_filter.currentText()

            query = "SELECT id, name, barcode, category, retail_price, buy_price FROM products WHERE 1=1"
            params = []

            if search_text:
                query += " AND (name LIKE ? OR barcode LIKE ?)"
                params.extend([f"%{search_text}%", f"%{search_text}%"])
            
            if category != "All Categories":
                query += " AND category = ?"
                params.append(category)
            
            query += " ORDER BY name"

            cursor = self.db_connection.cursor()
            cursor.execute(query, tuple(params))
            products = cursor.fetchall()

            self.product_table.setRowCount(0)
            self.product_table.setRowCount(len(products))

            for row_idx, product in enumerate(products):
                item_name = QTableWidgetItem(product['name'])
                item_name.setData(Qt.ItemDataRole.UserRole, {
                    'id': product['id'],
                    'category': product['category'],
                    'buy_price': product['buy_price'] or 0.0
                })

                self.product_table.setItem(row_idx, 0, item_name)
                self.product_table.setItem(row_idx, 1, QTableWidgetItem(product['barcode']))
                self.product_table.setItem(row_idx, 2, QTableWidgetItem(product['category']))
                self.product_table.setItem(row_idx, 3, QTableWidgetItem(f"{product['retail_price'] or 0.0:.2f}"))

        except sqlite3.Error as e:
            QMessageBox.critical(self, "Load Products Error", f"Failed to load products from database: {e}")

    def _on_product_selected(self):
        """Handle product selection in the table and populate/lock the form."""
        selected_items = self.product_table.selectedItems()
        if not selected_items:
            self.current_product_id = None
            return

        row = selected_items[0].row()
        hidden_data = self.product_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        self.current_product_id = hidden_data['id']
        self.current_product_category = hidden_data['category']

        product_name = self.product_table.item(row, 0).text()
        barcode_val = self.product_table.item(row, 1).text()
        category_val = self.product_table.item(row, 2).text()
        retail_price = float(self.product_table.item(row, 3).text())
        buy_price = hidden_data['buy_price']
        
        # Update sticker preview
        self.sticker_preview.update_property('product_name', product_name)
        self.sticker_preview.update_property('barcode_data', barcode_val)
        self.sticker_preview.update_property('price', retail_price)
        self._sync_size_preset_selection(self.width_mm_spinbox.value(), self.height_mm_spinbox.value())

        # Populate and lock form fields
        self.manual_product_name_input.setText(product_name)
        self.manual_product_name_input.setReadOnly(True)
        self.manual_category_input.setCurrentText(category_val)
        self.manual_category_input.setEnabled(False)
        self.buy_price_spinbox.setValue(buy_price)
        self.buy_price_spinbox.setReadOnly(True)
        self.retail_price_spinbox.setValue(retail_price)
        self.retail_price_spinbox.setReadOnly(True)

        self.generate_button.setText("Generate New Barcode")

    def _handle_generate_button_click(self):
        """Routes the click to either create a new product or update an existing one."""
        if self.current_product_id is None:
            self._create_new_product_with_barcode()
        else:
            self._generate_and_assign_barcode()

    def _barcode_prefix_for_category(self, category: str | None) -> str:
        default_prefix = "10"
        prefix_map = {"Stationery": "STA", "Register": "REG", "Sports": "SPO", "Books": "BOK"}
        if not category or not category.strip() or category.strip().lower() == "general":
            return default_prefix
        return prefix_map.get(category.strip(), default_prefix)

    def _barcode_exists(self, barcode: str) -> bool:
        if not self.db_connection or not barcode:
            return False
        try:
            cursor = self.db_connection.cursor()
            cursor.execute("SELECT 1 FROM products WHERE barcode = ? LIMIT 1", (barcode,))
            return cursor.fetchone() is not None
        except sqlite3.Error:
            return False

    def _generate_random_barcode(self, length: int = 12) -> str:
        return ''.join(str(random.randint(0, 9)) for _ in range(length))

    def _generate_unique_barcode(self, length: int = 12, max_attempts: int = 1000) -> str:
        for _ in range(max_attempts):
            barcode_value = self._generate_random_barcode(length)
            if not self._barcode_exists(barcode_value):
                return barcode_value
        raise RuntimeError("Unable to generate a unique barcode after multiple attempts.")

    def _barcode_counter_from_last(self, barcode: str | None, prefix: str) -> int:
        if not barcode or not prefix:
            return 0
        if prefix.isdigit():
            if barcode.startswith(prefix):
                suffix = barcode[len(prefix):]
                return int(suffix) if suffix.isdigit() else 0
            return 0
        if barcode.startswith(prefix + "-"):
            try:
                return int(barcode.split('-', 1)[1])
            except (ValueError, IndexError):
                return 0
        return 0

    def _generate_and_assign_barcode(self): # For existing products
        """Generates a new barcode based on category and assigns it to the selected product."""
        if not self.current_product_id:
            QMessageBox.warning(self, "No Product Selected", "Please select a product from the table first.")
            return

        if not self.db_connection:
            QMessageBox.critical(self, "Database Error", "No database connection available.")
            return

        try:
            with self.db_connection:
                new_barcode = self._generate_unique_barcode()
                reply = QMessageBox.question(self, "Confirm Barcode Generation",
                                             f"Generate and assign new barcode '{new_barcode}' to this product?",
                                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            
                if reply == QMessageBox.StandardButton.Yes:
                    cursor = self.db_connection.cursor()
                    cursor.execute("UPDATE products SET barcode = ? WHERE id = ?", (new_barcode, self.current_product_id))
                    QMessageBox.information(self, "Success", f"Barcode '{new_barcode}' assigned successfully.")
                    self.sticker_preview.update_property('barcode_data', new_barcode)
                    self._load_products()
                    self._find_and_select_product(self.current_product_id)

        except sqlite3.Error as e:
            QMessageBox.critical(self, "Barcode Generation Error", f"An error occurred: {e}")

    def _create_new_product_with_barcode(self):
        """Validates manual input, generates a barcode, and saves a new product to the DB."""
        name = self.manual_product_name_input.text().strip()
        category = self.manual_category_input.currentText().strip()
        buy_price = self.buy_price_spinbox.value()
        retail_price = self.retail_price_spinbox.value()

        if not name or not category:
            QMessageBox.warning(self, "Input Required", "Product Name and Category are required to create a new item.")
            return

        prefix = self._barcode_prefix_for_category(category)

        if not self.db_connection:
            QMessageBox.critical(self, "Database Error", "No database connection available.")
            return

        try:
            with self.db_connection:
                new_barcode = self._generate_unique_barcode()
                self.sticker_preview.update_property('barcode_data', new_barcode)
                cursor = self.db_connection.cursor()
                cursor.execute("INSERT INTO products (name, category, barcode, buy_price, retail_price) VALUES (?, ?, ?, ?, ?)",
                               (name, category, new_barcode, buy_price, retail_price))
                new_product_id = cursor.lastrowid

                QMessageBox.information(self, "Success", f"New product '{name}' created with barcode '{new_barcode}'.")
                self._load_products()
                self._find_and_select_product(new_product_id)
        except sqlite3.IntegrityError:
            QMessageBox.critical(self, "Save Error", "A product with a similar name or barcode might already exist.")
        except sqlite3.Error as e:
            QMessageBox.critical(self, "Database Error", f"An error occurred while saving the new product: {e}")

    def _find_and_select_product(self, product_id):
        """Finds a product by ID in the table and selects its row."""
        for row in range(self.product_table.rowCount()):
            item = self.product_table.item(row, 0)
            if item and item.data(Qt.ItemDataRole.UserRole)['id'] == product_id:
                self.product_table.selectRow(row)
                break

    def _call_hw_manager(self, method_name, *args, **kwargs):
        """Safely call a HardwareManager method without crashing the dialog."""
        self.hw_manager = HardwareManager()
        method = getattr(self.hw_manager, method_name, None)
        if method is None or not callable(method):
            return False, ""

        try:
            result = method(*args, **kwargs)
            if isinstance(result, tuple):
                return result
            return (result if isinstance(result, bool) else True), ""
        except Exception as exc:
            QMessageBox.critical(self, "Printing Error", f"The printer call failed: {exc}")
            return False, ""

    def _print_sticker(self):
        """Render and send sticker(s) to the configured label/thermal printer."""
        # TEMPORARY DISABLE: Barcode sticker printing is currently under construction.
        msg = QMessageBox(self)
        msg.setWindowTitle("Under Construction")
        msg.setText(
            "This feature is currently under construction. Please contact Italo Digital for further assistance.\nPhone: 03151467009"
        )
        msg.setIcon(QMessageBox.Icon.Information)
        msg.setStandardButtons(QMessageBox.StandardButton.Ok)
        msg.exec()
        return

        # Ensure a product is selected
        if not self.current_product_id:
            QMessageBox.warning(self, "No Product Selected", "Please select a product first.")
            return

        if not getattr(self.sticker_preview, "properties", {}).get('barcode_data'):
            QMessageBox.warning(self, "No Barcode", "Cannot print a sticker without a barcode. Please select a product or generate a new barcode.")
            return

        if not getattr(self.sticker_preview, "barcode_backend_available", False):
            QMessageBox.warning(self, "Barcode Library Missing", BARCODE_BACKEND_MESSAGE)
            return

        try:
            # Validate barcode characters for printable Code128 charset (printable ASCII)
            barcode_value = str(self.sticker_preview.properties.get('barcode_data') or '').strip()
            if not barcode_value or not re.match(r'^[\x20-\x7E]+$', barcode_value):
                QMessageBox.warning(self, "Invalid Barcode", "Barcode is empty or contains invalid characters for printing.")
                return

            copies = int(self.copies_spinbox.value())
            preview_image = self.sticker_preview.pixmap()

            success, selected_printer = self._call_hw_manager(
                "print_barcode_sticker",
                barcode_value,
                self.sticker_preview.properties['product_name'],
                float(self.sticker_preview.properties['price']),
                copies=copies,
                preview_pixmap=preview_image,
                show_price=self.price_print_checkbox.isChecked(),
                code_word=self.txt_code_word.text().strip(),
                label_width_mm=float(self.sticker_preview.properties.get('label_width_mm', 30)),
                label_height_mm=float(self.sticker_preview.properties.get('label_height_mm', 19)),
                brand_font_size=self.sticker_preview.properties.get('brand_font_size'),
                product_font_size=self.sticker_preview.properties.get('product_font_size'),
                barcode_font_size=self.sticker_preview.properties.get('barcode_font_size'),
                price_font_size=self.sticker_preview.properties.get('price_font_size'),
                barcode_width=self.spin_barcode_width.value(),
                barcode_height=self.spin_barcode_height.value(),
                brand_text=self.sticker_preview.properties.get('brand_text'),
            )
            if not success:
                return

            selected_printer_name = selected_printer or self.hw_manager.settings.get("label_printer", "LABEL")
            QMessageBox.information(self, "Print Job Sent", f"{copies} sticker(s) have been sent to printer '{selected_printer_name}'.")
        except Exception as exc:
            QMessageBox.critical(self, "Printing Error", f"An error occurred while printing the sticker: {exc}")
        

    def _clear_and_enable_manual_mode(self):
        """Resets the form for manual entry of a new product."""
        self.product_table.clearSelection()
        self.current_product_id = None
        self.current_product_category = None

        self.manual_product_name_input.clear(); self.manual_product_name_input.setReadOnly(False)
        self.manual_category_input.setCurrentIndex(-1); self.manual_category_input.setEnabled(True)
        self.buy_price_spinbox.setValue(0); self.buy_price_spinbox.setReadOnly(False)
        self.retail_price_spinbox.setValue(0); self.retail_price_spinbox.setReadOnly(False)
        
        self.sticker_preview.update_property('product_name', "Enter Product Name")
        self.sticker_preview.update_property('barcode_data', "")
        self.sticker_preview.update_property('price', 0.0)
        self.sticker_preview.update_property('code_word', "")
        self.txt_code_word.clear()

        self.generate_button.setText("Save & Generate Barcode")
        self.manual_product_name_input.setFocus()

    def closeEvent(self, event):
        """Cleanly close the database connection on exit."""
        if self.db_connection:
            self.db_connection.close()
        super().closeEvent(event)

if __name__ == '__main__':
    app = QApplication(sys.argv)
    if not os.path.exists(DB_NAME):
        print(
            "The database file was not found. To create a local test database, set the environment variable SUPERPOS_CREATE_DUMMY_DB=1 and rerun."
        )
        sys.exit(1)

    dialog = BarcodeGeneratorDialog()
    dialog.show()
    sys.exit(app.exec())
