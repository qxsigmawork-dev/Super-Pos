# -*- coding: utf-8 -*-
"""
Barcode Generator Window
Redesigned modern dark UI matching SuperPOS Login aesthetic.
"""

from views.barcode_generator_dialog import (
    BarcodeGeneratorDialog,
    StickerPreviewWidget,
)

# Export BarcodeGeneratorWindow as an alias for BarcodeGeneratorDialog
BarcodeGeneratorWindow = BarcodeGeneratorDialog

__all__ = ["BarcodeGeneratorWindow", "BarcodeGeneratorDialog", "StickerPreviewWidget"]