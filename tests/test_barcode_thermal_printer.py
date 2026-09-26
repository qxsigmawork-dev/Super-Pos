import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtWidgets import QApplication
from PySide6.QtPrintSupport import QPrinterInfo, QPrinter
from PySide6.QtGui import QPageSize
from PySide6.QtCore import QSizeF

from views.barcode_generator_dialog import (
    BarcodeGeneratorDialog,
    StickerPreviewWidget,
    match_printer_page_size,
    STANDARD_STICKER_SIZES,
)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_standard_sticker_sizes_integrity():
    assert len(STANDARD_STICKER_SIZES) >= 12
    # Verify 30x19 and 50x25 are available
    labels = [s[0] for s in STANDARD_STICKER_SIZES]
    assert any("30 × 19" in l for l in labels)
    assert any("50 × 25" in l for l in labels)


def test_match_printer_page_size_with_label_printer(app):
    label_info = None
    for p in QPrinterInfo.availablePrinters():
        if p.printerName().lower() == "label":
            label_info = p
            break

    if not label_info:
        label_info = QPrinterInfo.defaultPrinter()

    # 30x19 should match driver's Small size or exact QPageSize
    ps_30_19 = match_printer_page_size(label_info, 30.0, 19.0)
    assert ps_30_19 is not None
    sz = ps_30_19.size(QPageSize.Unit.Millimeter)
    assert abs(sz.width() - 30.0) <= 2.5
    assert abs(sz.height() - 19.0) <= 2.5

    # 50x25 should match driver's 50mm x 20mm form (which has 25mm length)
    ps_50_25 = match_printer_page_size(label_info, 50.0, 25.0)
    assert ps_50_25 is not None
    sz = ps_50_25.size(QPageSize.Unit.Millimeter)
    assert abs(sz.width() - 50.0) <= 2.5
    assert abs(sz.height() - 25.0) <= 2.5


def test_barcode_dialog_initialization(app):
    dlg = BarcodeGeneratorDialog()
    assert dlg.cmb_sizes.count() >= 12
    assert hasattr(dlg, "cmb_printers")
    assert hasattr(dlg, "chk_show_dialog")
    assert hasattr(dlg, "spn_copies")
    assert dlg.spn_copies.value() == 1
    # Check default label dimensions
    data = dlg.cmb_sizes.currentData()
    assert data is not None
    assert len(data) == 2
