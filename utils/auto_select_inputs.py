"""Focus behaviour for fast numeric entry in SuperPOS."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QApplication, QAbstractSpinBox, QLineEdit

try:
    from shiboken6 import isValid as _shiboken_is_valid
except ImportError:
    _shiboken_is_valid = None


def _schedule_safe_select_all(widget):
    def _select_all():
        try:
            if widget is None:
                return
            if _shiboken_is_valid is not None and not _shiboken_is_valid(widget):
                return
            widget.selectAll()
        except (RuntimeError, KeyboardInterrupt):
            pass

    QTimer.singleShot(0, _select_all)


class NumericInputAutoSelector(QObject):
    """Selects numeric input contents after Qt has completed focus handling."""

    def eventFilter(self, watched, event):
        try:
            if event.type() != QEvent.Type.FocusIn:
                return False
            if isinstance(watched, QAbstractSpinBox):
                _schedule_safe_select_all(watched)
            elif isinstance(watched, QLineEdit) and (
                watched.property("autoSelectOnFocus")
                or isinstance(watched.parentWidget(), QAbstractSpinBox)
            ):
                _schedule_safe_select_all(watched)
            return False
        except KeyboardInterrupt:
            QApplication.quit()
            return False


def install_numeric_input_auto_select(app: QApplication | None = None) -> NumericInputAutoSelector:
    """Install once per QApplication; safe to call from each standalone view."""
    app = app or QApplication.instance()
    if app is None:
        raise RuntimeError("Create QApplication before installing input focus behaviour")
    selector = app.property("superposNumericInputAutoSelector")
    if selector is None:
        selector = NumericInputAutoSelector(app)
        app.installEventFilter(selector)
        app.setProperty("superposNumericInputAutoSelector", selector)
    return selector


def enable_auto_select(line_edit: QLineEdit) -> QLineEdit:
    """Mark a numeric QLineEdit (money, rate, quantity) for overwrite typing."""
    line_edit.setProperty("autoSelectOnFocus", True)
    return line_edit
