import io
import barcode
from barcode.writer import ImageWriter
from PySide6.QtCore import QMarginsF, QRectF, QSizeF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QPageSize,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGraphicsDropShadowEffect,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSizePolicy,
    QSpinBox,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)


class BarcodeGeneratorWindow(QWidget):

    def __init__(self, db_manager=None, parent=None):
        super().__init__(parent)
        self.db = db_manager
        
        # Fetch shop name or use default
        from database.db_manager import get_shop_metadata
        metadata = get_shop_metadata()
        if self.db and hasattr(self.db, "get_setting"):
            self.shop_title = self.db.get_setting("shop_name", metadata.get("shop_name") or "Business Name")
        else:
            self.shop_title = metadata.get("shop_name") or "Business Name"

        self.current_w_mm = 30.0
        self.current_h_mm = 19.0

        self.setWindowTitle("Barcode Generator & Label Studio")
        self.resize(1024, 700)
        self._setup_ui()
        self.showMaximized()

    def _setup_ui(self):
        main_layout = QHBoxLayout(self)
        main_layout.setContentsMargins(15, 15, 15, 15)
        main_layout.setSpacing(15)

        # ==========================================
        # 1. LEFT COLUMN: Products Table
        # ==========================================
        left_frame = QFrame()
        left_frame.setMinimumWidth(200)
        left_frame.setMaximumWidth(280)
        left_frame.setStyleSheet("background: white; border: 1px solid #cbd5e1; border-radius: 8px;")
        left_layout = QVBoxLayout(left_frame)
        
        lbl_table = QLabel("📦 Inventory List")
        lbl_table.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        lbl_table.setStyleSheet("border: none;")
        
        self.tbl_products = QTableWidget(0, 2)
        self.tbl_products.setHorizontalHeaderLabels(["Name", "Price"])
        self.tbl_products.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tbl_products.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl_products.setStyleSheet("border: none;")
        
        left_layout.addWidget(lbl_table)
        left_layout.addWidget(self.tbl_products)

        # ==========================================
        # 2. MIDDLE COLUMN: Form Controls (Scrollable)
        # ==========================================
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")

        mid_widget = QWidget()
        mid_layout = QVBoxLayout(mid_widget)
        mid_layout.setContentsMargins(5, 5, 5, 5)

        btn_clear = QPushButton("✨ Clear Form / New Product Entry")
        btn_clear.setStyleSheet("background-color: #2563eb; color: white; padding: 10px; font-weight: bold; border-radius: 6px;")
        btn_clear.clicked.connect(self._clear_form)
        mid_layout.addWidget(btn_clear)

        # Product Details Group
        grp_details = QGroupBox("📝 Product Details")
        grp_details.setStyleSheet("QGroupBox { font-weight: bold; color: #1e293b; }")
        d_layout = QFormLayout(grp_details)
        d_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        d_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.txt_prod_name = QLineEdit()
        self.txt_prod_name.setPlaceholderText("Product Name")
        self.txt_prod_name.textChanged.connect(self._update_live_preview)

        self.spn_buy_price = QDoubleSpinBox()
        self.spn_buy_price.setPrefix("Cost: ")
        self.spn_buy_price.setRange(0, 999999)
        
        self.spn_retail_price = QDoubleSpinBox()
        self.spn_retail_price.setPrefix("Retail: ")
        self.spn_retail_price.setRange(0, 999999)
        self.spn_retail_price.valueChanged.connect(self._update_live_preview)

        self.txt_barcode = QLineEdit("1029384756")
        self.txt_barcode.setPlaceholderText("Barcode")
        self.txt_barcode.textChanged.connect(self._update_live_preview)

        self.txt_secret = QLineEdit()
        self.txt_secret.setPlaceholderText("Secret Code (Optional)")
        self.txt_secret.textChanged.connect(self._update_live_preview)

        d_layout.addRow("Name:", self.txt_prod_name)
        d_layout.addRow("Buy Price:", self.spn_buy_price)
        d_layout.addRow("Retail Price:", self.spn_retail_price)
        d_layout.addRow("Barcode:", self.txt_barcode)
        d_layout.addRow("Secret Code:", self.txt_secret)
        mid_layout.addWidget(grp_details)

        # Sticker Style Group
        grp_style = QGroupBox("📏 Sticker Style & Size")
        grp_style.setStyleSheet("QGroupBox { font-weight: bold; color: #1e293b; }")
        s_layout = QFormLayout(grp_style)
        s_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        s_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.chk_price = QCheckBox("Show Price")
        self.chk_price.setChecked(True)
        self.chk_price.toggled.connect(self._update_live_preview)

        self.cmb_size = QComboBox()
        self.cmb_size.addItems([
            "30mm x 19mm (Super Small)",
            "38mm x 25mm (Standard Tag)",
            "40mm x 30mm (Medium Tag)",
            "50mm x 25mm (Barcode Tag)",
            "50mm x 30mm (General Tag)",
        ])
        self.cmb_size.currentIndexChanged.connect(self._change_size)

        self.sld_brand = QSlider(Qt.Orientation.Horizontal)
        self.sld_brand.setRange(5, 14)
        self.sld_brand.setValue(8)
        self.sld_brand.valueChanged.connect(self._update_live_preview)

        self.sld_prod = QSlider(Qt.Orientation.Horizontal)
        self.sld_prod.setRange(5, 14)
        self.sld_prod.setValue(8)
        self.sld_prod.valueChanged.connect(self._update_live_preview)

        self.sld_price = QSlider(Qt.Orientation.Horizontal)
        self.sld_price.setRange(5, 16)
        self.sld_price.setValue(9)
        self.sld_price.valueChanged.connect(self._update_live_preview)

        s_layout.addRow("", self.chk_price)
        s_layout.addRow("Preset Size:", self.cmb_size)
        s_layout.addRow("Shop Font Size:", self.sld_brand)
        s_layout.addRow("Product Font Size:", self.sld_prod)
        s_layout.addRow("Price Font Size:", self.sld_price)
        mid_layout.addWidget(grp_style)

        # Print Controls
        print_layout = QHBoxLayout()
        self.spn_qty = QSpinBox()
        self.spn_qty.setRange(1, 1000)
        self.spn_qty.setPrefix("Copies: ")
        
        btn_print = QPushButton("🖨️ Print Labels")
        btn_print.setStyleSheet("background-color: #dc2626; color: white; padding: 12px; font-weight: bold; border-radius: 6px;")
        btn_print.clicked.connect(self._execute_print)

        print_layout.addWidget(self.spn_qty)
        print_layout.addWidget(btn_print)
        mid_layout.addLayout(print_layout)

        scroll.setWidget(mid_widget)

        # ==========================================
        # 3. RIGHT COLUMN: Isolated Image Preview
        # ==========================================
        right_frame = QFrame()
        right_frame.setMinimumWidth(300)
        right_frame.setMaximumWidth(400)
        right_frame.setStyleSheet("background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 8px;")
        right_layout = QVBoxLayout(right_frame)
        right_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        lbl_prev_title = QLabel("Live Sticker Preview")
        lbl_prev_title.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
        lbl_prev_title.setStyleSheet("border: none;")
        
        # YAHAN IMAGE SET HOGI (No PaintEvent Bleed)
        self.lbl_live_preview = QLabel()
        self.lbl_live_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_live_preview.setMinimumSize(1, 1)
        self.lbl_live_preview.setMaximumSize(350, 220)
        self.lbl_live_preview.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.lbl_live_preview.setStyleSheet("border: none; background: transparent;")

        self.lbl_size_badge = QLabel("30.0 mm × 19.0 mm")
        self.lbl_size_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_size_badge.setStyleSheet("color: #2563eb; font-weight: bold; border: none;")

        right_layout.addWidget(lbl_prev_title, alignment=Qt.AlignmentFlag.AlignCenter)
        right_layout.addStretch()
        preview_center_layout = QHBoxLayout()
        preview_center_layout.addStretch()
        preview_center_layout.addWidget(self.lbl_live_preview)
        preview_center_layout.addStretch()
        right_layout.addLayout(preview_center_layout)
        right_layout.addStretch()
        right_layout.addWidget(self.lbl_size_badge, alignment=Qt.AlignmentFlag.AlignCenter)

        # Add columns to main
        main_layout.addWidget(left_frame)
        main_layout.addWidget(scroll, 1)
        main_layout.addWidget(right_frame)

        self._update_live_preview()

    # ==========================================
    # CORE LOGIC
    # ==========================================
    def _change_size(self, idx):
        presets = [(30, 19), (38, 25), (40, 30), (50, 25), (50, 30)]
        if 0 <= idx < len(presets):
            w, h = presets[idx]
            self.current_w_mm = float(w)
            self.current_h_mm = float(h)
            self.lbl_size_badge.setText(f"{self.current_w_mm} mm × {self.current_h_mm} mm")
            self._update_live_preview()

    def _clear_form(self):
        self.txt_prod_name.clear()
        self.spn_buy_price.setValue(0)
        self.spn_retail_price.setValue(0)
        self.txt_secret.clear()

    def _update_live_preview(self):
        """Creates an isolated image and sets it to QLabel. NEVER bleeds into UI."""
        scale = 10
        canvas_w = int(self.current_w_mm * scale)
        canvas_h = int(self.current_h_mm * scale)
        pixmap = QPixmap(canvas_w, canvas_h)
        pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        painter.setBrush(QBrush(QColor("#ffffff")))
        painter.setPen(QPen(QColor("#cbd5e1"), 1))
        painter.drawRoundedRect(2, 2, canvas_w - 4, canvas_h - 4, 8, 8)

        painter.setPen(Qt.GlobalColor.black)

        painter.setFont(QFont("Arial", self.sld_brand.value(), QFont.Weight.Bold))
        rect_shop = QRectF(4, 4, canvas_w - 8, canvas_h * 0.20)
        painter.drawText(rect_shop, Qt.AlignmentFlag.AlignCenter, self.shop_title.upper())

        prod = self.txt_prod_name.text().strip() or "Enter Product"
        painter.setFont(QFont("Arial", self.sld_prod.value(), QFont.Weight.Bold))
        rect_prod = QRectF(4, canvas_h * 0.22, canvas_w - 8, canvas_h * 0.25)
        painter.drawText(rect_prod, Qt.AlignmentFlag.AlignCenter, prod)

        bc_val = self.txt_barcode.text().strip() or "00000000"
        try:
            code128 = barcode.get("code128", bc_val, writer=ImageWriter())
            buf = io.BytesIO()
            code128.write(buf, options={"write_text": False, "module_width": 0.25, "module_height": 5.0, "quiet_zone": 0})
            bc_pix = QPixmap()
            bc_pix.loadFromData(buf.getvalue())
            rect_barc = QRectF(canvas_w * 0.1, canvas_h * 0.48, canvas_w * 0.8, canvas_h * 0.26)
            painter.drawPixmap(rect_barc.toRect(), bc_pix)
        except Exception:
            pass

        if self.chk_price.isChecked():
            p_text = f"Rs. {self.spn_retail_price.value():,.2f}"
            sec = self.txt_secret.text().strip()
            if sec:
                p_text += f" ({sec})"
            painter.setFont(QFont("Arial", self.sld_price.value(), QFont.Weight.Bold))
            rect_price = QRectF(4, canvas_h * 0.75, canvas_w - 8, canvas_h * 0.22)
            painter.drawText(rect_price, Qt.AlignmentFlag.AlignCenter, p_text)

        painter.end()

        display_pixmap = pixmap.scaled(
            self.lbl_live_preview.maximumSize(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.lbl_live_preview.setPixmap(display_pixmap)

    def _execute_print(self):
        """Zero Margin Printing (Fixes 1-print-1-blank issue)"""
        copies = self.spn_qty.value()
        w_mm = self.current_w_mm
        h_mm = self.current_h_mm

        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        page_size = QPageSize(QSizeF(w_mm, h_mm), QPageSize.Unit.Millimeter)
        printer.setPageSize(page_size)
        printer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageSize.Unit.Millimeter)
        printer.setFullPage(True)

        dlg = QPrintDialog(printer, self)
        if dlg.exec() != QPrintDialog.DialogCode.Accepted:
            return

        painter = QPainter()
        if not painter.begin(printer):
            QMessageBox.critical(self, "Error", "Printer start nahi ho saka.")
            return

        try:
            page_rect = printer.pageRect(QPrinter.Unit.DevicePixel)
            pw = max(1, int(page_rect.width()) - 1)
            ph = max(1, int(page_rect.height()) - 1)
            painter.setClipRect(0, 0, pw, ph)

            bc_val = self.txt_barcode.text().strip() or "00000000"
            code128 = barcode.get("code128", bc_val, writer=ImageWriter())
            buf = io.BytesIO()
            code128.write(buf, options={"write_text": False, "module_width": 0.3, "module_height": 6.0, "quiet_zone": 0})
            bc_pix = QPixmap()
            bc_pix.loadFromData(buf.getvalue())

            shop = self.shop_title.upper()
            prod = self.txt_prod_name.text().strip() or "Product"
            price = f"Rs. {self.spn_retail_price.value():,.2f}"

            for i in range(copies):
                if i > 0:
                    printer.newPage()

                painter.setPen(Qt.GlobalColor.black)
                
                painter.setFont(QFont("Arial", 7, QFont.Weight.Bold))
                painter.drawText(QRectF(0, ph * 0.05, pw, ph * 0.2), Qt.AlignmentFlag.AlignCenter, shop)
                
                painter.setFont(QFont("Arial", 7, QFont.Weight.Bold))
                painter.drawText(QRectF(0, ph * 0.25, pw, ph * 0.2), Qt.AlignmentFlag.AlignCenter, prod)
                
                painter.drawPixmap(QRectF(pw * 0.1, ph * 0.45, pw * 0.8, ph * 0.28).toRect(), bc_pix)
                
                if self.chk_price.isChecked():
                    painter.setFont(QFont("Arial", 8, QFont.Weight.Bold))
                    painter.drawText(QRectF(0, ph * 0.75, pw, ph * 0.2), Qt.AlignmentFlag.AlignCenter, price)

            QMessageBox.information(self, "Success", f"✅ {copies} Labels printed!")
        finally:
            painter.end()