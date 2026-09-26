from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTabWidget,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from services.ai_base_service import get_gemini_model_candidates

try:
    import google.generativeai as genai
    AI_AVAILABLE = True
except ImportError:
    try:
        from google import genai
        AI_AVAILABLE = True
    except (ImportError, Exception):
        genai = None
        AI_AVAILABLE = False
except Exception:
    genai = None
    AI_AVAILABLE = False


CONFIG_FILE = Path(__file__).resolve().parent.parent / "config.json"


class MarketAnalysisWorker(QThread):
    """Background worker for the market analysis AI call."""

    result_ready = Signal(str)
    error_ready = Signal(str)

    def __init__(self, prompt: str):
        super().__init__()
        self.prompt = prompt

    def _load_api_key(self) -> str:
        if CONFIG_FILE.exists():
            try:
                with CONFIG_FILE.open("r", encoding="utf-8") as handle:
                    data = json.load(handle) or {}
                    value = str(data.get("gemini_api_key", "") or "").strip()
                    if value:
                        return value
            except (OSError, json.JSONDecodeError):
                return ""
        return ""

    def run(self):
        try:
            if genai is None:
                raise RuntimeError("google-genai is not installed in this environment.")

            api_key = self._load_api_key()
            if not api_key:
                raise RuntimeError("Gemini API key is missing. Please add it in config.json.")

            client = genai.Client(api_key=api_key)
            last_error = None

            for model_name in get_gemini_model_candidates():
                try:
                    response = client.models.generate_content(model=model_name, contents=self.prompt)
                    text = getattr(response, "text", str(response))
                    self.result_ready.emit(str(text).strip() or "No response returned.")
                    return
                except Exception as exc:  # pragma: no cover - model compatibility may vary
                    last_error = exc

            raise RuntimeError(str(last_error) if last_error else "No compatible Gemini model was available.")
        except Exception as exc:
            self.error_ready.emit(f"AI Error: {exc}")


class GeminiChatWorker(QThread):
    response_received = Signal(str)
    error_occurred = Signal(str)

    def __init__(self, query: str, *, system_prompt: str | None = None):
        super().__init__()
        self.query = query
        self.system_prompt = system_prompt or ""

    def _load_api_key(self) -> str:
        if CONFIG_FILE.exists():
            try:
                with CONFIG_FILE.open("r", encoding="utf-8") as handle:
                    data = json.load(handle) or {}
                    value = str(data.get("gemini_api_key", "") or "").strip()
                    if value:
                        return value
            except (OSError, json.JSONDecodeError):
                return ""
        return ""

    def run(self):
        try:
            if genai is None:
                raise RuntimeError("google-genai is not installed in this environment.")
            api_key = self._load_api_key()
            if not api_key:
                raise RuntimeError("Gemini API key is missing. Please add it in config.json.")
            client = genai.Client(api_key=api_key)
            full_prompt = self.query
            if self.system_prompt:
                full_prompt = f"{self.system_prompt}\n\nUser question:\n{self.query}"
            last_error = None
            for model_name in get_gemini_model_candidates():
                try:
                    response = client.models.generate_content(model=model_name, contents=full_prompt)
                    self.response_received.emit(getattr(response, "text", str(response)))
                    return
                except Exception as exc:  # pragma: no cover - compatibility varies by model
                    last_error = exc
            raise RuntimeError(str(last_error) if last_error else "No compatible Gemini model was available.")
        except Exception as exc:
            self.error_occurred.emit(f"AI Error: {exc}")


