"""Windows-native receipt printing helpers.

The service deliberately uses Qt's native printer backend so each successful
render is submitted to the Windows Print Spooler rather than being silently
discarded by a preview or file output path.
"""
from __future__ import annotations

import logging
import traceback

from PySide6.QtCore import QMarginsF, QSizeF
from PySide6.QtGui import QPageLayout, QPageSize, QPainter, QTextDocument
from PySide6.QtPrintSupport import QPrinter, QPrinterInfo


logger = logging.getLogger(__name__)

THERMAL_RECEIPT_WIDTH_MM = 80.0
THERMAL_RECEIPT_HEIGHT_MM = 3276.0
# Keep the draw area within the physical printable width of the thermal paper.
# A scale above 1.0 pushes content past the right edge on many Windows drivers.
THERMAL_RECEIPT_OUTPUT_X_SCALE = 1.0


def print_thermal_receipt(html_content: str, target_printer_name: str = "") -> tuple[bool, str]:
    """Submit an HTML receipt to the Windows Print Spooler.

    A requested thermal printer is mandatory: a missing/offline target never
    falls back to the Windows default (which may be a label printer).
    """
    try:
        available_printers = list(QPrinterInfo.availablePrinters())
        available_names = [
            (info.printerName() or "").strip()
            for info in available_printers
            if (info.printerName() or "").strip()
        ]
        logger.info("Windows printers available: %s", available_names)
        print(f"[THERMAL PRINT] Available Windows printers: {available_names}")

        requested_name = (target_printer_name or "").strip()
        target_info = next(
            (info for info in available_printers
             if (info.printerName() or "").strip().casefold() == requested_name.casefold()),
            None,
        ) if requested_name else None

        if target_info is None and requested_name:
            target_info = next(
                (info for info in available_printers
                 if requested_name.casefold() in (info.printerName() or "").strip().casefold()),
                None,
            )

        if target_info is None:
            message = (
                "Thermal printer is not configured. Select a thermal printer in Settings."
                if not requested_name else
                f"Printer {requested_name} not found in Windows."
            )
            logger.error(message)
            print(f"[THERMAL PRINT] ERROR: {message}")
            return False, message

        target_name = (target_info.printerName() or "").strip()
        printer_state = target_info.state() if hasattr(target_info, "state") else None
        if not target_name or "error" in str(printer_state).casefold() or "aborted" in str(printer_state).casefold():
            message = (
                f"Thermal printer '{requested_name}' nahi mila! Windows Settings mein "
                "printer ka connection check karein."
            )
            logger.error(message)
            print(f"[THERMAL PRINT] ERROR: {message}")
            return False, message
        logger.info("Using requested Windows printer: %s", target_name)
        print(f"[THERMAL PRINT] Using requested printer: {target_name}")

        # QPrinter(QPrinterInfo, ...) selects the native Windows spooler target.
        printer = QPrinter(target_info, QPrinter.PrinterMode.ScreenResolution)
        receipt_page_size = QPageSize(
            QSizeF(THERMAL_RECEIPT_WIDTH_MM, THERMAL_RECEIPT_HEIGHT_MM),
            QPageSize.Unit.Millimeter,
            "80x3276mm Thermal Receipt",
        )
        receipt_page_layout = QPageLayout(
            receipt_page_size,
            QPageLayout.Orientation.Portrait,
            QMarginsF(0, 0, 0, 0),
            QPageLayout.Unit.Millimeter,
        )
        printer.setPageSize(QPageSize(QSizeF(80, 250), QPageSize.Millimeter))
        printer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Millimeter)
        printer.setPageLayout(QPageLayout(
            QPageSize(QSizeF(80, 250), QPageSize.Millimeter),
            QPageLayout.Orientation.Portrait,
            QMarginsF(0, 0, 0, 0),
            QPageLayout.Millimeter,
        ))
        printer.setFullPage(True)
        printer.setOutputFormat(QPrinter.OutputFormat.NativeFormat)
        document = QTextDocument()
        document.setHtml(html_content)
        page_rect = printer.pageRect(QPrinter.Unit.Point)
        paper_rect = printer.paperRect(QPrinter.Unit.Point)
        document.setPageSize(page_rect.size())
        try:
            width = printer.pageLayout().paintRectPixels(printer.resolution()).width()
            if isinstance(width, (int, float)):
                safe_width = max(1.0, float(width) * 0.90)
                document.setTextWidth(safe_width)
            else:
                safe_width = max(1.0, float(page_rect.width()) * 0.90)
                document.setTextWidth(safe_width)
        except Exception:
            safe_width = max(1.0, float(page_rect.width()) * 0.90)
            document.setTextWidth(safe_width)
        logger.info(
            "Thermal printer rects for %s: page_pt=%s paper_pt=%s output_x_scale=%.2f",
            target_name,
            page_rect,
            paper_rect,
            THERMAL_RECEIPT_OUTPUT_X_SCALE,
        )
        print(
            "[THERMAL PRINT] Page rect:",
            page_rect,
            "Paper rect:",
            paper_rect,
            f"Output X scale: {THERMAL_RECEIPT_OUTPUT_X_SCALE:.2f}",
        )

        painter = QPainter(printer)
        if not painter.isActive():
            message = (
                f"Windows Print Spooler could not start a job for '{target_name}'. "
                "Check that the printer is online and the Print Spooler service is running."
            )
            logger.error(message)
            print(f"[THERMAL PRINT] ERROR: {message}")
            return False, message

        try:
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, False)
            painter.scale(THERMAL_RECEIPT_OUTPUT_X_SCALE, 1.0)
            document.drawContents(painter)
        finally:
            painter.end()

        message = f"Receipt sent to {target_name}"
        logger.info(message)
        print(f"[THERMAL PRINT] {message}")
        return True, message
    except Exception as exc:
        message = f"Thermal print failed: {exc}"
        logger.exception("Thermal receipt print failed")
        print(f"[THERMAL PRINT] ERROR: {message}\n{traceback.format_exc()}")
        return False, message
