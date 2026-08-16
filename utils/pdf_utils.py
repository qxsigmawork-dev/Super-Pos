from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSizeF, QMarginsF
from PySide6.QtGui import QPageSize, QTextDocument, QPageLayout
from PySide6.QtPrintSupport import QPrinter


def _resolve_page_size(page_size: str | QPageSize | None) -> QPageSize:
    """Return a QPageSize for the requested paper size across PySide6 versions."""
    if isinstance(page_size, QPageSize):
        return page_size

    normalized = (page_size or "a5").lower()
    if normalized == "a4":
        return QPageSize(QPageSize.PageSizeId.A4)
    if normalized == "a5":
        return QPageSize(QPageSize.PageSizeId.A5)
    return QPageSize(QPageSize.PageSizeId.A5)


def render_html_to_printer(html_content: str, printer: QPrinter, title: str = "Document", margin_mm: float = 8.0) -> QTextDocument:
    """Render HTML content to a QPrinter using crisp A5-safe styling and QTextDocument."""
    printer.setCreator("Super Stationers & Sports")
    printer.setDocName(title or "Document")
    printer.setPageMargins(QMarginsF(margin_mm, margin_mm, margin_mm, margin_mm))

    document = QTextDocument()
    document.setDocumentMargin(0)
    document.setDefaultStyleSheet("""
        body {
            font-family: 'Segoe UI', Arial, sans-serif;
            color: #21102e;
            margin: 0;
            padding: 0;
            font-size: 10pt;
            line-height: 1.35;
        }
        h1, h2, h3 { margin: 0 0 6px 0; color: #5a189a; }
        .muted { color: #6d5876; }
        .card {
            border: 1px solid #5a189a;
            background: #f8f2ff;
            padding: 10px 12px;
            border-radius: 6px;
            margin: 10px 0 12px 0;
        }
        table {
            width: 100%;
            border-collapse: collapse;
            font-size: 9pt;
        }
        th, td {
            border: 1px solid #5a189a;
            padding: 6px 8px;
            text-align: left;
            vertical-align: top;
        }
        th {
            background: #5a189a;
            color: #ffffff;
            font-weight: 700;
        }
        .summary {
            border: 1px solid #5a189a;
            background: #f4edfa;
            padding: 10px 12px;
            margin-top: 12px;
            font-weight: 700;
        }
        .footer {
            margin-top: 18px;
            padding-top: 10px;
            border-top: 1px solid #c8b2dc;
            color: #6d5876;
            font-size: 9pt;
        }
    """)
    document.setHtml(html_content)
    document.setPageSize(QSizeF(printer.pageRect(QPrinter.Unit.Point).size()))
    document.setTextWidth(printer.pageRect(QPrinter.Unit.Point).width())
    document.print_(printer)
    return document


def export_html_to_pdf(html_content: str, output_path: str | Path, title: str = "Document", page_size: str | QPageSize | None = "a5") -> str:
    """Export styled HTML content as a crisp PDF using A5/A4 page metrics."""
    output_path = Path(output_path)
    if output_path.suffix.lower() != ".pdf":
        output_path = output_path.with_suffix(".pdf")

    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setOutputFileName(str(output_path))
    # Use QPageLayout to ensure margins and page size use millimeter units
    page_layout = printer.pageLayout()
    page_layout.setUnits(QPageLayout.Unit.Millimeter)
    page_layout.setPageSize(_resolve_page_size(page_size))
    page_layout.setMargins(QMarginsF(8, 8, 8, 8))
    printer.setPageLayout(page_layout)
    printer.setResolution(300)
    printer.setCreator("Super Stationers & Sports")
    printer.setDocName(title or "Document")

    render_html_to_printer(html_content, printer, title=title, margin_mm=8.0)
    return str(output_path)