class AIAssistantWidget(QWidget):
    """AI dashboard with market analysis, Q&A chat, and under-construction section."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("AIAssistantWidget")
        self.setWindowTitle("AI")
        self.resize(980, 720)
        self._chat_thread = None
        self._market_thread = None
        self._market_worker = None

        self.setStyleSheet(
            """
            QWidget#AIAssistantWidget { background: #F8FAFC; color: #0F172A; }
            QTabWidget { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 14px; }
            QTabBar::tab { background: #E2E8F0; color: #334155; padding: 10px 18px; border-top-left-radius: 10px; border-top-right-radius: 10px; }
            QTabBar::tab:selected { background: #2563EB; color: #FFFFFF; }
            QTextEdit, QTextBrowser, QLineEdit {
                background: #FFFFFF; border: 1px solid #CBD5E1; border-radius: 10px; padding: 10px; color: #0F172A;
            }
            QPushButton {
                background: #2563EB; color: #FFFFFF; border: none; border-radius: 10px; padding: 10px 18px; font-weight: 700;
            }
            QPushButton:hover { background: #1D4ED8; }
            QLabel { color: #0F172A; }
            QLabel#UnderConstruction { color: #475569; font-size: 18px; }
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(12)

        self.title_label = QLabel("AI")
        self.title_label.setStyleSheet("font-size: 28px; font-weight: 700;")
        root.addWidget(self.title_label)

        self.tab_widget = QTabWidget(self)

        market_tab = QWidget()
        market_layout = QVBoxLayout(market_tab)
        market_layout.setContentsMargins(16, 16, 16, 16)
        market_layout.setSpacing(12)

        self.market_run_button = QPushButton("Run Market Analysis")
        self.market_run_button.clicked.connect(self.run_market_analysis)
        market_layout.addWidget(self.market_run_button)

        self.market_output = QTextEdit()
        self.market_output.setReadOnly(True)
        self.market_output.setPlaceholderText("Market analysis will appear here...")
        market_layout.addWidget(self.market_output, 1)

        chat_tab = QWidget()
        chat_layout = QVBoxLayout(chat_tab)
        chat_layout.setContentsMargins(16, 16, 16, 16)
        chat_layout.setSpacing(12)

        self.chat_display = QTextBrowser()
        self.chat_display.setReadOnly(True)
        self.chat_display.setOpenExternalLinks(True)
        chat_layout.addWidget(self.chat_display, 1)

        input_row = QHBoxLayout()
        self.chat_input = QLineEdit()
        self.chat_input.setPlaceholderText("Ask the AI...")
        self.chat_input.returnPressed.connect(self.send_chat_message)
        self.send_chat_button = QPushButton("Send")
        self.send_chat_button.clicked.connect(self.send_chat_message)
        input_row.addWidget(self.chat_input, 1)
        input_row.addWidget(self.send_chat_button)
        chat_layout.addLayout(input_row)

        more_tab = QWidget()
        more_layout = QVBoxLayout(more_tab)
        more_layout.setContentsMargins(16, 16, 16, 16)
        more_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        more_label = QLabel("This section is under construction.")
        more_label.setObjectName("UnderConstruction")
        more_layout.addWidget(more_label)

        self.tab_widget.addTab(market_tab, "Market Analysis")
        self.tab_widget.addTab(chat_tab, "Chat / Q&A")
        self.tab_widget.addTab(more_tab, "More features")
        root.addWidget(self.tab_widget)

        self.chat_display.append("<p><b>AI:</b> Hello! Ask me anything about business, sales, products, or operations.</p>")
        self.market_output.setPlainText("Press the button to generate a market analysis for Pakistan's mobile and electronics market.")

    def _run_ai_prompt(self, prompt: str, *, output_widget: QTextEdit | QTextBrowser | None = None, append_prefix: str = "AI") -> None:
        if genai is None:
            if output_widget is not None:
                output_widget.append(f"<p style='color:#B91C1C;'><b>{append_prefix}:</b> google-genai is not installed.</p>")
            return

        worker = GeminiChatWorker(prompt)
        worker.response_received.connect(lambda result: self._handle_ai_result(result, output_widget=output_widget, append_prefix=append_prefix))
        worker.error_occurred.connect(lambda error: self._handle_ai_error(error, output_widget=output_widget, append_prefix=append_prefix))
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _handle_ai_result(self, result: str, *, output_widget: QTextEdit | QTextBrowser | None = None, append_prefix: str = "AI") -> None:
        if output_widget is not None:
            output_widget.append(f"<p><b>{append_prefix}:</b> {result}</p>")

    def _handle_ai_error(self, error: str, *, output_widget: QTextEdit | QTextBrowser | None = None, append_prefix: str = "AI") -> None:
        if output_widget is not None:
            output_widget.append(f"<p style='color:#B91C1C;'><b>{append_prefix}:</b> {error}</p>")

    def run_market_analysis(self):
        prompt = (
            "Act as an expert mobile market and electronics analyst for Pakistan (specifically Gujrat region). "
            "Provide a brief, professional report on current market trends, mobile panel and RAM price fluctuations, "
            "the impact of fuel prices on electronics, and predictions for new mobile phone launches. Keep it concise."
        )
        self.market_run_button.setEnabled(False)
        self.market_run_button.setText("Analyzing Market...")
        self.market_output.clear()
        self.market_output.setPlainText("Generating market report...")

        self._market_thread = QThread(self)
        self._market_worker = MarketAnalysisWorker(prompt)
        self._market_worker.moveToThread(self._market_thread)
        self._market_thread.started.connect(self._market_worker.run)
        self._market_worker.result_ready.connect(self._on_market_analysis_result)
        self._market_worker.error_ready.connect(self._on_market_analysis_error)
        self._market_worker.finished.connect(self._market_thread.quit)
        self._market_worker.finished.connect(self._market_worker.deleteLater)
        self._market_thread.finished.connect(self._market_thread.deleteLater)
        self._market_thread.start()

    def _on_market_analysis_result(self, response: str) -> None:
        self.market_output.setPlainText(response)
        self.market_run_button.setEnabled(True)
        self.market_run_button.setText("Run Market Analysis")

    def _on_market_analysis_error(self, error_message: str) -> None:
        self.market_output.setPlainText(error_message)
        self.market_run_button.setEnabled(True)
        self.market_run_button.setText("Run Market Analysis")

    def send_chat_message(self):
        message = self.chat_input.text().strip()
        if not message:
            return

        self.chat_display.append(f"<p><b>You:</b> {message}</p>")
        self.chat_input.clear()
        self._run_ai_prompt(message, output_widget=self.chat_display, append_prefix="AI")


if __name__ == "__main__":
    app = QApplication([])
    widget = AIAssistantWidget()
    widget.show()
    app.exec()
