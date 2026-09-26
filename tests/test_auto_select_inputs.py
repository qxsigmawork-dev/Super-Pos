import unittest

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QLineEdit

from utils import auto_select_inputs as auto_select_module
from utils.auto_select_inputs import NumericInputAutoSelector


class AutoSelectInputsTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        self.app.quit()

    def test_event_filter_handles_keyboard_interrupt(self):
        selector = NumericInputAutoSelector()
        line_edit = QLineEdit("12345")
        line_edit.setProperty("autoSelectOnFocus", True)

        def raise_keyboard_interrupt(*_args, **_kwargs):
            raise KeyboardInterrupt

        original = auto_select_module._schedule_safe_select_all
        auto_select_module._schedule_safe_select_all = raise_keyboard_interrupt
        try:
            result = selector.eventFilter(line_edit, QEvent(QEvent.Type.FocusIn))
            self.assertIs(result, False)
        finally:
            auto_select_module._schedule_safe_select_all = original


if __name__ == '__main__':
    unittest.main()
