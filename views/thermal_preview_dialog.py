"""WYSIWYG preview and physical layout controls for thermal receipts."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QRectF, QSizeF, Qt
from PySide6.QtGui import QPainter, QTextDocument
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from views.thermal_printer import (
    DEFAULT_THERMAL_LAYOUT_SETTINGS,
    generate_thermal_receipt_html,
    normalize_thermal_layout_settings,
    save_thermal_layout_settings,
)

POINTS_PER_MM = 72.0 / 25.4
PREVIEW_PIXELS_PER_MM = 4.0


class ThermalReceiptPreviewWidget(QWidget):
    """Paint the same QTextDocument used by printing onto a physical-scale page."""

    def __init__(self, sale_data: dict[str, Any], settings: dict[str, Any], parent=None):
        super().__init__(parent)
        self.sale_data = sale_data
        self.settings = normalize_thermal_layout_settings(settings)
        self.document = QTextDocument(self)
        self.content_height_mm = 0.0
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._rebuild_document()

    def set_layout(self, settings: dict[str, Any]) -> None:
        self.settings = normalize_thermal_layout_settings(settings)
        self._rebuild_document()
        self.update()

    def _rebuild_document(self) -> None:
        paper_width_mm = self.settings["thermal_paper_width_mm"]
        width_points = paper_width_mm * POINTS_PER_MM
        self.document.setDocumentMargin(0)
        self.document.setHtml(generate_thermal_receipt_html(self.sale_data, self.settings))
        # An unconstrained height makes the preview show the natural receipt
        # length instead of a fake 1000mm roll.
        self.document.setPageSize(QSizeF(width_points, -1))
        self.document.setTextWidth(width_points)
        height_points = max(1.0, float(self.document.documentLayout().documentSize().height()))
        self.content_height_mm = height_points / POINTS_PER_MM
        page_height_px = max(80, int(round(self.content_height_mm * PREVIEW_PIXELS_PER_MM)))
        page_width_px = max(80, int(round(paper_width_mm * PREVIEW_PIXELS_PER_MM)))
        self.setFixedSize(page_width_px, page_height_px)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, False)
        painter.fillRect(self.rect(), Qt.GlobalColor.white)
        scale = PREVIEW_PIXELS_PER_MM / POINTS_PER_MM
        painter.save()
        painter.scale(scale, scale)
        self.document.drawContents(
            painter,
            QRectF(
                0,
                0,
                self.settings["thermal_paper_width_mm"] * POINTS_PER_MM,
                self.content_height_mm * POINTS_PER_MM,
            ),
        )
        painter.restore()
        painter.setPen(Qt.GlobalColor.lightGray)
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        painter.end()


class ThermalReceiptPreviewDialog(QDialog):
    """Live receipt preview; Apply saves values used by the next print."""

    def __init__(self, sale_data: dict[str, Any], settings: dict[str, Any] | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Thermal Receipt Preview — Actual 1:1 Layout")
        self.setMinimumSize(980, 680)
        self._settings = normalize_thermal_layout_settings(settings)
        self._sale_data = sale_data
        self._build_ui()
        self._load_controls()
        self._refresh_preview()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(14)

        controls_group = QGroupBox("Physical print settings")
        controls = QFormLayout(controls_group)
        controls.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFieldsGrow)

        self.paper_width = self._spin(40, 120, 0.1)
        self.content_width = self._spin(1, 120, 0.1)
        self.left_margin = self._spin(0, 50, 0.1)
        self.right_margin = self._spin(0, 50, 0.1)
        self.font_size = self._spin(5, 18, 0.1)
        self.line_height = self._spin(0.8, 2, 0.05)

        controls.addRow("Paper width (mm):", self.paper_width)
        controls.addRow("Print width (mm):", self.content_width)
        controls.addRow("Left offset (mm):", self.left_margin)
        controls.addRow("Right margin (mm):", self.right_margin)
        controls.addRow("Text size (pt):", self.font_size)
        controls.addRow("Line height:", self.line_height)

        note = QLabel(
            "The preview is drawn from the same HTML and physical millimetres used by the printer.\n"
            "Start with Left offset = 0. If the driver still clips the edge, reduce Print width—not the left offset."
        )
        note.setWordWrap(True)
        controls.addRow(note)

        reset = QPushButton("Reset layout")
        reset.clicked.connect(self._reset_controls)
        controls.addRow(reset)
        save_html = QPushButton("Save HTML preview")
        save_html.setToolTip("Save the complete receipt HTML with the current data and layout")
        save_html.clicked.connect(self._save_html)
        controls.addRow(save_html)
        controls.setMinimumWidth(300)
        root.addWidget(controls_group, 0)

        preview_column = QVBoxLayout()
        self.size_label = QLabel()
        self.size_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.size_label.setStyleSheet("font-weight: 700; color: #334155;")
        preview_column.addWidget(self.size_label)

        scroll = QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        scroll.setStyleSheet("QScrollArea { background: #E2E8F0; border: 1px solid #CBD5E1; }")
        self.preview = ThermalReceiptPreviewWidget(self._sale_data, self._settings)
        scroll.setWidget(self.preview)
        preview_column.addWidget(scroll, 1)
        root.addLayout(preview_column, 1)

        buttons = QDialogButtonBox()
        self.apply_button = buttons.addButton("Apply settings", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._apply_and_close)
        buttons.rejected.connect(self.reject)
        preview_column.addWidget(buttons)

        for control in (self.paper_width, self.content_width, self.left_margin, self.right_margin, self.font_size, self.line_height):
            control.valueChanged.connect(self._refresh_preview)

    @staticmethod
    def _spin(minimum: float, maximum: float, step: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(minimum, maximum)
        spin.setSingleStep(step)
        spin.setDecimals(1 if step >= 0.1 else 2)
        return spin

    def _load_controls(self) -> None:
        self.paper_width.setValue(self._settings["thermal_paper_width_mm"])
        self.content_width.setValue(self._settings["thermal_content_width_mm"])
        self.left_margin.setValue(self._settings["thermal_left_margin_mm"])
        self.right_margin.setValue(self._settings["thermal_right_margin_mm"])
        self.font_size.setValue(self._settings["thermal_font_size_pt"])
        self.line_height.setValue(self._settings["thermal_line_height"])

    def _current_settings(self) -> dict[str, float]:
        return normalize_thermal_layout_settings({
            "thermal_paper_width_mm": self.paper_width.value(),
            "thermal_content_width_mm": self.content_width.value(),
            "thermal_left_margin_mm": self.left_margin.value(),
            "thermal_right_margin_mm": self.right_margin.value(),
            "thermal_font_size_pt": self.font_size.value(),
            "thermal_line_height": self.line_height.value(),
        })

    def _refresh_preview(self) -> None:
        settings = self._current_settings()
        self._settings = settings
        # Keep the print width editor valid when paper/margins change.
        available = max(1.0, settings["thermal_paper_width_mm"] - settings["thermal_left_margin_mm"] - settings["thermal_right_margin_mm"])
        self.content_width.setMaximum(available)
        if self.content_width.value() > available:
            self.content_width.setValue(available)
        self.preview.set_layout(settings)
        self.size_label.setText(
            f"Paper: {settings['thermal_paper_width_mm']:.1f} × {self.preview.content_height_mm:.1f} mm  |  "
            f"Printed content: {settings['thermal_content_width_mm']:.1f} mm wide  |  "
            f"Left edge: {settings['thermal_left_margin_mm']:.1f} mm"
        )

    def _reset_controls(self) -> None:
        self._settings = dict(DEFAULT_THERMAL_LAYOUT_SETTINGS)
        self._load_controls()
        self._refresh_preview()

    def _save_html(self) -> None:
        """Export the exact self-contained HTML currently shown in the preview."""
        filename, _ = QFileDialog.getSaveFileName(
            self,
            "Save thermal receipt HTML",
            "thermal_receipt_preview.html",
            "HTML files (*.html);;All files (*)",
        )
        if not filename:
            return
        html_content = generate_thermal_receipt_html(self._sale_data, self._current_settings())
        try:
            Path(filename).write_text(html_content, encoding="utf-8")
            self.size_label.setText(f"Saved complete HTML preview: {Path(filename).name}")
        except OSError as error:
            self.size_label.setText(f"Could not save HTML preview: {error}")

    def _apply_and_close(self) -> None:
        self._settings = save_thermal_layout_settings(self._current_settings())
        self.accept()

    def settings(self) -> dict[str, float]:
        return dict(self._settings)
