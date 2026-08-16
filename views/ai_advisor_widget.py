from __future__ import annotations

import re

from PySide6.QtCore import QThread, Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from services.ai_advisor_service import MarketAdvisorWorker


class AIAssistantWidget(QWidget):
    """AI Market Scout and business advisor dashboard for the POS app."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("AIMarketAdvisorWidget")
        self.setWindowTitle("AI Market Scout & Business Advisor")
        self.resize(1100, 760)
        self._thread = None
        self._worker = None

        self.setStyleSheet(
            """
            QWidget#AIMarketAdvisorWidget { background: #F8FAFC; color: #0F172A; }
            QFrame#Card { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 18px; }
            QLabel#Title { color: #0F172A; font-size: 28px; font-weight: 700; }
            QLabel#Subtitle { color: #475569; font-size: 14px; }
            QLabel#SectionTitle { color: #1E3A8A; font-size: 15px; font-weight: 700; }
            QComboBox, QPushButton, QTextBrowser { border-radius: 10px; }
            QComboBox {
                background: #FFFFFF; border: 1px solid #CBD5E1; min-height: 38px; padding: 6px 10px; color: #0F172A;
            }
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2563EB, stop:1 #1D4ED8); border: none; color: #FFFFFF; padding: 10px 18px; font-weight: 700; border-radius: 10px;
            }
            QPushButton:hover { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1D4ED8, stop:1 #1E40AF); }
            QTextBrowser {
                background: #FFFFFF; color: #0F172A; border: 1px solid #E2E8F0; border-radius: 14px; padding: 14px; font-size: 13px; line-height:1.5;
            }
            QLabel#StatusText { color: #334155; font-size: 12px; }
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 24)
        root.setSpacing(18)

        header = QFrame(); header.setObjectName("Card")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(18, 16, 18, 16)

        title = QLabel("AI Market Scout & Business Advisor")
        title.setObjectName("Title")
        subtitle = QLabel("Seasonal retail intelligence for stationery and sports demand in Punjab, Pakistan.")
        subtitle.setObjectName("Subtitle")
        title_box = QVBoxLayout(); title_box.addWidget(title); title_box.addWidget(subtitle)

        self.category_combo = QComboBox()
        self.category_combo.addItems(["All", "Stationery & Books", "Sports Goods"])
        self.category_combo.setMinimumWidth(210)
        self.run_button = QPushButton("🔍 Run AI Market Trend Analysis")
        self.run_button.clicked.connect(self.run_analysis)

        header_layout.addLayout(title_box)
        header_layout.addStretch()
        header_layout.addWidget(self.category_combo)
        header_layout.addWidget(self.run_button)
        root.addWidget(header)

        self.status_label = QLabel("Ready to review market momentum and stock opportunities.")
        self.status_label.setObjectName("StatusText")
        root.addWidget(self.status_label)

        cards_layout = QGridLayout(); cards_layout.setSpacing(16)
        self.trending_card = self._build_section_card("🚀 High Demand / Trending Items to Stock")
        self.caution_card = self._build_section_card("⚠️ Slowing Demand / Caution Items")
        self.pricing_card = self._build_section_card("💡 Pro Profit Tips & Pricing Opportunities")
        cards_layout.addWidget(self.trending_card, 0, 0)
        cards_layout.addWidget(self.caution_card, 0, 1)
        cards_layout.addWidget(self.pricing_card, 0, 2)
        root.addLayout(cards_layout)

        self.advice_browser = QTextBrowser(self)
        self.advice_browser.setReadOnly(True)
        self.advice_browser.setOpenExternalLinks(True)
        self.advice_browser.setHtml(self._default_html())
        root.addWidget(self.advice_browser, 1)

        self.run_analysis()

    def _build_section_card(self, title: str):
        frame = QFrame(); frame.setObjectName("Card")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(16, 14, 16, 14)
        label = QLabel(title)
        label.setObjectName("SectionTitle")
        label.setWordWrap(True)
        layout.addWidget(label)

        browser = QTextBrowser()
        browser.setReadOnly(True)
        browser.setOpenExternalLinks(True)
        browser.setMaximumHeight(180)
        browser.setHtml("<p style='color:#64748B; font-size:12px;'>Waiting for analysis...</p>")
        layout.addWidget(browser)
        setattr(self, title.lower().split("/")[0].replace(" ", "_").replace("🚀", "trending").replace("⚠️", "caution").replace("💡", "pricing") + "_browser", browser)
        return frame

    def _default_html(self) -> str:
        return """
        <html><body style='font-family: Segoe UI, Arial; background:#F8FAFC; color:#0F172A; margin:0; padding:0;'>
        <div style='padding:18px; border:1px solid #E2E8F0; border-radius:14px; background:#FFFFFF;'>
            <h3 style='margin:0 0 10px; color:#1E3A8A;'>Retail AI Brief</h3>
            <p style='margin:0; color:#475569;'>Press the market analysis button to get a fresh, data-backed recommendation for your shop.</p>
        </div>
        </body></html>
        """

    def run_analysis(self):
        category = self.category_combo.currentText()
        self.status_label.setText(f"Gathering trend data for: {category}...")
        self.run_button.setEnabled(False)

        try:
            if self._thread is not None:
                old_thread = self._thread
                self._thread = None
                try:
                    old_thread.quit()
                    old_thread.wait(500)
                except (RuntimeError, Exception):
                    pass
                try:
                    old_thread.deleteLater()
                except (RuntimeError, Exception):
                    pass
        except (RuntimeError, Exception):
            pass

        self._thread = QThread(self)
        self._worker = MarketAdvisorWorker(category)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.finished.connect(self._handle_response)
        self._worker.error.connect(self._handle_error)
        self._worker.finished.connect(self._thread.quit)
        self._worker.error.connect(self._thread.quit)
        self._worker.finished.connect(self._worker.deleteLater)
        self._worker.error.connect(self._worker.deleteLater)
        self._thread.finished.connect(self._cleanup_thread)
        self._thread.start()

    def _cleanup_thread(self):
        try:
            if self._thread is not None:
                self._thread.deleteLater()
        except (RuntimeError, Exception):
            pass
        self._thread = None
        self.run_button.setEnabled(True)

    def _handle_response(self, response: str):
        self.run_button.setEnabled(True)
        self.status_label.setText("AI market analysis ready.")
        self.advice_browser.setHtml(self._format_response(response))
        self._populate_section_cards(response)

    def _handle_error(self, message: str):
        self.run_button.setEnabled(True)
        self.status_label.setText(message)
        self.advice_browser.setHtml(
            f"<html><body style='font-family: Segoe UI, Arial; background:#F8FAFC; color:#0F172A;'><div style='padding:14px; border:1px solid #F6C35B; border-radius:12px; background:#FFF7ED; color:#7C2D12;'><b>Market analysis unavailable:</b><br>{message}</div></body></html>"
        )

    def _populate_section_cards(self, response: str):
        lines = [line.strip() for line in response.splitlines() if line.strip()]
        trending_text = []
        caution_text = []
        pricing_text = []

        current_group = None
        for line in lines:
            if "trend" in line.lower() or "must stock" in line.lower() or "top 5" in line.lower():
                current_group = "trend"
            elif "declining" in line.lower() or "caution" in line.lower() or "slowing" in line.lower():
                current_group = "caution"
            elif "profit" in line.lower() or "pricing" in line.lower() or "tips" in line.lower():
                current_group = "pricing"
            elif line.startswith("- ") or line.startswith("•") or line.startswith("*"):
                if current_group == "trend":
                    trending_text.append(line)
                elif current_group == "caution":
                    caution_text.append(line)
                elif current_group == "pricing":
                    pricing_text.append(line)
            elif line.startswith("1.") or line.startswith("2.") or line.startswith("3."):
                continue

        def render_list(items):
            if not items:
                return "<p style='color:#64748B;'>No specific recommendation yet.</p>"
            return "<ul style='margin:0; padding-left:18px; color:#0F172A;'>" + "".join(f"<li style='margin-bottom:6px;'>{re.sub(r'\*\*|__|#+', '', item).strip()}</li>" for item in items[:5]) + "</ul>"

        self.trending_card.findChild(QTextBrowser).setHtml(render_list(trending_text[:5]))
        self.caution_card.findChild(QTextBrowser).setHtml(render_list(caution_text[:5]))
        self.pricing_card.findChild(QTextBrowser).setHtml(render_list(pricing_text[:5]))

    def _format_response(self, response: str) -> str:
        cleaned = response.strip()
        cleaned = cleaned.replace("**", "")
        cleaned = cleaned.replace("```", "")
        lines = cleaned.splitlines()
        formatted = []
        current_section = ""

        for line in lines:
            raw = line.strip()
            if not raw:
                continue
            if raw.lower().startswith("top 5") or raw.lower().startswith("1.") or raw.lower().startswith("must stock"):
                current_section = "trend"
                formatted.append("<h3 style='color:#16A34A; margin:14px 0 8px;'>🚀 Top opportunities to stock</h3>")
            elif "declining" in raw.lower() or "caution" in raw.lower() or raw.lower().startswith("2."):
                current_section = "caution"
                formatted.append("<h3 style='color:#CA8A04; margin:14px 0 8px;'>⚠️ Slowing demand</h3>")
            elif "profit" in raw.lower() or "pricing" in raw.lower() or raw.lower().startswith("3."):
                current_section = "pricing"
                formatted.append("<h3 style='color:#2563EB; margin:14px 0 8px;'>💡 Pricing and profit moves</h3>")

            if raw.startswith("- ") or raw.startswith("•") or raw.startswith("*"):
                item = raw[2:] if raw.startswith(("- ", "• ", "* ")) else raw
                color = "#166534" if current_section == "trend" else "#854D0E" if current_section == "caution" else "#1D4ED8"
                formatted.append(f"<div style='margin:6px 0; padding:10px 12px; border-left:4px solid {color}; background:#F8FAFC; border-radius:8px;'><span style='color:{color}; font-weight:700;'>•</span> {item}</div>")
            elif raw.startswith(("1.", "2.", "3.")):
                formatted.append(f"<div style='margin:6px 0; color:#0F172A; font-weight:700;'>{raw}</div>")
            else:
                formatted.append(f"<p style='margin:8px 0; color:#334155;'>{raw}</p>")

        if not formatted:
            formatted.append("<p style='margin:0; color:#475569;'>No advisory output was returned.</p>")

        html = """
        <html><body style='font-family: Segoe UI, Arial; background:#F8FAFC; color:#0F172A; margin:0; padding:0;'>
        <div style='padding:18px; border:1px solid #E2E8F0; border-radius:14px; background:#FFFFFF;'>
        %s
        </div>
        </body></html>
        """ % "\n".join(formatted)
        return html


if __name__ == "__main__":
    app = QApplication([])
    widget = AIAssistantWidget()
    widget.show()
    app.exec()
