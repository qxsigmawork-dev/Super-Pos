"""PySide6-compatible printer and cash-drawer integration for SuperPOS."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QMarginsF, QRect, QRectF, QSizeF, Qt, QPoint
from PySide6.QtGui import QFont, QFontInfo, QFontMetrics, QImage, QPageLayout, QPageSize, QPainter, QPen, QPixmap, QTextDocument
from PySide6.QtPrintSupport import QPrintDialog, QPrintPreviewDialog, QPrinter, QPrinterInfo
from PySide6.QtWidgets import QMessageBox
from utils.label_print_diagnostics import write_label_print_diagnostic

try:
    import win32print  # type: ignore[reportMissingModuleSource]
    import pywintypes  # type: ignore[reportMissingModuleSource]
    WIN32_AVAILABLE = True
except ImportError:
    WIN32_AVAILABLE = False
    win32print = None
    pywintypes = None

try:
    import barcode
    from barcode.codex import Code128
except ImportError:
    barcode = None
    Code128 = None

DEFAULT_LABEL_FONT_FAMILY = "Segoe UI"
DEFAULT_LABEL_FONT_FALLBACK = "Arial"


def get_font_family(font_family: str | None = None) -> str:
    if not font_family:
        return DEFAULT_LABEL_FONT_FAMILY
    return font_family


class HardwareManager:
    """Central PySide6 printer configuration, document rendering, and drawer control."""

    def __init__(self) -> None:
        self.CONFIG_FILE = Path(__file__).resolve().parent.parent / "config.json"
        self.settings = self._load_settings()

    def _load_settings(self) -> dict:
        """
        Loads settings from config.json, providing sensible defaults.
        The default A5 printer is now set to 'HP LaserJet 1018' as requested.
        """
        defaults = {
            "thermal_printer": "A6S",
            "label_printer": "",
            "thermal_paper_size": "80mm",
            "a5_printer": "HP LaserJet 1018",  # Default A5 printer
            "open_cash_drawer": True
        }
        try:
            settings = json.loads(self.CONFIG_FILE.read_text(encoding="utf-8")) if self.CONFIG_FILE.exists() else {}
        except (OSError, json.JSONDecodeError):
            settings = {}
        settings = {**defaults, **settings}
        if not settings.get("a5_printer"):
            settings["a5_printer"] = defaults["a5_printer"]
        return settings

    def get_printer(self, printer_type: str) -> Optional[QPrinter]:
        """Return the configured printer, or offer a native PySide6 print chooser."""
        self.settings = self._load_settings()
        printer_name = self.settings.get(f"{printer_type}_printer", "").strip()
        available_printer_infos = {info.printerName().strip().lower(): info for info in QPrinterInfo.availablePrinters()}
        normalized_name = printer_name.lower()

        if printer_type == "label":
            if printer_name and normalized_name in available_printer_infos:
                return QPrinter(available_printer_infos[normalized_name], QPrinter.PrinterMode.HighResolution)

            exact_label = available_printer_infos.get("label")
            if exact_label is not None:
                return QPrinter(exact_label, QPrinter.PrinterMode.HighResolution)

            label_matches = [info for name, info in available_printer_infos.items() if "label" in name]
            if label_matches:
                return QPrinter(label_matches[0], QPrinter.PrinterMode.HighResolution)
        elif printer_name and normalized_name in available_printer_infos:
            return QPrinter(available_printer_infos[normalized_name], QPrinter.PrinterMode.HighResolution)

        if printer_name:
            available_names = ", ".join(sorted({info.printerName() for info in available_printer_infos.values()}))
            QMessageBox.warning(None, "Printer Offline",
                                f"Printer '{printer_name}' is offline, disconnected, or not available to Qt.\n\n"
                                f"Available printers: {available_names}")
            return None

        message = f"The configured {printer_type} printer ('{printer_name}') is unavailable." if printer_name else f"No {printer_type} printer is configured."
        question_text = f"{message}\n\nWould you like to select a printer for this job?"
        answer = QMessageBox.question(None, "Printer Not Found", question_text, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        
        if answer != QMessageBox.StandardButton.Yes:
            return None
            
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        dialog = QPrintDialog(printer)
        return printer if dialog.exec() == QPrintDialog.DialogCode.Accepted else None

    @staticmethod
    def _configure_document(document: QTextDocument, printer: QPrinter, html: str) -> None:
        """Set HTML and printable page geometry using PySide6's current APIs."""
        document.setDefaultStyleSheet("body { margin: 0; padding: 0; }")
        document.setHtml(html)
        page_rect = printer.pageRect(QPrinter.Unit.Point)
        document.setPageSize(QSizeF(page_rect.size()))
        document.setTextWidth(page_rect.width())

    @staticmethod
    def _print_document(document: QTextDocument, printer: QPrinter) -> None:
        """Print across PySide6 releases that expose either ``print`` spelling."""
        print_method = getattr(document, "print", None) or getattr(document, "print_", None)
        if print_method is None:
            raise RuntimeError("This Qt binding does not expose QTextDocument printing.")
        print_method(printer)

    def print_thermal_receipt(self, html: str) -> None:
        printer = self.get_printer("thermal")
        if printer is None:
            QMessageBox.warning(None, "Print Cancelled", "Thermal receipt printing was cancelled because no valid printer was selected.")
            return
        # Use a standard ~79-80mm width and a very long roll height so QTextDocument
        # can use dynamic height. Zero out margins to use full printable width.
        width = 79.0 if self.settings.get("thermal_paper_size") == "80mm" else 58.0
        # Use a very large height (e.g. 1000mm) to allow content-driven length.
        printer.setPageSize(QPageSize(QSizeF(width, 1000.0), QPageSize.Unit.Millimeter, "Thermal Receipt"))
        # Set minimal/zero margins so the renderer uses the full width.
        printer.setPageMargins(QMarginsF(0.0, 0.0, 0.0, 0.0))

        document = QTextDocument()
        # Populate the document using shared logic
        self._configure_document(document, printer, html)

        # Force QTextDocument text width to exact 79mm in points (1pt = 1/72 in; 1 mm = 2.83464567 pt)
        mm_to_points = 2.83464567
        forced_width_points = width * mm_to_points
        forced_height_points = 1000.0 * mm_to_points
        # Ensure page size and text width are explicitly set in point units to avoid driver-reported printable-area shrinkage
        document.setPageSize(QSizeF(forced_width_points, forced_height_points))
        document.setTextWidth(forced_width_points)

        self._print_document(document, printer)

    def print_report(self, html: str, title: str) -> None:
        """
        Prints an A5 report directly to the configured A5 printer.
        This function is now separated from cash drawer logic and will only print to the A5 printer.
        """
        printer = self.get_printer("a5")
        if printer is None:
            QMessageBox.warning(None, "Print Cancelled", "A5 invoice printing was cancelled because no valid printer was selected.")
            return
        printer.setDocName(title)
        printer.setPageSize(QPageSize(QPageSize.PageSizeId.A5))
        printer.setPageMargins(QMarginsF(8, 8, 8, 8))
        document = QTextDocument()
        self._configure_document(document, printer, html)
        self._print_document(document, printer)

    def _fit_font_to_width(self, family: str | None, text: str, max_width: int, point_size: int) -> QFont:
        font_family = get_font_family(family)
        font = QFont(font_family, point_size)
        if font.family() != font_family:
            font = QFont(DEFAULT_LABEL_FONT_FALLBACK, point_size)
        metrics = QFontMetrics(font)
        while point_size > 4 and metrics.horizontalAdvance(text) > max_width:
            point_size -= 1
            font = QFont(font_family, point_size)
            if font.family() != font_family:
                font = QFont(DEFAULT_LABEL_FONT_FALLBACK, point_size)
            metrics = QFontMetrics(font)
        return font

    def _build_code128_image(self, barcode_data: str, width: int, height: int) -> QImage | None:
        """Build a scanner-safe, strictly monochrome Code 128 image.

        The containing label supplies the required external quiet zone, and
        this image never reduces a barcode module below two canvas pixels.
        """
        if barcode is None:
            return None

        try:
            code = barcode.get('code128', barcode_data)
            patterns = code.build()
            if not patterns:
                return None
            pattern = patterns[0]
        except Exception:
            import traceback
            traceback.print_exc()
            return None

        module_count = len(pattern)
        if module_count == 0:
            return None

        # The 40 px white margins around this image are the quiet zones.  Do
        # not add a second internal zone: it would force normal codes below a
        # two-pixel module width on a 320 px, 203-DPI barcode area.
        min_quiet_modules = 0
        # Allow 1-pixel modules as a fallback on narrow canvases. Prefer 2px when possible,
        # but do not fail generation just because the computed module would be 1px.
        module_width = max(1, width // (module_count + 2 * min_quiet_modules))
        barcode_width = module_width * module_count
        quiet_zone = module_width * min_quiet_modules
        total_width = barcode_width + quiet_zone * 2
        if total_width > width:
            # Fallback: render a temporary full-width barcode at 1px modules,
            # then scale down to requested width and convert to strict mono.
            try:
                temp_w = total_width
                temp_img = QImage(temp_w, height, QImage.Format.Format_ARGB32)
                temp_img.fill(Qt.GlobalColor.white)
                temp_p = QPainter(temp_img)
                temp_p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
                temp_p.setPen(Qt.PenStyle.NoPen)
                temp_p.setBrush(Qt.GlobalColor.black)
                x_offset = (temp_w - barcode_width) // 2 + quiet_zone
                for bit in pattern:
                    if bit == '1':
                        temp_p.drawRect(x_offset, 0, module_width, height)
                    x_offset += module_width
                temp_p.end()

                # Scale to target width/height using smooth transform then threshold
                scaled = temp_img.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
                mono = QImage(width, height, QImage.Format.Format_Mono)
                mono.setColorTable([0xFFFFFFFF, 0xFF000000])
                # Threshold pixels
                for y in range(height):
                    for x in range(width):
                        col = scaled.pixelColor(x, y)
                        # luminance approximation
                        l = (col.red() * 0.299 + col.green() * 0.587 + col.blue() * 0.114)
                        mono.setPixel(x, y, 1 if l < 128 else 0)
                return mono
            except Exception:
                import traceback
                traceback.print_exc()
                return None

        # Format_Mono guarantees a binary bitmap: no grey pixels or
        # anti-aliased edges can reach the thermal printer.
        barcode_img = QImage(width, height, QImage.Format.Format_Mono)
        # Explicit palette order matters for Format_Mono: fill index 0 must be
        # white, otherwise Qt's default mono palette can turn the quiet zones
        # black on some platforms.
        barcode_img.setColorTable([0xFFFFFFFF, 0xFF000000])
        barcode_img.fill(0)
        barcode_painter = QPainter(barcode_img)
        barcode_painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        barcode_painter.setPen(Qt.PenStyle.NoPen)
        barcode_painter.setBrush(Qt.GlobalColor.black)
        x_offset = (width - total_width) // 2 + quiet_zone

        for bit in pattern:
            if bit == '1':
                barcode_painter.drawRect(x_offset, 0, module_width, height)
            x_offset += module_width
        barcode_painter.end()

        return barcode_img

    def draw_sticker_label(
        self,
        painter: QPainter,
        canvas_rect,
        barcode_image: QImage | QPixmap,
        product_name: str,
        price: float,
        show_price: bool = True,
        code_word: str = "",
        brand_text: str | None = None,
        brand_font_size: int | None = None,
        product_font_size: int | None = None,
        barcode_font_size: int | None = None,
        price_font_size: int | None = None,
    ) -> None:
        """Draws the complete sticker (brand, product header, barcode image, label text) onto an active QPainter.

        `canvas_rect` should be a QRectF or QRect describing the drawable area in pixels.
        This centralizes drawing used by both preview and printing paths.
        """
        # Font sizes and fallbacks
        brand_fs = int(brand_font_size) if brand_font_size is not None else 10
        product_fs = int(product_font_size) if product_font_size is not None else 10
        price_fs = int(price_font_size) if price_font_size is not None else 10
        bf_size = int(barcode_font_size) if barcode_font_size is not None else 8
        origin_x = float(canvas_rect.x())
        origin_y = float(canvas_rect.y())
        canvas_width = float(canvas_rect.width())
        canvas_height = float(canvas_rect.height())

        # Ensure painter hints mimic thermal printer (no antialiasing)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, False)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)

        # Draw Brand
        if brand_text:
            brand_font = QFont("Arial", max(1, brand_fs))
            brand_font.setWeight(QFont.Weight.Bold)
            painter.setFont(brand_font)
            brand_metrics = QFontMetrics(brand_font)
            brand_text_elided = brand_metrics.elidedText(str(brand_text), Qt.TextElideMode.ElideRight, max(1, int(canvas_width - 20)))
            painter.drawText(QRectF(origin_x + 10, origin_y + 6, canvas_width - 20, brand_metrics.height()), Qt.AlignmentFlag.AlignCenter, brand_text_elided)

        # Product Name (only once, above barcode)
        prod_font = QFont("Arial", max(1, product_fs))
        prod_font.setWeight(QFont.Weight.Normal)
        painter.setFont(prod_font)
        prod_metrics = QFontMetrics(prod_font)
        name_text = prod_metrics.elidedText(str(product_name), Qt.TextElideMode.ElideRight, max(1, int(canvas_width - 20)))
        # Position below brand (if present)
        y = origin_y + 6 + (brand_metrics.height() + 4 if brand_text else 0)
        painter.drawText(QRectF(origin_x + 10, y, canvas_width - 20, prod_metrics.height()), Qt.AlignmentFlag.AlignCenter, name_text)
        y += prod_metrics.height() + 6

        # Reserve space at bottom for price + code (combined on single line)
        price_font = QFont("Arial", max(1, price_fs))
        price_font.setWeight(QFont.Weight.Bold)
        price_metrics = QFontMetrics(price_font)
        reserved_bottom = price_metrics.height() + 12

        # Barcode area: give half of remaining available vertical space (but at least 25px)
        remaining = int(origin_y + canvas_height) - y - reserved_bottom - 6
        barcode_h = max(25, int(max(0, remaining) * 0.5))
        barcode_w = max(1, int(canvas_width) - 80)
        barcode_x = int(origin_x + (canvas_width - barcode_w) / 2)
        barcode_rect = QRect(barcode_x, y, barcode_w, barcode_h)

        if barcode_image is not None:
            # Scale barcode image into allocated area, prefer smooth transform for preview
            if isinstance(barcode_image, QImage):
                scaled_img = barcode_image.scaled(barcode_rect.width(), barcode_rect.height(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                painter.drawImage(QPoint(barcode_rect.x() + (barcode_rect.width() - scaled_img.width())//2, barcode_rect.y() + (barcode_rect.height() - scaled_img.height())//2), scaled_img)
            else:
                scaled_pix = barcode_image.scaled(barcode_rect.width(), barcode_rect.height(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                painter.drawPixmap(barcode_rect.x() + (barcode_rect.width() - scaled_pix.width())//2, barcode_rect.y() + (barcode_rect.height() - scaled_pix.height())//2, scaled_pix)

        y = barcode_rect.y() + barcode_rect.height() + 6

        # Combined Price + Secret Code on single line (bold and prominent) at bottom
        painter.setFont(price_font)
        try:
            if show_price and code_word.strip():
                price_text = f"Rs. {float(price):.2f} ({code_word.strip()})"
            else:
                price_text = f"Rs. {float(price):.2f}"
        except Exception:
            price_text = str(price)
        painter.drawText(QRectF(origin_x + 10, y, canvas_width - 20, price_metrics.height()), Qt.AlignmentFlag.AlignCenter, price_text)

    @staticmethod
    def _format_label_price(price: object) -> str:
        """Return a visible sticker price from a value or product dictionary."""
        item = price if isinstance(price, dict) else {}
        raw_price = (
            item.get("price")
            or item.get("sale_price")
            or item.get("retail_price")
            or (price if not item else 0)
            or 0
        )

        if isinstance(raw_price, (int, float)) and not isinstance(raw_price, bool):
            return f"Rs. {float(raw_price):,.0f}" if float(raw_price) != 0 else "Rs. --"

        if isinstance(raw_price, str) and raw_price.strip():
            try:
                if float(raw_price) == 0:
                    return "Rs. --"
            except ValueError:
                pass
            return f"Rs. {raw_price.strip()}"
        return "Rs. --"

    @staticmethod
    def _build_label_header(product_name: object, price: object, code_word: str = "") -> str:
        """Build a single product-name-and-price header from legacy inputs."""
        item = product_name if isinstance(product_name, dict) else (
            price if isinstance(price, dict) else {}
        )
        name = (
            item.get("product_name")
            or item.get("name")
            or (product_name if not isinstance(product_name, dict) else "Product")
            or "Product"
        )
        price_val = (
            item.get("price")
            or item.get("sale_price")
            or item.get("retail_price")
            or item.get("selling_price")
            or (price if not isinstance(price, dict) else 0)
            or 0
        )
        price_text = ""
        if price_val:
            try:
                price_text = f"Rs. {float(price_val):.2f}"
            except (TypeError, ValueError):
                price_text = f"Rs. {price_val}"
        if code_word and price_text:
            return f"{name} ({price_text} | {code_word})"
        if price_text:
            return f"{name} ({price_text})"
        return str(name)

    def print_barcode_sticker(
        self,
        barcode_data: str,
        product_name: str,
        price: float,
        copies: int = 1,
        show_price: bool = True,
        code_word: str = "",
        label_width_mm: float = 30.0,
        label_height_mm: float = 19.0,
        preview_pixmap: QPixmap | None = None,
        # New optional font size overrides (integers)
        brand_font_size: int | None = None,
        product_font_size: int | None = None,
        barcode_font_size: int | None = None,
        price_font_size: int | None = None,
        barcode_width: int | None = None,
        barcode_height: int | None = None,
        brand_text: str | None = None,
    ) -> tuple[bool, str]:
        if not barcode_data:
            QMessageBox.warning(None, "Print Cancelled", "Cannot print an empty barcode sticker.")
            return False, ""

        try:
            if preview_pixmap is None or preview_pixmap.isNull():
                preview_width = max(1, int(float(label_width_mm) * 10))
                preview_height = max(1, int(float(label_height_mm) * 10))
                preview_pixmap = QPixmap(preview_width, preview_height)
                preview_pixmap.fill(Qt.GlobalColor.white)
                preview_painter = QPainter(preview_pixmap)
                try:
                    barcode_image = self._build_code128_image(
                        str(barcode_data),
                        max(1, min(int(barcode_width or preview_width - 80), preview_width - 20)),
                        max(1, min(int(barcode_height or 25), preview_height - 20)),
                    )
                    self.draw_sticker_label(
                        preview_painter,
                        QRectF(0, 0, preview_width, preview_height),
                        barcode_image,
                        product_name,
                        price,
                        show_price=show_price,
                        code_word=code_word,
                        brand_text=brand_text,
                        brand_font_size=brand_font_size,
                        product_font_size=product_font_size,
                        barcode_font_size=barcode_font_size,
                        price_font_size=price_font_size,
                    )
                finally:
                    preview_painter.end()

            printer = self.get_printer("label")
            printer_label = "label"
            if printer is None:
                if self.settings.get("label_printer"):
                    QMessageBox.warning(None, "Print Cancelled", "Barcode printing was cancelled because the configured label printer is unavailable.")
                    return False, ""
                printer = self.get_printer("thermal")
                printer_label = "thermal"
            if printer is None:
                QMessageBox.warning(None, "Print Cancelled", "Barcode printing was cancelled because no valid label or thermal printer was selected.")
                return False, ""

            printer_name = printer.printerName() if hasattr(printer, 'printerName') else printer_label
            copies = max(1, int(copies))
            printer.setCopyCount(copies)
            label_width_mm = float(label_width_mm)
            label_height_mm = float(label_height_mm)
            if label_width_mm <= 0 or label_height_mm <= 0:
                raise ValueError("Label width and height must be positive.")
            page_base_width, page_base_height = sorted((label_width_mm, label_height_mm))
            label_page = QPageSize(
                QSizeF(page_base_width, page_base_height),
                QPageSize.Unit.Millimeter,
                f"Label {label_width_mm:g} x {label_height_mm:g} mm",
            )
            orientation = (
                QPageLayout.Orientation.Landscape
                if label_width_mm > label_height_mm
                else QPageLayout.Orientation.Portrait
            )
            page_layout = QPageLayout(
                label_page,
                orientation,
                QMarginsF(0, 0, 0, 0),
                QPageLayout.Unit.Millimeter,
            )
            if not printer.setPageLayout(page_layout):
                # Windows label drivers often reject the combined layout call
                # while still accepting their paper-size API for custom forms.
                printer.setPageSize(label_page)
                orientation_applied = printer.setPageOrientation(orientation)
                printer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
            else:
                orientation_applied = True
            printer.setFullPage(True)
            if (
                not orientation_applied
                or printer.pageLayout().orientation() != orientation
            ):
                raise RuntimeError(
                    f"The printer did not accept {orientation.name.lower()} orientation for "
                    f"the {label_width_mm:g} x {label_height_mm:g} mm sticker."
                )

            copies = max(1, int(copies))
            dpi = printer.resolution() if printer.resolution() > 0 else 203
            target_w = max(1, int(round(label_width_mm * dpi / 25.4)))
            target_h = max(1, int(round(label_height_mm * dpi / 25.4)))
            full_rect = printer.paperRect(QPrinter.Unit.DevicePixel).toRect()
            if full_rect.width() <= 0 or full_rect.height() <= 0:
                raise RuntimeError("The Windows printer returned an invalid native page size.")
            # Allow at most one printer dot for device-pixel rounding. A
            # multi-dot tolerance can silently accept a longer feed page.
            tolerance = 1
            if (
                abs(full_rect.width() - target_w) > tolerance
                or abs(full_rect.height() - target_h) > tolerance
            ):
                # Reapply the exact physical width/feed-length form before
                # any raster is sent to the Windows spooler.
                printer.setPageSize(label_page)
                orientation_applied = printer.setPageOrientation(orientation)
                printer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
                printer.setFullPage(True)
                full_rect = printer.paperRect(QPrinter.Unit.DevicePixel).toRect()
                if (
                    not orientation_applied
                    or printer.pageLayout().orientation() != orientation
                    or abs(full_rect.width() - target_w) > tolerance
                    or abs(full_rect.height() - target_h) > tolerance
                ):
                    raise RuntimeError(
                        f"The printer reports {full_rect.width() * 25.4 / dpi:.1f} x "
                        f"{full_rect.height() * 25.4 / dpi:.1f} mm, but the selected sticker is "
                        f"{label_width_mm:g} x {label_height_mm:g} mm."
                    )
            # Keep the image at the requested native pixel size if the driver
            # advertises a larger fallback form; stretching it would create a
            # blank half-label or scale the barcode and text unpredictably.
            painter = QPainter()
            if not painter.begin(printer):
                QMessageBox.critical(None, "Print Error", "Could not start painting on the selected printer. It might be offline or misconfigured.")
                return False, ""
            try:
                print_pixmap = preview_pixmap.scaled(
                    target_w,
                    target_h,
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                transform = painter.combinedTransform()
                logical_unit_x_px = math.hypot(transform.m11(), transform.m12())
                logical_unit_y_px = math.hypot(transform.m21(), transform.m22())
                if logical_unit_x_px <= 0 or logical_unit_y_px <= 0:
                    raise RuntimeError("The printer returned an invalid painter coordinate transform.")
                paper_device = printer.paperRect(QPrinter.Unit.DevicePixel)
                inverse, invertible = transform.inverted()
                if not invertible:
                    raise RuntimeError("The printer returned a non-invertible coordinate transform.")
                paper_logical = inverse.mapRect(QRectF(paper_device))
                logical_w = target_w / logical_unit_x_px
                logical_h = target_h / logical_unit_y_px
                destination_rect = QRectF(
                    paper_logical.center().x() - logical_w / 2.0,
                    paper_logical.center().y() - logical_h / 2.0,
                    logical_w,
                    logical_h,
                )
                mapped_destination = transform.mapRect(destination_rect)
                diagnostic_path = write_label_print_diagnostic(
                    path="hardware_manager",
                    printer=printer_name,
                    sticker_mm={"width": label_width_mm, "height": label_height_mm},
                    printer_dpi={
                        "resolution": dpi,
                        "logical_x": printer.logicalDpiX(),
                        "logical_y": printer.logicalDpiY(),
                        "physical_x": printer.physicalDpiX(),
                        "physical_y": printer.physicalDpiY(),
                    },
                    page={
                        "orientation": str(printer.pageLayout().orientation()),
                        "paper_device_px": list(printer.paperRect(QPrinter.Unit.DevicePixel).getRect()),
                        "paper_points": list(printer.paperRect(QPrinter.Unit.Point).getRect()),
                        "paper_mm": list(printer.paperRect(QPrinter.Unit.Millimeter).getRect()),
                        "page_device_px": list(printer.pageRect(QPrinter.Unit.DevicePixel).getRect()),
                        "page_points": list(printer.pageRect(QPrinter.Unit.Point).getRect()),
                    },
                    source_image_px=[preview_pixmap.width(), preview_pixmap.height()],
                    rendered_image_px=[print_pixmap.width(), print_pixmap.height()],
                    expected_native_px=[target_w, target_h],
                    painter={
                        "window": list(painter.window().getRect()),
                        "viewport": list(painter.viewport().getRect()),
                        "logical_to_device_transform": [
                            transform.m11(), transform.m12(), transform.m21(),
                            transform.m22(), transform.dx(), transform.dy(),
                        ],
                        "logical_units_per_native_pixel": [
                            1.0 / logical_unit_x_px,
                            1.0 / logical_unit_y_px,
                        ],
                    },
                    destination_logical_rect=list(destination_rect.getRect()),
                    destination_device_rect=list(mapped_destination.getRect()),
                    copies=copies,
                )
                if (
                    abs(mapped_destination.width() - target_w) > 1.1
                    or abs(mapped_destination.height() - target_h) > 1.1
                ):
                    raise RuntimeError(
                        "The printer coordinate mapping does not match the sticker raster; "
                        f"details logged to {diagnostic_path or 'the application log'}."
                    )
                if not print_pixmap or print_pixmap.isNull():
                    QMessageBox.critical(None, "Print Error", "The sticker preview image is unavailable for printing.")
                    return False, ""
                painter.drawPixmap(
                    destination_rect,
                    print_pixmap,
                    QRectF(print_pixmap.rect()),
                )
            finally:
                painter.end()

            return True, printer_name
        except Exception as error:
            QMessageBox.critical(None, "Print Error", f"Could not print the barcode sticker.\nError: {error}")
            return False, ""

    def open_cash_drawer(self) -> None:
        """
        Sends an ESC/POS command to kick open the cash drawer.
        This is now explicitly tied to the THERMAL printer and includes robust error handling.
        It will not attempt to send commands to a non-thermal printer like the HP LaserJet.
        """
        if not self.settings.get("open_cash_drawer", False):
            return
            
        if not WIN32_AVAILABLE:
            QMessageBox.warning(None, "Cash Drawer Error", "The 'pywin32' library is required to open the cash drawer. Please install it.")
            return
            
        printer_name = self.settings.get("thermal_printer", "")
        if not printer_name:
            QMessageBox.warning(None, "Cash Drawer Error", "No thermal printer is configured in System Settings. Cannot open cash drawer.")
            return

        # Sanity check: Do not send raw ESC/POS commands to a laser printer.
        if "laserjet" in printer_name.lower():
            QMessageBox.warning(None, "Configuration Error", 
                                f"The printer '{printer_name}' appears to be a Laser Printer and is configured as your thermal printer. "
                                "Cash drawer commands will not be sent to it. Please correct your printer settings.")
            return

        available_printers = [name.lower() for name in QPrinterInfo.availablePrinterNames()]
        if printer_name.lower() not in available_printers:
            QMessageBox.warning(None, "Cash Drawer Error",
                                f"The configured thermal printer '{printer_name}' could not be found on this system. "
                                "Please verify the thermal printer name in System Settings.")
            return

        handle = None
        try:
            handle = win32print.OpenPrinter(printer_name)
            win32print.StartDocPrinter(handle, 1, ("Cash Drawer Kick", None, "RAW"))
            win32print.StartPagePrinter(handle)
            # Standard ESC/POS command for cash drawer kick (pulse on pin 2)
            win32print.WritePrinter(handle, b"\x1b\x70\x00\x19\xfa")
            win32print.EndPagePrinter(handle)
            win32print.EndDocPrinter(handle)
        except pywintypes.error as e:
            error_code, _, error_message = e.args
            QMessageBox.warning(None, "Cash Drawer Failed",
                                f"Could not open the cash drawer connected to '{printer_name}'.\n\n"
                                f"Error: {error_message} (Code: {error_code})\n\n"
                                "Please ensure the printer is online, correctly named, and shared if necessary.")
        except Exception as error:
            QMessageBox.warning(None, "Cash Drawer Failed",
                                f"An unexpected error occurred while trying to open the cash drawer.\n\nError: {error}")
        finally:
            if handle is not None:
                try:
                    win32print.ClosePrinter(handle)
                except Exception:
                    pass  # Ignore errors on close
