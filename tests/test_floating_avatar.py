import os
import sqlite3
import sys
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QWidget

from database.db_manager import DatabaseManager
from services import voice_service
from utils import ai_agent
from utils.ai_agent import SuperPOSAgent
from utils.floating_avatar import AssistantSpeechThread, FloatingAvatar, speak
from views.inventory_window import InventoryWindow
from views.ledger_dialog import LedgerDialog
from views.main_window import MainDashboardView
from views.sales_window import SalesWindow, get_closest_match
from views.system_settings_window import SystemSettingsWindow


def _application():
    return QApplication.instance() or QApplication([])


def test_agent_routes_module_command():
    _application()
    agent = SuperPOSAgent()
    requested_actions = []
    agent.signal_inventory_action.connect(requested_actions.append)

    reply = agent.process_command("Open the stock manager")

    assert requested_actions == [
        {"module": "inventory", "action": "open", "target": ""}
    ]
    assert "stock manager" in reply


def test_agent_dispatches_full_gemini_action(monkeypatch):
    _application()
    agent = SuperPOSAgent()
    agent.api_key = "test-key"
    action = {"module": "ledger", "action": "search_customer", "target": "Qudus"}
    dispatched = []
    agent.signal_ledger_action.connect(dispatched.append)
    monkeypatch.setattr(ai_agent, "genai", object())
    monkeypatch.setattr(
        agent,
        "_ask_gemini",
        lambda _text: {"actions": [action], "reply": "Qudus ka ledger khol raha hoon."},
    )

    reply = agent.process_command("Qudus ka khata kholo")

    assert dispatched == [action]
    assert reply == "Qudus ka ledger khol raha hoon."


def test_agent_parses_structured_gemini_json():
    payload = SuperPOSAgent._parse_response(
        '```json\n{"actions":[{"module":"inventory",'
        '"action":"search_product","target":"Blue register"}],'
        '"reply":"Blue register dhoond raha hoon."}\n```'
    )

    assert payload == {
        "ui_actions": [
            {"module": "inventory", "action": "search_product", "target": "Blue register"}
        ],
        "spoken_reply": "Blue register dhoond raha hoon.",
    }


def test_agent_parses_and_dispatches_dynamic_button_action():
    _application()
    payload = SuperPOSAgent._parse_response(
        '{"actions":[{"action":"click_button","target":"LEDGER"}],"reply":"Opening ledger."}'
    )
    agent = SuperPOSAgent()
    requested_actions = []
    agent.ui_action_requested.connect(requested_actions.append)

    agent._dispatch_action(payload["ui_actions"][0])

    assert payload["ui_actions"] == [{"action_type": "click", "target": "LEDGER"}]
    assert requested_actions == [{"action_type": "click", "target": "LEDGER"}]


def test_agent_parses_direct_message_action():
    payload = SuperPOSAgent._parse_response(
        '{"spoken_reply":"I will message Hamid.","ui_actions":['
        '{"action_type":"send_message","target":"Hamid","message_body":"hi"}]}'
    )

    assert payload["ui_actions"] == [{
        "action_type": "send_message",
        "target": "Hamid",
        "message_body": "hi",
    }]


def test_agent_prompt_includes_discovered_navigation_buttons(monkeypatch):
    _application()
    agent = SuperPOSAgent(logged_in_username="Hamid")
    agent.api_key = "test-key"
    agent.set_navigation_button_names(["SALES COUNTER", "LEDGER"])
    agent.set_ui_action_names(["Customer_Search_Bar", "Search_Button"])
    prompts = []

    def generate_content(*, model, contents, **_kwargs):
        prompts.append(contents)
        return SimpleNamespace(text='{"spoken_reply":"Ready, Hamid.","ui_actions":[]}')

    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    monkeypatch.setattr(ai_agent, "genai", SimpleNamespace(Client=lambda **_kwargs: client))

    agent._ask_gemini("Open ledger")

    assert "- SALES COUNTER" in prompts[0]
    assert "- LEDGER" in prompts[0]
    assert "- Customer_Search_Bar" in prompts[0]
    assert "logged-in user's name is Hamid" in prompts[0]
    assert "get_customer_balance" in prompts[0]
    assert "get_product_info" in prompts[0]
    assert "spoken_reply MUST ALWAYS be 100% fluent, natural English" in prompts[0]
    assert "Support/guide mode" in prompts[0]
    assert '"action_type":"click"' in prompts[0]


