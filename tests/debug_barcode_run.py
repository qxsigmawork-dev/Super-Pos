# Debug runner for barcode generation
import traceback
import sys
import os
# Ensure project root is on sys.path so `utils` package is importable
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
from utils.hardware_manager import HardwareManager
from PySide6.QtGui import QImage, QPainter
from PySide6.QtCore import QRectF, Qt
from PySide6.QtWidgets import QApplication

# Required for QPainter/QImage fonts and rendering
app = QApplication([])

print('Python executable:', sys.executable)
try:
    import barcode
    print('python-barcode available:', barcode is not None)
except Exception as e:
    print('python-barcode import failed:', e)

try:
    hw = HardwareManager()
    for length in (12, 50, 100, 300):
        barcode_data = ''.join('9' for _ in range(length))
        w, h = 320, 102
        print(f'Building code128 for length={length} at {w}x{h}...')
        img = None
        try:
            img = hw._build_code128_image(barcode_data, w, h)
        except Exception:
            traceback.print_exc()
        print('Result:', type(img) if img is not None else None)
        if img is not None:
            try:
                fname = f'tests/debug_barcode_output_{length}.png'
                ok = img.save(fname)
                print('Saved output image to', fname, '->', ok)
            except Exception:
                traceback.print_exc()
        # Also render full sticker using draw_sticker_label
        try:
            canvas_w, canvas_h = 400, 200
            canvas = QImage(canvas_w, canvas_h, QImage.Format.Format_ARGB32)
            canvas.fill(Qt.GlobalColor.white)
            p = QPainter(canvas)
            try:
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                hw.draw_sticker_label(p, QRectF(0, 0, canvas_w, canvas_h), img, f'Product {length}', 199.99, show_price=True, code_word='X-1', brand_text='SUPER STATIONERS & SPORTS')
            finally:
                p.end()
            fname2 = f'tests/debug_sticker_{length}.png'
            ok2 = canvas.save(fname2)
            print('Saved sticker render to', fname2, '->', ok2)
        except Exception:
            traceback.print_exc()
except Exception:
    traceback.print_exc()
print('Done')

# Quick live-preview render test using StickerPreviewWidget
try:
    from views.barcode_generator_dialog import StickerPreviewWidget
    print('Creating StickerPreviewWidget for live preview test...')
    w = StickerPreviewWidget()
    w.properties['product_name'] = 'Test Product'
    w.properties['barcode_data'] = '123456789012'
    w.properties['price'] = 250.0
    w.properties['brand_text'] = 'SUPER STATIONERS & SPORTS'
    w.properties['barcode_width'] = 180
    w.properties['barcode_height'] = 25
    w.redraw_sticker()
    # grab the first pixmap item
    items = w.scene().items()
    if items:
        pm_item = items[0]
        if hasattr(pm_item, 'pixmap'):
            pm = pm_item.pixmap()
            pm.save('tests/debug_live_preview.png')
            print('Saved live preview to tests/debug_live_preview.png')
except Exception:
    traceback.print_exc()
