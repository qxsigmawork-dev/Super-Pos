# -*- coding: utf-8 -*-
"""
Professional Barcode Generator & Label Studio
Light Theme: White background with Blue accents.
Two-panel layout: Product selection (Left 30%) and Live Preview/Form/Settings (Right 70%).
"""

import io
import os
import random
import re
import sqlite3
from typing import Optional, Tuple

from PySide6.QtCore import QMarginsF, QRectF, QSettings, QSizeF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QPageLayout,
    QPageSize,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtPrintSupport import QPrintDialog, QPrinter, QPrinterInfo
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

# Optional barcode backend
try:
    import barcode
    from barcode.writer import ImageWriter
    BARCODE_AVAILABLE = True
except ImportError:
    barcode = None
    ImageWriter = None
    BARCODE_AVAILABLE = False

try:
    from database.db_manager import get_shop_metadata
except Exception:
    def get_shop_metadata() -> dict:
        return {"shop_name": "Business Name"}

try:
    from db_helper import DB_PATH
except Exception:
    DB_PATH = "super_pos.db"

# Standard Thermal Sticker Sizes (Width mm, Height mm)
STANDARD_STICKER_SIZES = [
    ("30 × 19 mm (Mini Tag / Small Size)", 30.0, 19.0),
    ("50 × 25 mm (Standard Barcode Tag)", 50.0, 25.0),
    ("38 × 25 mm (Standard Tag)", 38.0, 25.0),
    ("50 × 30 mm (General Tag)", 50.0, 30.0),
    ("60 × 40 mm (Price Tag / Shipping)", 60.0, 40.0),
    ("25 × 15 mm (Jewelry Tag)", 25.0, 15.0),
    ("32 × 25 mm (Small Standard)", 32.0, 25.0),
    ("40 × 30 mm (Medium Tag)", 40.0, 30.0),
    ("50 × 50 mm (Square Tag)", 50.0, 50.0),
    ("58 × 40 mm (Price Tag)", 58.0, 40.0),
    ("76 × 25 mm (Shelf Label)", 76.0, 25.0),
    ("80 × 50 mm (Shipping Tag)", 80.0, 50.0),
    ("100 × 25 mm (Wide Tag)", 100.0, 25.0),
    ("100 × 50 mm (Large Label)", 100.0, 50.0),
    ("100 × 100 mm (Square Carton)", 100.0, 100.0),
    ("100 × 150 mm (Standard 4×6 Shipping)", 100.0, 150.0),
]


def match_printer_page_size(printer_info: QPrinterInfo, width_mm: float, height_mm: float) -> QPageSize:
    """
    Matches requested sticker width and height to one of the printer driver's hardware form sizes.
    On Windows thermal label printers (e.g. LABEL, TSC, Xprinter, Gprinter), if an arbitrary
    custom page size is sent, the driver reverts to Letter (279.4mm) or A4 (297mm), causing
    11+ blank label feeds and gap sensor timeout errors.
    """
    best_ps = None
    min_diff = 999.0
    for ps in printer_info.supportedPageSizes():
        sz = ps.size(QPageSize.Unit.Millimeter)
        diff = abs(sz.width() - width_mm) + abs(sz.height() - height_mm)
        if diff < min_diff:
            min_diff = diff
            best_ps = ps
        diff_r = abs(sz.width() - height_mm) + abs(sz.height() - width_mm)
        if diff_r < min_diff:
            min_diff = diff_r
            best_ps = ps

    if best_ps and min_diff <= 2.5:
        return best_ps
    return QPageSize(QSizeF(width_mm, height_mm), QPageSize.Unit.Millimeter)