def test_agent_falls_back_after_gemini_15_404(monkeypatch):
    _application()
    agent = SuperPOSAgent()
    agent.api_key = "test-key"
    calls = []

    def generate_content(*, model, **_kwargs):
        calls.append(model)
        if model == "gemini-1.5-flash":
            raise RuntimeError("404 models/gemini-1.5-flash is not found")
        return SimpleNamespace(
            text='{"actions":[],"reply":"Main madad ke liye hazir hoon."}'
        )

    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    monkeypatch.setattr(ai_agent, "genai", SimpleNamespace(Client=lambda **_kwargs: client))

    payload = agent._ask_gemini("Hello")

    assert calls[:2] == ["gemini-1.5-flash", "gemini-1.0-pro"]
    assert payload["spoken_reply"] == "Main madad ke liye hazir hoon."


def test_speak_prefers_female_voice_and_sets_natural_rate(monkeypatch):
    female_voice = SimpleNamespace(id="female-voice", name="Hindi Female")
    engine = Mock()
    engine.getProperty.return_value = [SimpleNamespace(id="male-voice", name="Male"), female_voice]
    monkeypatch.setitem(sys.modules, "pyttsx3", SimpleNamespace(init=lambda: engine))

    speak("Main open kar rahi hoon")

    engine.setProperty.assert_any_call("voice", "female-voice")
    engine.setProperty.assert_any_call("rate", 165)
    engine.say.assert_called_once_with("Main open kar rahi hoon")
    engine.runAndWait.assert_called_once_with()
    engine.stop.assert_called_once_with()


def test_assistant_speech_worker_uses_speak_helper(monkeypatch):
    spoken = []
    monkeypatch.setattr("utils.floating_avatar.speak", spoken.append)
    worker = AssistantSpeechThread("Main open kar rahi hoon")

    worker.run()

    assert spoken == ["Main open kar rahi hoon"]


def test_assistant_command_thread_returns_actions_without_dispatching_them():
    from utils.floating_avatar import AssistantCommandThread

    action = {"action_type": "click", "target": "LEDGER"}
    agent = Mock()
    agent.process_command_result.return_value = {
        "spoken_reply": "Opening the ledger.",
        "ui_actions": [action],
    }
    thread = AssistantCommandThread(agent, "Open ledger")
    responses = []
    thread.response_ready.connect(lambda reply, actions: responses.append((reply, actions)))

    thread.run()

    agent.process_command_result.assert_called_once_with("Open ledger")
    agent._dispatch_action.assert_not_called()
    assert responses == [("Opening the ledger.", [action])]

def test_successful_login_starts_personalized_greeting_after_dashboard(monkeypatch):
    import main as main_module

    events = []

    class FakeSignal:
        def connect(self, _callback):
            pass

        def disconnect(self, _callback):
            pass

    class FakeWindow:
        def __init__(self, _user_info):
            self.logout_requested = FakeSignal()

        def setWindowIcon(self, _icon):
            pass

        def windowIcon(self):
            return SimpleNamespace(isNull=lambda: False)

        def showFullScreen(self):
            events.append("dashboard shown")

    class FakeSpeechThread:
        def __init__(self, text, _parent):
            self.text = text
            self.finished = FakeSignal()

        def start(self):
            events.append("speech started")

    app = _application()
    controller = main_module.AppController(app)
    controller.login_window = SimpleNamespace(destroyed=FakeSignal())
    monkeypatch.setattr(main_module, "MainWindow", FakeWindow)
    monkeypatch.setattr(main_module, "AssistantSpeechThread", FakeSpeechThread)
    monkeypatch.setattr(main_module, "get_icon_path", lambda *_args: "logo.ico")

    controller.show_main_window({"username": "hamid", "display_name": "Hamid Zafar"})

    assert controller.greeting_speech_thread.text == "Welcome to SuperPOS."
    assert events == ["dashboard shown", "speech started"]


