"""
Advanced printing services for SuperPOS using PySide6 QPrinter.
"""
import logging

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
            # 1. Initialize printer with appropriate resolution
            printer = QPrinter(QPrinter.PrinterMode.ScreenResolution if is_thermal else QPrinter.PrinterMode.HighResolution)
            
            # 2. Set printer name if specified
            if printer_name:
                printer.setPrinterName(printer_name)

            # 3. Configure page layout based on printer type
            if is_thermal:
                # Thermal Printer: 80mm Roll with minimal margins
                page_size = QPageSize(QSizeF(80, 297), QPageSize.Unit.Millimeter)
                # Minimal margins: 1mm left/right, 0mm top/bottom to save paper
                margins = QMarginsF(1, 0, 1, 0)
            else:
                # Standard A5 Size Print Setting
                page_size = QPageSize(QPageSize.A5)
                # A5 margins: 5mm on all sides
                margins = QMarginsF(5, 5, 5, 5)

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

            # 5. Prepare HTML document with proper text width
            document = QTextDocument()
            document.setDocumentMargin(0)
            document.setTextWidth(270)
            document.setHtml(html_content)

            # 6. Paint directly onto the printer surface to avoid right-side shift
            painter = QPainter(printer)
            try:
                document.drawContents(painter, QRectF(0, 0, 270, 3276))
            finally:
                painter.end()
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
