from PySide6.QtWidgets import QApplication
from PySide6.QtPrintSupport import QPrinterInfo
import json

app = QApplication([])
names = QPrinterInfo.availablePrinterNames()
print(json.dumps(names, indent=2, ensure_ascii=False))