def test_dashboard_reply_is_shown_and_queued_for_speech():
    reply = "Main open kar rahi hoon."
    avatar = Mock()
    dashboard = SimpleNamespace(
        assistant_avatar=avatar,
        _speak_assistant_reply=Mock(),
        ai_agent=SimpleNamespace(_dispatch_action=Mock()),
    )

    MainDashboardView._on_assistant_response(dashboard, reply, [])

    avatar.set_state.assert_called_once_with("idle")
    avatar.show_message.assert_called_once_with(reply)
    dashboard._speak_assistant_reply.assert_called_once_with(reply)


def test_dashboard_starts_speech_before_dispatching_ui_actions():
    events = []
    action = {"action_type": "click", "target": "RETURNS & HISTORY"}
    dashboard = SimpleNamespace(
        assistant_avatar=Mock(),
        _speak_assistant_reply=lambda _reply: events.append("speak"),
        ai_agent=SimpleNamespace(_dispatch_action=lambda selected: events.append(selected)),
    )

    MainDashboardView._on_assistant_response(dashboard, "I will open history.", [action])

    assert events == ["speak", action]


def test_main_window_button_request_clicks_exact_navigation_button():
    from views.main_window import MainWindow

    button = Mock()
    window = SimpleNamespace(navigation_buttons={"LEDGER": button})

    MainWindow._handle_button_request(window, "LEDGER")

    button.click.assert_called_once_with()


def test_main_window_executes_set_text_action():
    from PySide6.QtWidgets import QLineEdit
    from views.main_window import MainWindow

    field = QLineEdit()
    window = SimpleNamespace(
        ui_registry={"Customer_Search_Bar": field},
        _refresh_ui_registry=Mock(),
        dashboard_widget=SimpleNamespace(assistant_avatar=Mock()),
    )

    MainWindow._handle_ui_action(
        window,
        {"action_type": "set_text", "target": "Customer_Search_Bar", "value": "Qudus"},
    )

    assert field.text() == "Qudus"


def test_main_window_opens_messaging_for_send_message_action():
    from views.main_window import MainWindow

    events = []
    messaging_button = Mock()
    messaging_button.isEnabled.return_value = True
    messaging_button.click.side_effect = lambda: events.append("open messaging")
    messaging_widget = Mock()
    messaging_widget.send_assistant_message.side_effect = lambda contact, body: (
        events.append((contact, body)) or (True, "")
    )
    window = SimpleNamespace(
        navigation_buttons={"MESSAGING": messaging_button},
        _refresh_ui_registry=Mock(),
        messaging_widget=messaging_widget,
        dashboard_widget=SimpleNamespace(assistant_avatar=Mock()),
    )

    MainWindow._handle_ui_action(
        window,
        {"action_type": "send_message", "target": "Hamid", "message_body": "hi"},
    )

    assert events == ["open messaging", ("Hamid", "hi")]