class StickerPreviewWidget(QLabel):
    """
    Renders the live sticker label simulation.
    Visually resizes dynamically based on selected sticker aspect ratio.
    """

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet("background: transparent; border: none;")

        # Compatibility dictionary for tests & configuration
        self.properties = {
            "label_width_mm": 30,
            "label_height_mm": 19,
            "shop_name": "SUPERPOS",
            "product_name": "Sample Product Title",
            "price": "250.00",
            "secret_code": "",
            "barcode": "890123456789",
            "barcode_width": 180,
            "barcode_height": 35,
            "shop_font_size": 9,
            "product_font_size": 10,
            "price_font_size": 12,
            "secret_font_size": 8,
            "show_secret": False,
        }

        # Elevated drop shadow on preview sticker
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(16)
        shadow.setOffset(0, 3)
        shadow.setColor(QColor(0, 0, 0, 45))
        self.setGraphicsEffect(shadow)

        self.redraw_sticker()

    def update_property(self, key: str, value: object) -> None:
        """Update property and refresh canvas."""
        self.properties[key] = value
        self.redraw_sticker()

    def set_label_size(self, width_mm: float, height_mm: float) -> None:
        """Updates label dimensions and recalculates visual preview box size."""
        self.properties["label_width_mm"] = width_mm
        self.properties["label_height_mm"] = height_mm

        # Calculate visual display size fitting inside a 360 x 220 container
        max_w, max_h = 360, 220
        aspect = width_mm / max(1.0, height_mm)

        if aspect >= (max_w / max_h):
            target_w = max_w
            target_h = int(target_w / aspect)
        else:
            target_h = max_h
            target_w = int(target_h * aspect)

        # Enforce minimum display limits
        target_w = max(140, min(max_w, target_w))
        target_h = max(90, min(max_h, target_h))

        self.setFixedSize(target_w, target_h)
        self.redraw_sticker()

    def update_data(
        self,
        shop_name: str,
        product_name: str,
        price: str,
        secret_code: str,
        barcode_val: str,
        barcode_w: int,
        barcode_h: int,
        shop_font: int,
        prod_font: int,
        price_font: int,
        secret_font: int,
        show_secret: bool,
    ) -> None:
        """Update all live data and adjustment settings."""
        self.properties["shop_name"] = shop_name.strip() or "SUPERPOS"
        self.properties["product_name"] = product_name.strip() or "Product Name"
        self.properties["price"] = price.strip() or "0.00"
        self.properties["secret_code"] = secret_code.strip()
        self.properties["barcode"] = barcode_val.strip() or "00000000"
        self.properties["barcode_width"] = barcode_w
        self.properties["barcode_height"] = barcode_h
        self.properties["shop_font_size"] = shop_font
        self.properties["product_font_size"] = prod_font
        self.properties["price_font_size"] = price_font
        self.properties["secret_font_size"] = secret_font
        self.properties["show_secret"] = show_secret
        self.redraw_sticker()

    def redraw_sticker(self) -> None:
        """Renders the physical sticker onto a pixmap matching current widget size."""
        w = max(140, self.width())
        h = max(90, self.height())

        pixmap = QPixmap(w, h)
        pixmap.fill(Qt.GlobalColor.white)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        # Draw sticker content using universal rendering method
        self.render_sticker_content(painter, QRectF(0, 0, w, h), is_print=False)
        painter.end()

        self.setPixmap(pixmap)

    def render_sticker_content(self, painter: QPainter, rect: QRectF, is_print: bool = False) -> None:
        """
        Universal sticker rendering routine used for BOTH Live Preview and Physical Printing.
        Ensures 100% WYSIWYG fidelity between on-screen preview and printed labels.
        Content is strictly centered and bounded to avoid any physical page overflow.
        """
        w = max(1.0, rect.width())
        h = max(1.0, rect.height())
        ox = rect.x()
        oy = rect.y()

        # Hard-clip painter strictly within the target rectangle to prevent 1-pixel overflows
        painter.setClipRect(rect)
        painter.setClipping(True)

        # Reference scale is the on-screen preview widget dimensions
        ref_w = float(max(140, self.width()))
        ref_h = float(max(90, self.height()))

        # Compute isotropic scale based on BOTH width and height so content never bleeds
        scale_x = w / ref_w
        scale_y = h / ref_h
        scale = min(scale_x, scale_y) if is_print else 1.0

        # Background & border for on-screen preview simulation
        if not is_print:
            painter.setBrush(QBrush(QColor("#FFFFFF")))
            painter.setPen(QPen(QColor("#CBD5E1"), 1.5))
            painter.drawRoundedRect(QRectF(ox + 1, oy + 1, w - 2, h - 2), 6, 6)

        # Retrieve sticker properties
        shop_text = str(self.properties.get("shop_name", "SUPERPOS")).strip().upper()
        prod_text = str(self.properties.get("product_name", "Product Name")).strip()
        bc_data = str(self.properties.get("barcode", "00000000")).strip()
        price_val = str(self.properties.get("price", "0.00")).strip()
        secret_code = str(self.properties.get("secret_code", "")).strip()
        show_secret = bool(self.properties.get("show_secret", False))

        # Raw user adjustment settings
        shop_pt = int(self.properties.get("shop_font_size", 9))
        prod_pt = int(self.properties.get("product_font_size", 10))
        price_pt = int(self.properties.get("price_font_size", 12))
        secret_pt = int(self.properties.get("secret_font_size", 8))
        barcode_w_req = float(self.properties.get("barcode_width", 180))
        barcode_h_req = float(self.properties.get("barcode_height", 35))

        # Format price string
        try:
            cleaned = float(price_val.replace("Rs.", "").replace("PKR", "").replace(",", "").strip())
            price_display = f"Rs. {cleaned:,.2f}"
        except Exception:
            price_display = f"Rs. {price_val}" if not price_val.startswith("Rs.") else price_val

        # Reference pixel sizes for fonts (1pt ~ 1.33px)
        shop_px = max(6, int(shop_pt * 1.33))
        prod_px = max(7, int(prod_pt * 1.33))
        price_px = max(8, int(price_pt * 1.33))
        secret_px = max(5, int(secret_pt * 1.33))
        sku_px = max(6, int(8 * 1.33))

        # Block heights at reference scale
        h_shop = shop_px * 1.45
        h_prod = prod_px * 1.5
        h_sku = sku_px * 1.35
        h_price = price_px * 1.45

        # Barcode dimensions at reference scale, bounded so it fits comfortably
        bc_w = min(ref_w * 0.88, max(40.0, barcode_w_req))
        bc_h = min(ref_h * 0.38, max(14.0, barcode_h_req))

        # Auto-fit constraint: Ensure total content height strictly respects vertical page height
        total_blocks_h = (h_shop + h_prod + bc_h + h_sku + h_price) * scale
        max_allowed_h = h * 0.90
        if total_blocks_h > max_allowed_h and total_blocks_h > 0:
            fit_ratio = max_allowed_h / total_blocks_h
            h_shop *= fit_ratio
            h_prod *= fit_ratio
            bc_h *= fit_ratio
            h_sku *= fit_ratio
            h_price *= fit_ratio
            shop_px = max(5, int(shop_px * fit_ratio))
            prod_px = max(6, int(prod_px * fit_ratio))
            sku_px = max(5, int(sku_px * fit_ratio))
            price_px = max(7, int(price_px * fit_ratio))
            total_blocks_h = (h_shop + h_prod + bc_h + h_sku + h_price) * scale

        # Calculate margins for perfect vertical centering with zero overflow risk
        rem_space = max(0.0, h - total_blocks_h)
        top_margin = max(1.0, rem_space * 0.15)
        gap = max(0.5, (rem_space - (top_margin * 2.0)) / 4.0)

        # 1. Shop Name
        cur_y = oy + top_margin
        rect_shop = QRectF(ox, cur_y, w, h_shop * scale)
        painter.setPen(QColor("#000000") if is_print else QColor("#0F172A"))
        f_shop = QFont("Segoe UI")
        f_shop.setPixelSize(max(5, int(shop_px * scale)))
        f_shop.setBold(True)
        painter.setFont(f_shop)
        painter.drawText(rect_shop, Qt.AlignmentFlag.AlignCenter, shop_text)

        # 2. Product Name
        cur_y += (h_shop * scale) + gap
        rect_prod = QRectF(ox + (4 * scale), cur_y, w - (8 * scale), h_prod * scale)
        painter.setPen(QColor("#000000") if is_print else QColor("#1E293B"))
        f_prod = QFont("Segoe UI")
        f_prod.setPixelSize(max(6, int(prod_px * scale)))
        f_prod.setBold(True)
        painter.setFont(f_prod)
        painter.drawText(rect_prod, Qt.AlignmentFlag.AlignCenter, prod_text)

        # 3. Barcode Graphic
        cur_y += (h_prod * scale) + gap
        bc_scaled_w = min(w * 0.88, bc_w * scale)
        bc_scaled_h = bc_h * scale
        bc_x = ox + (w - bc_scaled_w) / 2.0
        rect_bc = QRectF(bc_x, cur_y, bc_scaled_w, bc_scaled_h)

        barcode_drawn = False
        if BARCODE_AVAILABLE and bc_data:
            try:
                code128 = barcode.get("code128", bc_data, writer=ImageWriter())
                buf = io.BytesIO()
                mod_w = 0.28 * (min(3.0, max(1.0, scale * 0.5)) if is_print else 1.0)
                code128.write(
                    buf,
                    options={
                        "write_text": False,
                        "module_width": mod_w,
                        "module_height": 5.0,
                        "quiet_zone": 0.5,
                    },
                )
                bc_pix = QPixmap()
                if bc_pix.loadFromData(buf.getvalue()):
                    painter.drawPixmap(rect_bc.toRect(), bc_pix)
                    barcode_drawn = True
            except Exception:
                barcode_drawn = False

        if not barcode_drawn:
            # Fallback vector bars
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor("#000000")))
            seed = sum(ord(c) for c in bc_data) if bc_data else 42
            rng = random.Random(seed)
            cx = rect_bc.x()
            rx = rect_bc.right()
            while cx < rx:
                bw = rng.choice([2.0, 3.0, 4.0]) * scale
                if cx + bw > rx:
                    break
                painter.drawRect(QRectF(cx, rect_bc.y(), bw, rect_bc.height()))
                cx += bw + (rng.choice([2.0, 3.0]) * scale)

        # 4. Barcode SKU Text
        cur_y += bc_scaled_h + (gap * 0.4)
        rect_sku = QRectF(ox, cur_y, w, h_sku * scale)
        painter.setPen(QColor("#000000") if is_print else QColor("#475569"))
        f_sku = QFont("Consolas")
        f_sku.setPixelSize(max(5, int(sku_px * scale)))
        f_sku.setBold(True)
        painter.setFont(f_sku)
        painter.drawText(rect_sku, Qt.AlignmentFlag.AlignCenter, bc_data)

        # 5. Price & Optional Secret Code
        cur_y += (h_sku * scale) + gap
        rect_price = QRectF(ox, cur_y, w, h_price * scale)
        painter.setPen(QColor("#000000") if is_print else QColor("#1D4ED8"))  # Solid black for thermal print
        f_price = QFont("Segoe UI")
        f_price.setPixelSize(max(7, int(price_px * scale)))
        f_price.setWeight(QFont.Weight.ExtraBold)
        painter.setFont(f_price)

        if show_secret and secret_code:
            combined_text = f"{price_display}   ({secret_code})"
            painter.drawText(rect_price, Qt.AlignmentFlag.AlignCenter, combined_text)
        else:
            painter.drawText(rect_price, Qt.AlignmentFlag.AlignCenter, price_display)


