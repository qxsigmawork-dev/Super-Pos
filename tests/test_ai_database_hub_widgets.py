import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication
from views.database_hub_widget import DatabaseHubWidget
from views.ai_assistant_widget import AIAssistantWidget


def test_widget_initialization():
    app = QApplication.instance() or QApplication([])

    database_hub = DatabaseHubWidget()
    ai_assistant = AIAssistantWidget()

    assert database_hub is not None
    assert ai_assistant is not None
    assert database_hub.tabWidget is not None
    assert ai_assistant.title_label.text() == 'AI'
    assert ai_assistant.tab_widget.count() == 3

    database_hub.deleteLater()
    ai_assistant.deleteLater()