def test_customer_balance_tool_reads_opening_balance_and_ledger(tmp_path):
    database_path = tmp_path / "assistant_balance.db"
    connection = sqlite3.connect(database_path)
    connection.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, opening_balance REAL);
        CREATE TABLE customer_ledger (customer_id INTEGER, debit REAL, credit REAL);
        INSERT INTO customers VALUES (1, 'Qudus', 2000);
        INSERT INTO customer_ledger VALUES (1, 3500, 0);
        INSERT INTO customer_ledger VALUES (1, 0, 500);
        """
    )
    connection.close()
    agent = SuperPOSAgent()
    agent.database_path = str(database_path)

    assert agent.get_customer_balance("qudus") == 5000.0


def test_product_info_tool_returns_price_and_stock(tmp_path):
    database_path = tmp_path / "assistant_products.db"
    connection = sqlite3.connect(database_path)
    connection.executescript(
        """
        CREATE TABLE products (
            id INTEGER PRIMARY KEY, name TEXT, category TEXT,
            retail_price REAL, wholesale_price REAL, stock REAL
        );
        INSERT INTO products VALUES (1, 'Hamdard Book Class 11', 'Books', 850, 700, 12);
        """
    )
    connection.close()
    agent = SuperPOSAgent()
    agent.database_path = str(database_path)

    assert agent.get_product_info("Hamdard book 11th class") == {
        "id": 1,
        "name": "Hamdard Book Class 11",
        "category": "Books",
        "retail_price": 850.0,
        "wholesale_price": 700.0,
        "stock": 12.0,
    }


def test_messaging_widget_resolves_contact_and_triggers_quick_send():
    from views.messaging_widget import MessagingWidget

    quick_tab = object()
    tabs = Mock()
    phone_input = Mock()
    message_edit = Mock()
    send_button = Mock()
    send_button.isEnabled.return_value = True
    widget = SimpleNamespace(
        customer_rows=[{"name": "Hamid Khan", "phone": "03001234567"}],
        _format_phone_number=MessagingWidget._format_phone_number,
        send_quick_message_btn=send_button,
        tabs=tabs,
        quick_tab=quick_tab,
        quick_phone_input=phone_input,
        quick_message_edit=message_edit,
    )

    result = MessagingWidget.send_assistant_message(widget, "Hamid", "hi")

    assert result == (True, "")
    tabs.setCurrentWidget.assert_called_once_with(quick_tab)
    phone_input.setText.assert_called_once_with("923001234567")
    message_edit.setPlainText.assert_called_once_with("hi")
    send_button.click.assert_called_once_with()


def test_agent_local_urdu_synonyms_dispatch_deep_actions():
    _application()
    agent = SuperPOSAgent()
    ledger_actions = []
    settings_actions = []
    inventory_actions = []
    agent.signal_ledger_action.connect(ledger_actions.append)
    agent.signal_settings_action.connect(settings_actions.append)
    agent.signal_inventory_action.connect(inventory_actions.append)

    agent.process_command("Qudus ka udhar kholo")
    agent.process_command("API setting kholo")
    agent.process_command("Product dhoondo register")

    assert ledger_actions == [
        {"module": "ledger", "action": "search_customer", "target": "Qudus"}
    ]
    assert settings_actions == [
        {"module": "settings", "action": "navigate_tab", "target": "api_keys"}
    ]
    assert inventory_actions == [
        {"module": "inventory", "action": "search_product", "target": "register"}
    ]


def test_agent_routes_sales_customer_selection():
    _application()
    agent = SuperPOSAgent()
    sales_actions = []
    agent.signal_sales_action.connect(sales_actions.append)

    agent.process_command("Sales counter kholo aur Qudus ko select karo")

    assert sales_actions == [{"module": "sales", "target_customer": "Qudus"}]


def test_agent_recovers_customer_when_gemini_omits_target(monkeypatch):
    _application()
    agent = SuperPOSAgent()
    agent.api_key = "test-key"
    sales_actions = []
    agent.signal_sales_action.connect(sales_actions.append)
    monkeypatch.setattr(ai_agent, "genai", object())
    monkeypatch.setattr(
        agent,
        "_ask_gemini",
        lambda _text: {"actions": [{"module": "sales"}], "reply": "Sales counter khol raha hoon."},
    )

    agent.process_command("Sales counter kholo aur Qudus ko select karo")

    assert sales_actions == [{"module": "sales", "target_customer": "Qudus"}]


def test_customer_name_fuzzy_match_handles_speech_typos():
    assert get_closest_match("Kudoos", ["Qudus", "Ayesha"]) == "Qudus"
    assert get_closest_match("Udoos", ["Qudus", "Ayesha"]) == "Qudus"
    assert get_closest_match("Unrelated", ["Qudus", "Ayesha"]) is None


def test_sales_action_selects_fuzzy_matched_khata_customer():
    customer_type = QComboBox()
    customer_type.addItem("Walk-in Customer", False)
    customer_type.addItem("Khata Customer", True)
    customer_combo = QComboBox()
    customer_combo.addItem("Qudus | 03001234567 | Prev Bal: Rs. 500")
    sales = SimpleNamespace(
        customer_type_combo=customer_type,
        khata_customer_combo=customer_combo,
    )

    SalesWindow.apply_assistant_action(
        sales,
        {"module": "sales", "target_customer": "Kudoos"},
    )

    assert customer_type.currentIndex() == 1
    assert customer_combo.currentIndex() == 0


def test_agent_reports_missing_api_key_without_network_call():
    _application()
    agent = SuperPOSAgent()

    assert "API key" in agent.process_command("What should I do today?")


def test_avatar_shows_listening_and_reply_feedback():
    _application()
    host = QWidget()
    avatar = FloatingAvatar(host)

    assert avatar.toolTip() == "Click to speak. Click again to stop."
    assert avatar.pixmap() is not None and not avatar.pixmap().isNull()
    assert avatar.width() == 150 and avatar.height() == 150
    assert not avatar.isHidden()
    assert not hasattr(avatar, "bubble")
    assert "background-color: transparent" in avatar.styleSheet()
    assert "border: none" in avatar.styleSheet()
    shadow = avatar.graphicsEffect()
    assert shadow.blurRadius() == 0

    QTest.mouseClick(avatar, Qt.MouseButton.LeftButton)
    assert shadow.blurRadius() == 28
    assert shadow.color() == QColor("#00FF00")
    QTest.mouseClick(avatar, Qt.MouseButton.LeftButton)
    assert shadow.blurRadius() == 0

    avatar.set_state("listening")
    assert avatar.toolTip() == "Listening... Click again to stop."
    assert shadow.blurRadius() == 28

    avatar.show_message("Theek hai, sales counter khol raha hoon.")
    assert avatar.toolTip().startswith("Theek hai")

    host.close()


def test_voice_worker_transcription_only_emits_text(monkeypatch):
    worker = voice_service.VoiceCommandThread(
        gemini_api_key="test-key",
        transcription_only=True,
    )
    worker._recording = True
    worker.frames = ["captured frame"]
    worker.stream = SimpleNamespace(stop=lambda: None, close=lambda: None)
    worker._to_wav_buffer = lambda _audio: BytesIO(b"audio")

    monkeypatch.setattr(
        voice_service,
        "np",
        SimpleNamespace(concatenate=lambda frames, axis=0: frames),
    )
    monkeypatch.setattr(
        voice_service,
        "genai",
        SimpleNamespace(Client=lambda **_kwargs: object()),
    )
    monkeypatch.setattr(
        voice_service,
        "types",
        SimpleNamespace(
            Part=SimpleNamespace(from_bytes=lambda **_kwargs: object()),
            GenerateContentConfig=lambda **kwargs: kwargs,
        ),
    )
    monkeypatch.setattr(
        worker,
        "_generate_with_model_retry",
        lambda *_args, **_kwargs: SimpleNamespace(text="stock manager kholo"),
    )
    transcripts = []
    worker.transcription_ready.connect(transcripts.append)

    worker._stop_and_process_impl()

    assert transcripts == ["stock manager kholo"]


def test_voice_worker_stops_after_silence(monkeypatch):
    import numpy as np

    worker = voice_service.VoiceCommandThread(silence_timeout=1.0)
    worker._recording = True
    worker._recording_started_at = 100.0
    times = iter((100.0, 101.1))
    monkeypatch.setattr(voice_service.time, "monotonic", lambda: next(times))

    worker.audio_callback(np.full((64, 1), 1000, dtype=np.int16), 64, None, None)
    worker.audio_callback(np.zeros((64, 1), dtype=np.int16), 64, None, None)

    assert worker._auto_stop_requested
    assert not worker._no_speech_detected


def test_voice_worker_times_out_when_no_speech_starts(monkeypatch):
    import numpy as np

    worker = voice_service.VoiceCommandThread(listen_timeout=5.0)
    worker._recording = True
    worker._recording_started_at = 100.0
    monkeypatch.setattr(voice_service.time, "monotonic", lambda: 105.0)

    worker.audio_callback(np.zeros((64, 1), dtype=np.int16), 64, None, None)

    assert worker._auto_stop_requested
    assert worker._no_speech_detected


def test_voice_worker_caps_long_phrase(monkeypatch):
    import numpy as np

    worker = voice_service.VoiceCommandThread(phrase_time_limit=10.0)
    worker._recording = True
    worker._recording_started_at = 100.0
    worker._speech_started_at = 100.0
    worker._last_speech_at = 109.0
    monkeypatch.setattr(voice_service.time, "monotonic", lambda: 110.0)

    worker.audio_callback(np.full((64, 1), 1000, dtype=np.int16), 64, None, None)

    assert worker._auto_stop_requested
    assert not worker._no_speech_detected


def test_dashboard_centers_avatar_on_watermark_after_resize():
    app = _application()
    db_manager = DatabaseManager(sqlite3.connect(":memory:"))
    dashboard = MainDashboardView(
        {"display_name": "Test", "role": "Manager"},
        db_manager=db_manager,
    )

    try:
        dashboard.resize(1400, 850)
        dashboard.show()
        app.processEvents()
        dashboard.resize(1100, 760)
        app.processEvents()

        avatar = dashboard.assistant_avatar
        assert avatar.isVisible()
        assert dashboard.assistant_footer.parent() is dashboard
        avatar_center = avatar.mapTo(dashboard.assistant_footer, QPoint(avatar.width() // 2, 0)).x()
        watermark_center = dashboard.watermark.mapTo(dashboard.assistant_footer, QPoint(dashboard.watermark.width() // 2, 0)).x()
        assert avatar_center == watermark_center
        assert avatar.geometry().bottom() + 1 == dashboard.watermark.y()
    finally:
        dashboard.close()
        db_manager.connection.close()


def test_avatar_stays_visible_when_cashier_statistics_panel_is_hidden():
    app = _application()
    db_manager = DatabaseManager(sqlite3.connect(":memory:"))
    dashboard = MainDashboardView(
        {"display_name": "Cashier", "role": "Cashier"},
        db_manager=db_manager,
    )

    try:
        dashboard.show()
        app.processEvents()

        assert dashboard.stats_panel.isHidden()
        assert dashboard.assistant_avatar.isVisible()
        assert dashboard.assistant_footer.isVisible()
    finally:
        dashboard.close()
        db_manager.connection.close()


def test_close_session_tile_uses_only_custom_label():
    app = _application()
    db_manager = DatabaseManager(sqlite3.connect(":memory:"))
    dashboard = MainDashboardView(
        {"display_name": "Test", "role": "Manager"},
        db_manager=db_manager,
    )

    try:
        close_button = dashboard.module_buttons["CLOSE SESSION"]
        close_labels = [
            label
            for label in dashboard.findChildren(QLabel)
            if label.objectName() == "ModuleText" and label.text() == "CLOSE SESSION"
        ]

        assert close_button.text() == ""
        assert close_button.accessibleName() == "CLOSE SESSION"
        assert len(close_labels) == 1
        assert close_button.findChildren(QLabel) == []
    finally:
        dashboard.close()
        db_manager.connection.close()


def test_invoice_history_action_column_and_buttons_keep_minimum_sizes():
    from PySide6.QtWidgets import QDoubleSpinBox, QHeaderView, QPushButton, QSizePolicy, QTableWidget
    from views.returns_history_window import ReturnsHistoryWindow

    _application()
    table = QTableWidget(0, 7)
    table.setHorizontalHeaderLabels([
        "Invoice #", "Date & Time", "Customer Name", "Total Amount",
        "Paid Cash", "Payment Status", "Action",
    ])
    ReturnsHistoryWindow._configure_invoice_action_column(table)

    assert table.horizontalHeader().sectionResizeMode(6) == QHeaderView.ResizeMode.Fixed
    assert table.columnWidth(6) == 280
    assert table.verticalHeader().minimumSectionSize() == 50
    assert table.verticalHeader().defaultSectionSize() == 50
    assert all(
        table.horizontalHeader().sectionResizeMode(column) == QHeaderView.ResizeMode.Stretch
        for column in range(6)
    )

    action_widget = ReturnsHistoryWindow._invoice_action_widget(SimpleNamespace(), 1)
    view_button, edit_button = action_widget.findChildren(QPushButton)
    margins = action_widget.layout().contentsMargins()
    assert view_button.minimumWidth() == 120
    assert edit_button.minimumWidth() == 150
    assert (margins.left(), margins.top(), margins.right(), margins.bottom()) == (0, 0, 0, 0)
    assert action_widget.sizePolicy().verticalPolicy() == QSizePolicy.Policy.Expanding
    assert all(
        button.sizePolicy().verticalPolicy() == QSizePolicy.Policy.Expanding
        for button in (view_button, edit_button)
    )

    history_window = ReturnsHistoryWindow(
        {"display_name": "Test", "role": "Manager"},
        database=sqlite3.connect(":memory:"),
    )
    try:
        return_table = history_window.return_items_table
        assert return_table.verticalHeader().minimumSectionSize() == 50
        assert return_table.verticalHeader().defaultSectionSize() == 50
        assert "QTableView::item { padding: 0px; margin: 0px; }" in return_table.styleSheet()
        history_window.connection.execute(
            """CREATE TABLE sale_items (
                id INTEGER PRIMARY KEY, sale_id INTEGER, item_name TEXT,
                barcode TEXT, unit_price REAL, quantity REAL, discount_percent REAL,
                total REAL, product_id INTEGER, unit TEXT
            )"""
        )
        history_window.connection.execute(
            """
            INSERT INTO sale_items(
                id, sale_id, item_name, barcode, unit_price, quantity,
                discount_percent, total, product_id, unit
            ) VALUES (1, 1, 'Notebook', 'NB-1', 50, 2, 0, 100, NULL, 'pcs')
            """
        )
        history_window.connection.commit()
        history_window._load_invoice_items(1)
        return_qty = return_table.cellWidget(0, 5)
        assert isinstance(return_qty, QDoubleSpinBox)
        assert return_qty.sizePolicy().verticalPolicy() == QSizePolicy.Policy.Expanding
    finally:
        history_window.close()


def test_settings_action_selects_ai_tab():
    tabs = Mock()
    tabs.count.return_value = 3
    tabs.tabText.side_effect = ["General", "AI Settings", "Appearance"]
    settings = SimpleNamespace(tabs=tabs)

    SystemSettingsWindow.apply_assistant_action(
        settings,
        {"action": "navigate_tab", "target": "api_keys"},
    )

    tabs.setCurrentIndex.assert_called_once_with(1)


def test_ledger_action_searches_customer():
    customer_search = Mock()
    customer_ledger = SimpleNamespace(search_input=customer_search)
    ledger = SimpleNamespace(tab_widget=Mock(), customer_ledger=customer_ledger)

    LedgerDialog.apply_assistant_action(
        ledger,
        {"action": "search_customer", "target": "Qudus"},
    )

    ledger.tab_widget.setCurrentWidget.assert_called_once_with(customer_ledger)
    customer_search.setText.assert_called_once_with("Qudus")
    customer_search.setFocus.assert_called_once_with()


def test_inventory_action_filters_product():
    search_input = Mock()
    inventory = SimpleNamespace(
        tabs=Mock(),
        search_input=search_input,
        search_timer=Mock(),
        load_inventory=Mock(),
    )

    InventoryWindow.apply_assistant_action(
        inventory,
        {"action": "search_product", "target": "register"},
    )

    inventory.tabs.setCurrentIndex.assert_called_once_with(0)
    search_input.setText.assert_called_once_with("register")
    inventory.search_timer.stop.assert_called_once_with()
    inventory.load_inventory.assert_called_once_with()