class BarcodeGeneratorDialog(QDialog):
    """
    Modern Barcode Generator with Light Theme & Blue Accents.
    Two-panel layout: 30% Product List / 70% Live Preview, Form, and Settings.
    """

    def __init__(self, parent: Optional[QWidget] = None, db_manager: Optional[object] = None):
        super().__init__(parent)
        self.db = db_manager

        metadata = get_shop_metadata()
        self.default_shop_name = str(metadata.get("shop_name") or "Business Name")

        self.setWindowTitle("Barcode Generator & Label Studio | SuperPOS")
        self.resize(1200, 800)
        self.setMinimumSize(960, 640)

        # Allow minimizing and maximizing
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinMaxButtonsHint
            | Qt.WindowType.WindowCloseButtonHint
        )

        self.all_products = []
        self._apply_theme()
        self._build_ui()
        self._load_products_from_db()
        self._load_saved_settings()
        self._connect_signals()
        self._update_live_preview()

    def _apply_theme(self) -> None:
        """Light Theme with Royal Blue accents."""
        self.setStyleSheet("""
            QDialog {
                background-color: #F8FAFC;
                color: #0F172A;
                font-family: 'Segoe UI', -apple-system, BlinkMacSystemFont, sans-serif;
            }

            /* QSplitter */
            QSplitter {
                background: transparent;
            }
            QSplitter::handle {
                background-color: #E2E8F0;
                width: 4px;
                border-radius: 2px;
            }
            QSplitter::handle:hover {
                background-color: #3B82F6;
            }

            /* Containers & Panels */
            QFrame#panelFrame {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 10px;
            }

            QFrame#previewStage {
                background-color: #F8FAFC;
                border: 1.5px dashed #CBD5E1;
                border-radius: 10px;
            }

            /* Section Headers */
            QLabel#panelHeader {
                color: #0F172A;
                font-size: 14px;
                font-weight: 800;
                letter-spacing: 0.5px;
            }

            QLabel#subHeader {
                color: #1D4ED8;
                font-size: 12px;
                font-weight: 700;
                letter-spacing: 0.5px;
            }

            QLabel#fieldLabel {
                color: #475569;
                font-size: 11px;
                font-weight: 700;
            }

            /* Clean Modern QLineEdit */
            QLineEdit {
                background-color: #FFFFFF;
                color: #0F172A;
                border: 1px solid #CBD5E1;
                border-radius: 6px;
                padding: 7px 10px;
                font-size: 13px;
                selection-background-color: #2563EB;
            }
            QLineEdit:hover:!focus {
                border: 1px solid #94A3B8;
            }
            QLineEdit:focus {
                border: 2px solid #2563EB;
                background-color: #FFFFFF;
            }

            /* Table Widget */
            QTableWidget {
                background-color: #FFFFFF;
                color: #1E293B;
                border: 1px solid #E2E8F0;
                border-radius: 8px;
                gridline-color: #F1F5F9;
                selection-background-color: #EFF6FF;
                selection-color: #1D4ED8;
                font-size: 12px;
            }
            QTableWidget::item {
                padding: 6px 8px;
            }
            QTableWidget::item:hover {
                background-color: #F8FAFC;
            }
            QTableWidget::item:selected {
                background-color: #DBEAFE;
                color: #1E40AF;
                font-weight: bold;
            }
            QHeaderView::section {
                background-color: #F8FAFC;
                color: #475569;
                font-size: 11px;
                font-weight: bold;
                border: none;
                border-bottom: 1px solid #E2E8F0;
                padding: 7px;
            }

            /* ComboBox */
            QComboBox {
                background-color: #FFFFFF;
                color: #1E293B;
                border: 1.5px solid #2563EB;
                border-radius: 6px;
                padding: 6px 12px;
                font-size: 12px;
                font-weight: 700;
            }
            QComboBox:hover {
                border-color: #1D4ED8;
            }
            QComboBox::drop-down {
                border: none;
                padding-right: 6px;
            }

            /* SpinBox */
            QSpinBox {
                background-color: #FFFFFF;
                color: #0F172A;
                border: 1px solid #CBD5E1;
                border-radius: 6px;
                padding: 5px 8px;
                font-size: 12px;
                font-weight: 600;
            }
            QSpinBox:focus {
                border: 2px solid #2563EB;
            }

            /* CheckBox */
            QCheckBox {
                color: #334155;
                font-size: 12px;
                font-weight: 600;
                spacing: 6px;
            }
            QCheckBox::indicator {
                width: 16px;
                height: 16px;
                border-radius: 4px;
                border: 1.5px solid #94A3B8;
                background: #FFFFFF;
            }
            QCheckBox::indicator:checked {
                background-color: #2563EB;
                border-color: #2563EB;
            }

            /* Buttons */
            QPushButton#actionBtnSecondary {
                background-color: #F1F5F9;
                color: #334155;
                border: 1px solid #CBD5E1;
                border-radius: 6px;
                padding: 6px 12px;
                font-size: 11px;
                font-weight: 700;
            }
            QPushButton#actionBtnSecondary:hover {
                background-color: #E2E8F0;
                color: #0F172A;
            }

            /* Large Prominent Blue Print Button */
            QPushButton#btnPrintStickers {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1D4ED8, stop:1 #2563EB);
                color: #FFFFFF;
                border: none;
                border-radius: 10px;
                padding: 14px 28px;
                font-size: 15px;
                font-weight: 800;
                letter-spacing: 1px;
            }
            QPushButton#btnPrintStickers:hover {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2563EB, stop:1 #3B82F6);
            }
            QPushButton#btnPrintStickers:pressed {
                background: #1E40AF;
            }

            /* ScrollArea */
            QScrollArea {
                border: none;
                background-color: transparent;
            }
            QScrollBar:vertical {
                border: none;
                background: #F1F5F9;
                width: 8px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical {
                background: #CBD5E1;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical:hover {
                background: #94A3B8;
            }
        """)

    def _build_ui(self) -> None:
        """Constructs the two-panel layout using QSplitter."""
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(18, 16, 18, 16)
        main_layout.setSpacing(12)

        # Horizontal Splitter: 30% Left (Products) | 70% Right (Preview, Form, Settings)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(8)

        # =====================================================================
        # 1. LEFT PANEL (30% Width): Product Selection Area
        # =====================================================================
        left_panel = QFrame()
        left_panel.setObjectName("panelFrame")
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(14, 14, 14, 14)
        left_layout.setSpacing(10)

        lbl_left_title = QLabel("📦 PRODUCT SELECTION")
        lbl_left_title.setObjectName("panelHeader")
        left_layout.addWidget(lbl_left_title)

        # Search Bar
        self.txt_search = QLineEdit()
        self.txt_search.setPlaceholderText("Search products...")
        self.txt_search.setClearButtonEnabled(True)
        left_layout.addWidget(self.txt_search)

        # Products Table
        self.tbl_products = QTableWidget(0, 3)
        self.tbl_products.setHorizontalHeaderLabels(["Product Name", "Price", "Barcode/SKU"])
        self.tbl_products.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tbl_products.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.tbl_products.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        self.tbl_products.setColumnWidth(1, 95)
        self.tbl_products.setColumnWidth(2, 120)
        self.tbl_products.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_products.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl_products.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_products.verticalHeader().setVisible(False)
        left_layout.addWidget(self.tbl_products, 1)

        self.lbl_product_count = QLabel("Loading catalog...")
        self.lbl_product_count.setStyleSheet("color: #64748B; font-size: 11px;")
        left_layout.addWidget(self.lbl_product_count)

        self.splitter.addWidget(left_panel)

        # =====================================================================
        # 2. RIGHT PANEL (70% Width): Preview, Form, Settings, and Print
        # =====================================================================
        right_panel = QFrame()
        right_panel.setObjectName("panelFrame")
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(16, 14, 16, 14)
        right_layout.setSpacing(12)

        # ScrollArea to ensure everything fits seamlessly
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setStyleSheet("QScrollArea { background-color: #FFFFFF; border: none; }")
        self.scroll.viewport().setStyleSheet("background-color: #FFFFFF; border: none;")
        scroll_content = QWidget()
        scroll_content.setStyleSheet("background-color: #FFFFFF;")
        scroll_layout = QVBoxLayout(scroll_content)
        scroll_layout.setContentsMargins(0, 0, 8, 0)
        scroll_layout.setSpacing(12)

        # ---------------------------------------------------------------------
        # TOP: Live Preview Area & Sticker Sizes Dropdown
        # ---------------------------------------------------------------------
        preview_header_layout = QHBoxLayout()
        lbl_preview_title = QLabel("🏷️ LIVE STICKER PREVIEW")
        lbl_preview_title.setObjectName("panelHeader")
        preview_header_layout.addWidget(lbl_preview_title)
        preview_header_layout.addStretch()

        lbl_size_prompt = QLabel("Sticker Size:")
        lbl_size_prompt.setStyleSheet("color: #475569; font-size: 12px; font-weight: 600;")
        preview_header_layout.addWidget(lbl_size_prompt)

        # Dropdown with 14 Standard Thermal Sticker Sizes
        self.cmb_sizes = QComboBox()
        for label, w_mm, h_mm in STANDARD_STICKER_SIZES:
            self.cmb_sizes.addItem(label, (w_mm, h_mm))
        preview_header_layout.addWidget(self.cmb_sizes)

        scroll_layout.addLayout(preview_header_layout)

        # Live Preview Visual Stage (Simulating physical sticker)
        self.preview_stage = QFrame()
        self.preview_stage.setObjectName("previewStage")
        self.preview_stage.setMinimumHeight(240)
        preview_stage_layout = QVBoxLayout(self.preview_stage)
        preview_stage_layout.setContentsMargins(20, 20, 20, 20)
        preview_stage_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Visually Resizing Sticker Widget
        self.preview_widget = StickerPreviewWidget(self)
        preview_stage_layout.addWidget(self.preview_widget)

        scroll_layout.addWidget(self.preview_stage)

        # ---------------------------------------------------------------------
        # MIDDLE: Editable Product Form
        # ---------------------------------------------------------------------
        form_card = QFrame()
        form_card.setStyleSheet("background-color: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 8px;")
        form_layout = QVBoxLayout(form_card)
        form_layout.setContentsMargins(14, 12, 14, 12)
        form_layout.setSpacing(10)

        lbl_form_header = QLabel("📝 EDITABLE PRODUCT DETAILS")
        lbl_form_header.setObjectName("subHeader")
        form_layout.addWidget(lbl_form_header)

        form_grid = QGridLayout()
        form_grid.setHorizontalSpacing(14)
        form_grid.setVerticalSpacing(8)

        # 1. Shop Name
        lbl_shop = QLabel("SHOP NAME")
        lbl_shop.setObjectName("fieldLabel")
        self.txt_shop_name = QLineEdit()
        self.txt_shop_name.setText(self.default_shop_name)
        form_grid.addWidget(lbl_shop, 0, 0)
        form_grid.addWidget(self.txt_shop_name, 1, 0)

        # 2. Product Name
        lbl_prod = QLabel("PRODUCT NAME")
        lbl_prod.setObjectName("fieldLabel")
        self.txt_product_name = QLineEdit()
        self.txt_product_name.setPlaceholderText("Select product or type title")
        form_grid.addWidget(lbl_prod, 0, 1)
        form_grid.addWidget(self.txt_product_name, 1, 1)

        # 3. Price
        lbl_price = QLabel("PRICE (PKR)")
        lbl_price.setObjectName("fieldLabel")
        self.txt_price = QLineEdit()
        self.txt_price.setPlaceholderText("0.00")
        form_grid.addWidget(lbl_price, 2, 0)
        form_grid.addWidget(self.txt_price, 3, 0)

        # 4. Secret Code
        lbl_secret = QLabel("SECRET CODE (OPTIONAL)")
        lbl_secret.setObjectName("fieldLabel")
        self.txt_secret_code = QLineEdit()
        self.txt_secret_code.setPlaceholderText("e.g. C-150")
        form_grid.addWidget(lbl_secret, 2, 1)
        form_grid.addWidget(self.txt_secret_code, 3, 1)

        # 5. Barcode / SKU with Auto Button
        lbl_barcode = QLabel("BARCODE / SKU")
        lbl_barcode.setObjectName("fieldLabel")
        barcode_row = QHBoxLayout()
        barcode_row.setSpacing(6)
        self.txt_barcode = QLineEdit()
        self.txt_barcode.setPlaceholderText("e.g. 890123456789")
        btn_auto_sku = QPushButton("🎲 Auto SKU")
        btn_auto_sku.setObjectName("actionBtnSecondary")
        btn_auto_sku.clicked.connect(self._generate_random_sku)
        barcode_row.addWidget(self.txt_barcode, 1)
        barcode_row.addWidget(btn_auto_sku)

        form_grid.addWidget(lbl_barcode, 4, 0)
        form_grid.addLayout(barcode_row, 5, 0, 1, 2)

        form_layout.addLayout(form_grid)
        scroll_layout.addWidget(form_card)

        # ---------------------------------------------------------------------
        # BOTTOM: 6 Sizing Controls & Persistence
        # ---------------------------------------------------------------------
        settings_card = QFrame()
        settings_card.setStyleSheet("background-color: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 8px;")
        settings_layout = QVBoxLayout(settings_card)
        settings_layout.setContentsMargins(14, 12, 14, 12)
        settings_layout.setSpacing(10)

        lbl_settings_header = QLabel("⚙️ STICKER SIZING & FONT ADJUSTMENTS")
        lbl_settings_header.setObjectName("subHeader")
        settings_layout.addWidget(lbl_settings_header)

        controls_grid = QGridLayout()
        controls_grid.setHorizontalSpacing(14)
        controls_grid.setVerticalSpacing(8)

        # Row 0: Barcode Width, Shop Name Font, Price Font
        # 1. Barcode Width
        lbl_bc_w = QLabel("Barcode Width:")
        lbl_bc_w.setObjectName("fieldLabel")
        self.spn_barcode_w = QSpinBox()
        self.spn_barcode_w.setRange(60, 340)
        self.spn_barcode_w.setValue(180)
        self.spn_barcode_w.setSuffix(" px")
        controls_grid.addWidget(lbl_bc_w, 0, 0)
        controls_grid.addWidget(self.spn_barcode_w, 0, 1)

        # 3. Shop Name Font Size
        lbl_f_shop = QLabel("Shop Font:")
        lbl_f_shop.setObjectName("fieldLabel")
        self.spn_shop_font = QSpinBox()
        self.spn_shop_font.setRange(5, 24)
        self.spn_shop_font.setValue(9)
        self.spn_shop_font.setSuffix(" pt")
        controls_grid.addWidget(lbl_f_shop, 0, 2)
        controls_grid.addWidget(self.spn_shop_font, 0, 3)

        # 5. Price Font Size
        lbl_f_price = QLabel("Price Font:")
        lbl_f_price.setObjectName("fieldLabel")
        self.spn_price_font = QSpinBox()
        self.spn_price_font.setRange(6, 32)
        self.spn_price_font.setValue(12)
        self.spn_price_font.setSuffix(" pt")
        controls_grid.addWidget(lbl_f_price, 0, 4)
        controls_grid.addWidget(self.spn_price_font, 0, 5)

        # Row 1: Barcode Height, Product Name Font, Secret Code Font + Checkbox
        # 2. Barcode Height
        lbl_bc_h = QLabel("Barcode Height:")
        lbl_bc_h.setObjectName("fieldLabel")
        self.spn_barcode_h = QSpinBox()
        self.spn_barcode_h.setRange(15, 90)
        self.spn_barcode_h.setValue(35)
        self.spn_barcode_h.setSuffix(" px")
        controls_grid.addWidget(lbl_bc_h, 1, 0)
        controls_grid.addWidget(self.spn_barcode_h, 1, 1)

        # 4. Product Name Font Size
        lbl_f_prod = QLabel("Product Font:")
        lbl_f_prod.setObjectName("fieldLabel")
        self.spn_prod_font = QSpinBox()
        self.spn_prod_font.setRange(6, 24)
        self.spn_prod_font.setValue(10)
        self.spn_prod_font.setSuffix(" pt")
        controls_grid.addWidget(lbl_f_prod, 1, 2)
        controls_grid.addWidget(self.spn_prod_font, 1, 3)

        # 6. Secret Code Font Size + Checkbox
        secret_box_layout = QHBoxLayout()
        secret_box_layout.setSpacing(6)
        self.spn_secret_font = QSpinBox()
        self.spn_secret_font.setRange(5, 20)
        self.spn_secret_font.setValue(8)
        self.spn_secret_font.setSuffix(" pt")

        self.chk_show_secret = QCheckBox("Show")
        self.chk_show_secret.setToolTip("Show Secret Code on sticker")
        secret_box_layout.addWidget(self.spn_secret_font, 1)
        secret_box_layout.addWidget(self.chk_show_secret)

        lbl_f_secret = QLabel("Secret Code:")
        lbl_f_secret.setObjectName("fieldLabel")
        controls_grid.addWidget(lbl_f_secret, 1, 4)
        controls_grid.addLayout(secret_box_layout, 1, 5)

        settings_layout.addLayout(controls_grid)
        scroll_layout.addWidget(settings_card)

        self.scroll.setWidget(scroll_content)
        right_layout.addWidget(self.scroll, 1)

        # ---------------------------------------------------------------------
        # PRINT BAR: Printer Selector + Copies Counter + Print Button
        # ---------------------------------------------------------------------
        print_bar = QHBoxLayout()
        print_bar.setSpacing(10)

        lbl_printer = QLabel("Printer:")
        lbl_printer.setStyleSheet("color: #1E293B; font-size: 12px; font-weight: 700;")
        self.cmb_printers = QComboBox()
        self.cmb_printers.setFixedHeight(46)
        self.cmb_printers.setMinimumWidth(150)
        self._populate_printers()

        lbl_copies = QLabel("Copies:")
        lbl_copies.setStyleSheet("color: #1E293B; font-size: 12px; font-weight: 700;")
        self.spn_copies = QSpinBox()
        self.spn_copies.setRange(1, 5000)
        self.spn_copies.setValue(1)
        self.spn_copies.setFixedHeight(46)
        self.spn_copies.setFixedWidth(80)
        self.txt_qty = self.spn_copies

        self.chk_show_dialog = QCheckBox("Show Dialog")
        self.chk_show_dialog.setStyleSheet("color: #475569; font-size: 11px; font-weight: 600;")
        self.chk_show_dialog.setToolTip("Open system print dialog before printing (Direct print is recommended for thermal labels)")
        self.chk_show_dialog.setChecked(False)

        self.btn_print = QPushButton("🖨️ Print Stickers")
        self.btn_print.setObjectName("btnPrintStickers")
        self.btn_print.setFixedHeight(48)
        self.btn_print.setCursor(Qt.CursorShape.PointingHandCursor)

        print_bar.addWidget(lbl_printer)
        print_bar.addWidget(self.cmb_printers)
        print_bar.addWidget(lbl_copies)
        print_bar.addWidget(self.spn_copies)
        print_bar.addWidget(self.chk_show_dialog)
        print_bar.addWidget(self.btn_print, 1)

        right_layout.addLayout(print_bar)

        self.splitter.addWidget(right_panel)

        # Set 30% / 70% width proportion
        self.splitter.setSizes([380, 800])
        main_layout.addWidget(self.splitter)

    def _connect_signals(self) -> None:
        """Connect all interactive triggers."""
        # Product Search Filtering
        self.txt_search.textChanged.connect(self._filter_products)

        # Product Table Click
        self.tbl_products.itemSelectionChanged.connect(self._on_product_selected)

        # Sticker Size Change
        self.cmb_sizes.currentIndexChanged.connect(self._on_size_changed)

        # Form Inputs Change (Instant Live Preview update)
        self.txt_shop_name.textChanged.connect(self._update_live_preview)
        self.txt_product_name.textChanged.connect(self._update_live_preview)
        self.txt_price.textChanged.connect(self._update_live_preview)
        self.txt_secret_code.textChanged.connect(self._update_live_preview)
        self.txt_barcode.textChanged.connect(self._update_live_preview)

        # 6 Sizing Controls Change (Instant Live Preview + Settings Persistence)
        self.spn_barcode_w.valueChanged.connect(self._on_adjustment_changed)
        self.spn_barcode_h.valueChanged.connect(self._on_adjustment_changed)
        self.spn_shop_font.valueChanged.connect(self._on_adjustment_changed)
        self.spn_prod_font.valueChanged.connect(self._on_adjustment_changed)
        self.spn_price_font.valueChanged.connect(self._on_adjustment_changed)
        self.spn_secret_font.valueChanged.connect(self._on_adjustment_changed)
        self.chk_show_secret.toggled.connect(self._on_adjustment_changed)

        # Print Trigger
        self.btn_print.clicked.connect(self._execute_print)

    def _load_products_from_db(self) -> None:
        """Loads all active products from SQLite database into the left table."""
        try:
            if not os.path.exists(DB_PATH):
                self.lbl_product_count.setText("Database not found.")
                return

            conn = sqlite3.connect(DB_PATH)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id, name, COALESCE(retail_price, selling_price, 0) as retail_price, barcode, buy_price FROM products WHERE name IS NOT NULL AND name != '' ORDER BY name ASC"
            )
            rows = cursor.fetchall()
            self.all_products = [dict(r) for r in rows]
            conn.close()

            self._populate_table(self.all_products)
            self.lbl_product_count.setText(f"Showing {len(self.all_products)} products")
        except Exception as e:
            self.lbl_product_count.setText(f"Error loading products: {e}")
            self.all_products = []

    def _populate_table(self, products: list[dict]) -> None:
        """Populates the table with product entries."""
        self.tbl_products.setRowCount(len(products))
        for row, prod in enumerate(products):
            name = str(prod.get("name") or "")
            price = f"Rs. {float(prod.get('retail_price') or 0):,.2f}"
            barcode_val = str(prod.get("barcode") or "")

            item_name = QTableWidgetItem(name)
            item_price = QTableWidgetItem(price)
            item_price.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            item_sku = QTableWidgetItem(barcode_val)

            # Store raw product dictionary in the first item
            item_name.setData(Qt.ItemDataRole.UserRole, prod)

            self.tbl_products.setItem(row, 0, item_name)
            self.tbl_products.setItem(row, 1, item_price)
            self.tbl_products.setItem(row, 2, item_sku)

    def _filter_products(self, query: str) -> None:
        """Instant multi-token filter for the products list."""
        query = query.strip().lower()
        visible_count = 0

        for row in range(self.tbl_products.rowCount()):
            name_item = self.tbl_products.item(row, 0)
            sku_item = self.tbl_products.item(row, 2)
            name_text = name_item.text().lower() if name_item else ""
            sku_text = sku_item.text().lower() if sku_item else ""

            tokens = query.split()
            match = all((t in name_text or t in sku_text) for t in tokens)
            self.tbl_products.setRowHidden(row, not match)
            if match:
                visible_count += 1

        self.lbl_product_count.setText(f"Showing {visible_count} of {len(self.all_products)} products")

    def _on_product_selected(self) -> None:
        """Auto-fills the editable form when a product row is clicked."""
        selected_rows = self.tbl_products.selectionModel().selectedRows()
        if not selected_rows:
            return

        row = selected_rows[0].row()
        item = self.tbl_products.item(row, 0)
        if not item:
            return

        prod = item.data(Qt.ItemDataRole.UserRole) or {}
        name = str(prod.get("name") or "")
        retail_price = float(prod.get("retail_price") or 0.0)
        barcode_val = str(prod.get("barcode") or "")
        buy_price = float(prod.get("buy_price") or 0.0)

        self.txt_product_name.setText(name)
        self.txt_price.setText(f"{retail_price:.2f}")
        self.txt_barcode.setText(barcode_val)
        if buy_price > 0 and not self.txt_secret_code.text():
            self.txt_secret_code.setText(f"C-{int(buy_price)}")

    def _on_size_changed(self, index: int) -> None:
        """Resizes the visual preview box based on selected standard sticker size."""
        data = self.cmb_sizes.currentData()
        if data:
            w_mm, h_mm = data
            self.preview_widget.set_label_size(w_mm, h_mm)

        self._save_settings()

    def _on_adjustment_changed(self) -> None:
        """Updates live preview and persists adjustments to QSettings."""
        self._update_live_preview()
        self._save_settings()

    def _update_live_preview(self) -> None:
        """Feeds current form values into the preview widget."""
        self.preview_widget.update_data(
            shop_name=self.txt_shop_name.text(),
            product_name=self.txt_product_name.text(),
            price=self.txt_price.text(),
            secret_code=self.txt_secret_code.text(),
            barcode_val=self.txt_barcode.text(),
            barcode_w=self.spn_barcode_w.value(),
            barcode_h=self.spn_barcode_h.value(),
            shop_font=self.spn_shop_font.value(),
            prod_font=self.spn_prod_font.value(),
            price_font=self.spn_price_font.value(),
            secret_font=self.spn_secret_font.value(),
            show_secret=self.chk_show_secret.isChecked(),
        )

    def _generate_random_sku(self) -> None:
        """Generates a random 12-digit barcode SKU."""
        new_sku = "".join(str(random.randint(0, 9)) for _ in range(12))
        self.txt_barcode.setText(new_sku)

    def _populate_printers(self) -> None:
        """Populate available printers, auto-selecting the physical label printer."""
        self.cmb_printers.clear()
        available = QPrinterInfo.availablePrinters()
        default_idx = 0
        preferred_printer = self._get_default_label_printer_info()

        for idx, p_info in enumerate(available):
            name = p_info.printerName()
            is_def = p_info.isDefault()
            disp_name = f"{name} (Default)" if is_def else name
            self.cmb_printers.addItem(disp_name, p_info)
            if preferred_printer and p_info.printerName().lower() == preferred_printer.printerName().lower():
                default_idx = idx

        if self.cmb_printers.count() > 0:
            self.cmb_printers.setCurrentIndex(default_idx)

    def _get_default_label_printer_info(self) -> QPrinterInfo:
        """Find the best matching thermal label printer on the system."""
        available = QPrinterInfo.availablePrinters()
        if not available:
            return QPrinterInfo.defaultPrinter()

        # 1. Configured label printer in HardwareManager / config.json
        try:
            from utils.hardware_manager import HardwareManager
            hw = HardwareManager()
            cfg_name = (hw.settings.get("label_printer") or "").strip().lower()
            if cfg_name:
                for p in available:
                    if p.printerName().strip().lower() == cfg_name:
                        return p
        except Exception:
            pass

        # 2. Check for exact name "LABEL" (case-insensitive)
        for p in available:
            if p.printerName().strip().lower() == "label":
                return p

        # 3. Check for any printer containing "label" in name
        for p in available:
            if "label" in p.printerName().strip().lower():
                return p

        # 4. Fallback to system default
        return QPrinterInfo.defaultPrinter()

    # =========================================================================
    # PERSISTENCE (QSettings)
    # =========================================================================
    def _save_settings(self) -> None:
        """Saves current sticker size and 6 adjustment values to QSettings."""
        settings = QSettings("SuperPOS", "BarcodeLabelStudio")
        settings.setValue("size_index", self.cmb_sizes.currentIndex())
        settings.setValue("barcode_width", self.spn_barcode_w.value())
        settings.setValue("barcode_height", self.spn_barcode_h.value())
        settings.setValue("shop_font_size", self.spn_shop_font.value())
        settings.setValue("product_font_size", self.spn_prod_font.value())
        settings.setValue("price_font_size", self.spn_price_font.value())
        settings.setValue("secret_font_size", self.spn_secret_font.value())
        settings.setValue("show_secret", self.chk_show_secret.isChecked())
        if hasattr(self, "cmb_printers") and self.cmb_printers.currentText():
            settings.setValue("printer_name", self.cmb_printers.currentText())
        if hasattr(self, "chk_show_dialog"):
            settings.setValue("show_dialog", self.chk_show_dialog.isChecked())

    def _load_saved_settings(self) -> None:
        """Loads and restores saved sticker size and adjustment values."""
        settings = QSettings("SuperPOS", "BarcodeLabelStudio")

        # Default to 30x19mm (index 0) or saved size
        size_idx = int(settings.value("size_index", 0))
        if 0 <= size_idx < self.cmb_sizes.count():
            self.cmb_sizes.setCurrentIndex(size_idx)

        # Restore printer selection
        saved_printer = str(settings.value("printer_name", ""))
        if saved_printer and hasattr(self, "cmb_printers"):
            idx = self.cmb_printers.findText(saved_printer)
            if idx >= 0:
                self.cmb_printers.setCurrentIndex(idx)

        # Restore show_dialog
        if hasattr(self, "chk_show_dialog"):
            saved_dialog = settings.value("show_dialog", False)
            if isinstance(saved_dialog, str):
                saved_dialog = saved_dialog.lower() in ("true", "1")
            self.chk_show_dialog.setChecked(bool(saved_dialog))

        # Restore the 6 adjustment controls
        self.spn_barcode_w.setValue(int(settings.value("barcode_width", 180)))
        self.spn_barcode_h.setValue(int(settings.value("barcode_height", 35)))
        self.spn_shop_font.setValue(int(settings.value("shop_font_size", 9)))
        self.spn_prod_font.setValue(int(settings.value("product_font_size", 10)))
        self.spn_price_font.setValue(int(settings.value("price_font_size", 12)))
        self.spn_secret_font.setValue(int(settings.value("secret_font_size", 8)))

        show_sec = settings.value("show_secret", False)
        if isinstance(show_sec, str):
            show_sec = show_sec.lower() in ("true", "1")
        self.chk_show_secret.setChecked(bool(show_sec))

        # Trigger visual resize to match loaded size
        self._on_size_changed(self.cmb_sizes.currentIndex())

    def closeEvent(self, event) -> None:
        """Ensure settings are saved on window close."""
        self._save_settings()
        super().closeEvent(event)

    # =========================================================================
    # LABEL PRINTING
    # =========================================================================
    def _execute_print(self) -> None:
        """
        Print one page per label using the selected physical form dimensions.
        The driver must receive the label's page size; otherwise it may spool a
        default Letter/A4 page and feed the remainder as blank stock.
        """
        # 1. Error Handling & Validation
        product_name = self.txt_product_name.text().strip()
        barcode_val = self.txt_barcode.text().strip()

        if not product_name:
            QMessageBox.warning(
                self,
                "No Product Selected",
                "Please select a product from the list or enter a product name before printing.",
            )
            self.txt_product_name.setFocus()
            return

        if not barcode_val:
            QMessageBox.warning(
                self,
                "Barcode Missing",
                "Please enter or generate a barcode (SKU) before printing.",
            )
            self.txt_barcode.setFocus()
            return

        # 1. Parse UI Selection: Get width and height from user selected dropdown
        target_w, target_h = 50.0, 25.0
        data = self.cmb_sizes.currentData()
        if isinstance(data, (tuple, list)) and len(data) >= 2:
            target_w, target_h = float(data[0]), float(data[1])
        else:
            text = self.cmb_sizes.currentText()
            m = re.search(r"(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)", text)
            if m:
                target_w, target_h = float(m.group(1)), float(m.group(2))

        # 2. Create Dummy Printer Canvas
        target_info = None
        if hasattr(self, "cmb_printers") and self.cmb_printers.count() > 0:
            p_data = self.cmb_printers.currentData()
            if isinstance(p_data, QPrinterInfo):
                target_info = p_data

        if target_info is None or target_info.isNull():
            target_info = self._get_default_label_printer_info()

        # Configure the actual job page before rendering or submitting it.
        printer = QPrinter(target_info, QPrinter.PrinterMode.HighResolution) if target_info else QPrinter(QPrinter.PrinterMode.HighResolution)
        copies = max(1, self.spn_copies.value())
        label_page = QPageSize(
            QSizeF(target_w, target_h),
            QPageSize.Unit.Millimeter,
            f"Label {target_w:g} x {target_h:g} mm",
        )
        printer.setPageSize(label_page)
        printer.setPageOrientation(
            QPageLayout.Orientation.Landscape
            if target_w > target_h
            else QPageLayout.Orientation.Portrait
        )
        printer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
        printer.setFullPage(True)

        # Optional Print Dialog (if user explicitly enabled it)
        if hasattr(self, "chk_show_dialog") and self.chk_show_dialog.isChecked():
            dlg = QPrintDialog(printer, self)
            dlg.setWindowTitle(f"Print Barcode Labels ({target_w:.0f}×{target_h:.0f} mm)")
            if dlg.exec() != QPrintDialog.DialogCode.Accepted:
                return
            # A print dialog can replace the form; restore the selected label
            # dimensions so its default paper size cannot leak into this job.
            printer.setPageSize(label_page)
            printer.setPageOrientation(
                QPageLayout.Orientation.Landscape
                if target_w > target_h
                else QPageLayout.Orientation.Portrait
            )
            printer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
            printer.setFullPage(True)

        # 3. Render Sticker to an Exact Pixel Image
        # Calculate exact pixels needed for selected size (e.g. 50x25mm at 203 DPI ~ 400x200 px)
        dpi = printer.resolution() if printer.resolution() > 0 else 203
        target_width_px = max(100, int(round((target_w / 25.4) * dpi)))
        target_height_px = max(50, int(round((target_h / 25.4) * dpi)))

        # Render sticker to exact pixel dimensions with razor-sharp vector quality
        sticker_pixmap = QPixmap(target_width_px, target_height_px)
        sticker_pixmap.fill(Qt.GlobalColor.white)

        img_painter = QPainter(sticker_pixmap)
        img_painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        img_painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        img_painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.preview_widget.render_sticker_content(
            img_painter, QRectF(0, 0, target_width_px, target_height_px), is_print=True
        )
        img_painter.end()

        # 4. Draw exactly one label page per requested copy.
        printer.setCopyCount(1)
        painter = QPainter()
        if not painter.begin(printer):
            QMessageBox.critical(
                self,
                "Printer Error",
                f"Could not start printer device '{printer.printerName()}'. Please check connection.",
            )
            return

        try:
            page_rect = printer.paperRect(QPrinter.Unit.DevicePixel).toRect()
            if page_rect.width() <= 0 or page_rect.height() <= 0:
                raise RuntimeError("The printer returned an invalid label page size.")
            for copy_index in range(copies):
                if copy_index and not printer.newPage():
                    raise RuntimeError("The printer could not start the next label page.")
                # Keep the raster's device-pixel dimensions. Stretching it to
                # the driver's page rectangle can enlarge it onto neighboring
                # labels when the driver substitutes a different media form.
                painter.drawPixmap(0, 0, sticker_pixmap)
        except Exception as e:
            QMessageBox.critical(self, "Printing Exception", f"Printing failed with error:\n{e}")
            return
        finally:
            painter.end()

        QMessageBox.information(
            self,
            "Print Complete",
            f"✅ Successfully sent {copies} sticker(s) ({target_w:.0f}×{target_h:.0f} mm) to printer '{printer.printerName()}'.",
        )


if __name__ == "__main__":
    import sys
    app = QApplication(sys.argv)
    window = BarcodeGeneratorDialog()
    window.show()
    sys.exit(app.exec())
