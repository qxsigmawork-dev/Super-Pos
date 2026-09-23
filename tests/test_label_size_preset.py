import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication
from views.barcode_generator_dialog import StickerPreviewWidget


def test_default_label_size_preset_uses_small_sticker_dimensions():
    app = QApplication.instance() or QApplication([])
    preview = StickerPreviewWidget()

    assert preview.properties['label_width_mm'] == 30
    assert preview.properties['label_height_mm'] == 19
