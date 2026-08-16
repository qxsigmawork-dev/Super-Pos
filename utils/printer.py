"""
Advanced printing services for SuperPOS using PySide6 QPrinter.
"""
import logging

from views.thermal_printer import load_thermal_layout_settings

try:
    from PySide6.QtPrintSupport import QPrinter
    from PySide6.QtGui import QTextDocument, QPageSize, QPageLayout, QPainter
    from PySide6.QtCore import QSizeF, QMarginsF, QRectF
except ImportError:
    from PyQt6.QtPrintSupport import QPrinter
    from PyQt6.QtGui import QTextDocument, QPageSize, QPageLayout, QPainter
    from PyQt6.QtCore import QSizeF, QMarginsF, QRectF

logger = logging.getLogger(__name__)

class SuperPOSPrinter:
    """
    Handles printing of HTML documents to thermal and A5 printers.
    """

    def __init__(self, parent=None):
        self.parent = parent

    def print_html(self, html_content, printer_name=None, is_thermal=False):
        """Print HTML content to specified printer (thermal or A5)."""
        try:
            # Use the printer's native/high resolution. ScreenResolution makes
            # device-unit geometry (such as the old 270px width) dependent on DPI.
            printer = QPrinter(QPrinter.PrinterMode.HighResolution)
            
            # 2. Set printer name if specified
            if printer_name:
                printer.setPrinterName(printer_name)

            # 3. Configure page layout based on printer type
            if is_thermal:
                # Use the same physical paper width as the receipt preview. A
                # full-page layout avoids the driver printable-rectangle being
                # mistaken for a screen/document width.
                thermal_layout = load_thermal_layout_settings()
                page_width_mm = thermal_layout["thermal_paper_width_mm"]
                page_size = QPageSize(QSizeF(page_width_mm, 1000), QPageSize.Unit.Millimeter)
            else:
                # Standard A5 Size Print Setting
                page_size = QPageSize(QPageSize.A5)

            # 4. Apply page layout
            layout = QPageLayout(
                page_size, 
                QPageLayout.Orientation.Portrait, 
                QMarginsF(0, 0, 0, 0), 
                QPageLayout.Unit.Millimeter
            )
            printer.setPageLayout(layout)
            printer.setFullPage(True)
            printer.setOutputFormat(QPrinter.NativeFormat)

            # 5. Render using the printer's page rectangle in points. Never use
            # printer dots/pixels as QTextDocument points: that mismatch squashes
            # an 80mm receipt into a narrow strip on high-DPI thermal drivers.
            document = QTextDocument()
            document.setDocumentMargin(0)
            document.setHtml(html_content)
            page_rect = printer.pageRect(QPrinter.Unit.Point)
            if is_thermal:
                page_width = thermal_layout["thermal_paper_width_mm"] * 72.0 / 25.4
                page_height = 1000.0 * 72.0 / 25.4
            else:
                page_width = float(page_rect.width())
                page_height = float(page_rect.height())
            document.setPageSize(QSizeF(page_width, page_height))
            document.setTextWidth(page_width)
            document.print_(printer)
            logger.info(f"Document printed successfully to {printer_name or 'default printer'}")
            
        except Exception as e:
            logger.error(f"Print error: {str(e)}")
            raise

    def print_thermal_receipt(self, html_content: str, printer_name: str = ""):
        """
        Prints a given HTML receipt to a thermal printer.
        
        Args:
            html_content: The HTML receipt content.
            printer_name: (Optional) The specific name of the thermal printer.
        """
        self.print_html(html_content, printer_name=printer_name, is_thermal=True)

    def print_a5_invoice(self, html_content: str, printer_name: str = ""):
        """
        Prints a given HTML invoice to a standard A5 printer.

        Args:
            html_content: The HTML invoice content.
            printer_name: (Optional) The specific name of the A5 printer.
        """
        self.print_html(html_content, printer_name=printer_name, is_thermal=False)

if __name__ == '__main__':
    # Example usage for testing
    app = QApplication([])

    # You would get this from the new html_templates.py module
    try:
        # Top-level execution (Main App & PyInstaller)
        from utils.html_templates import get_thermal_receipt_html, get_a5_invoice_html
    except ImportError:
        try:
            # Relative package execution
            from .html_templates import get_thermal_receipt_html, get_a5_invoice_html
        except ImportError:
            # Direct standalone file execution
            from html_templates import get_thermal_receipt_html, get_a5_invoice_html

    mock_invoice = {
        "invoice_no": "SS-000123",
        "customer_name": "Test Customer",
        "items": [
            {"name": "Some Book Title That is Quite Long", "quantity": 1, "price": 500.0, "total": 500.0},
            {"name": "Pen", "quantity": 10, "price": 20.0, "total": 200.0},
        ],
        "gross_total": 700.0,
        "cart_discount": 50.0,
        "net_total": 650.0,
    }

    thermal_html = get_thermal_receipt_html(mock_invoice)
    a5_html = get_a5_invoice_html(mock_invoice)

    printer = SuperPOSPrinter()

    # Test thermal print (will open a dialog)
    print("--- Testing Thermal Print ---")
    printer.print_thermal_receipt(thermal_html)

    # Test A5 print (will open a dialog)
    print("--- Testing A5 Print ---")
    printer.print_a5_invoice(a5_html)

    app.exec()
