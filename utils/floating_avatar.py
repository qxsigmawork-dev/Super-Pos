from __future__ import annotations

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QGraphicsDropShadowEffect, QLabel

from utils.db_path_resolver import get_resource_path


def speak(text: str) -> None:
    """Speak a short assistant reply through the local system voice."""
    import pyttsx3

    engine = pyttsx3.init()
    try:
        voices = engine.getProperty("voices") or []
        female_names = ("female", "zira", "hazel", "susan", "samantha", "karen")
        selected_voice = next(
            (
                voice
                for voice in voices
                if any(name in str(getattr(voice, "name", "")).lower() for name in female_names)
            ),
            None,
        )
        if selected_voice is None and voices:
            selected_voice = voices[1] if len(voices) > 1 else voices[0]
        if selected_voice is not None:
            engine.setProperty("voice", selected_voice.id)
        engine.setProperty("rate", 165)
        engine.say(str(text or "").strip())
        engine.runAndWait()
    finally:
        engine.stop()


class AssistantSpeechThread(QThread):
    speech_error = Signal(str)

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self.text = str(text or "").strip()

    def run(self) -> None:
        try:
            speak(self.text)
        except Exception as error:
            self.speech_error.emit(str(error))


class FloatingAvatar(QLabel):
    """Clickable static assistant avatar with a listening glow and tooltip feedback."""

    assistant_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(150, 150)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click to speak. Click again to stop.")
        self.setAccessibleName("Speak with assistant")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet("QLabel { background-color: transparent; border: none; }")

        pixmap = QPixmap(str(get_resource_path("assets/avatar.png")))
        if not pixmap.isNull():
            self.setPixmap(
                pixmap.scaled(
                    140,
                    140,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(0)
        shadow.setOffset(0, 0)
        shadow.setColor(QColor("#00FF00"))
        self.setGraphicsEffect(shadow)
        self._shadow = shadow
        self._listening = False
        self._state = "idle"
        self.setVisible(True)
        self.raise_()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.raise_()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.set_listening(not self._listening)
            self.assistant_clicked.emit()
        event.accept()

    def set_listening(self, listening: bool) -> None:
        self._listening = bool(listening)
        self._shadow.setBlurRadius(28 if self._listening else 0)
        self._shadow.setOffset(0, 0)

    def set_state(self, state: str) -> None:
        self._state = state
        if state == "listening":
            self.set_listening(True)
            self.setToolTip("Listening... Click again to stop.")
        elif state == "processing":
            self.set_listening(False)
            self.setToolTip("Processing your request...")
        else:
            self.set_listening(False)
            self.setToolTip("Click to speak. Click again to stop.")

    def show_message(self, message: str, duration_ms: int = 9000) -> None:
        self.setToolTip(str(message or "").strip())


class AssistantCommandThread(QThread):
    reply_ready = Signal(str)
    response_ready = Signal(str, object)

    def __init__(self, agent, text: str, parent=None):
        super().__init__(parent)
        self.agent = agent
        self.text = text

    def run(self) -> None:
        try:
            process_result = getattr(self.agent, "process_command_result", None)
            if callable(process_result):
                result = process_result(self.text)
                reply = str(result.get("spoken_reply", "") or "")
                actions = result.get("ui_actions", [])
            else:
                reply = self.agent.process_command(self.text)
                actions = []
            self.response_ready.emit(reply, actions)
            self.reply_ready.emit(str(reply or ""))
        except Exception as error:
            reply = f"I couldn't reach the assistant: {error}"
            self.response_ready.emit(reply, [])
            self.reply_ready.emit(reply)