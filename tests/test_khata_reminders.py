import sqlite3
from datetime import datetime, timedelta

import pytest

import services.khata_reminder_service as reminder_service
from services.khata_reminder_service import KhataReminderWorker
from utils.khata_reminders import (
    DEFAULT_KHATA_REMINDER_TEMPLATE,
    ensure_khata_reminder_schema,
    reminder_is_due,
)


def test_reminder_schema_migration_is_idempotent_and_preserves_customers():
    connection = sqlite3.connect(":memory:")
    connection.execute(
        "CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL)"
    )
    connection.execute("INSERT INTO customers(name) VALUES('Existing customer')")

    ensure_khata_reminder_schema(connection)
    ensure_khata_reminder_schema(connection)

    columns = {
        row[1] for row in connection.execute("PRAGMA table_info(customers)")
    }
    customer = connection.execute(
        """
        SELECT name, auto_reminder_enabled, reminder_interval_days,
               last_reminder_sent_at
        FROM customers
        """
    ).fetchone()
    settings = dict(connection.execute("SELECT key, value FROM app_settings"))

    assert {
        "auto_reminder_enabled",
        "reminder_interval_days",
        "last_reminder_sent_at",
    } <= columns
    assert customer == ("Existing customer", 0, None, None)
    assert settings["auto_khata_reminder_enabled"] == "false"
    assert settings["default_khata_reminder_days"] == "7"
    assert settings["khata_reminder_template"] == DEFAULT_KHATA_REMINDER_TEMPLATE


def test_reminder_due_check_uses_interval_and_handles_missing_or_invalid_dates():
    now = datetime.now().astimezone()

    assert reminder_is_due(None, now, 7)
    assert reminder_is_due("not-an-iso-timestamp", now, 7)
    assert not reminder_is_due(
        (now - timedelta(days=6, hours=23)).isoformat(), now, 7
    )
    assert reminder_is_due((now - timedelta(days=7)).isoformat(), now, 7)


def test_template_formats_supported_values_and_rejects_unknown_placeholders():
    message = KhataReminderWorker._format_message(
        "Salam {customer_name}: {balance} Rs due at {shop_name}.",
        customer_name="Ayesha",
        balance=1250.5,
        shop_name="SuperPOS",
    )

    assert message == "Salam Ayesha: 1,250.50 Rs due at SuperPOS."
    with pytest.raises(KeyError):
        KhataReminderWorker._format_message(
            "Hello {customer}",
            customer_name="Ayesha",
            balance=10,
            shop_name="SuperPOS",
        )


def test_customer_interval_overrides_global_default_or_uses_global_when_empty():
    assert KhataReminderWorker._parse_interval(5, default=7) == 5
    assert KhataReminderWorker._parse_interval(0, default=7) == 7
    assert KhataReminderWorker._parse_interval(120, default=7) == 90


@pytest.mark.parametrize(
    ("bridge_status", "expected_sent"),
    [("connected", True), ("waiting_for_scan", False)],
)
def test_worker_sends_only_when_bridge_is_connected_and_marks_success(
    tmp_path, monkeypatch, bridge_status, expected_sent
):
    database_path = tmp_path / "reminders.db"
    connection = sqlite3.connect(database_path)
    connection.executescript(
        """
        CREATE TABLE customers (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            phone TEXT,
            is_khata INTEGER DEFAULT 1,
            opening_balance REAL DEFAULT 0
        );
        CREATE TABLE customer_ledger (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL,
            debit REAL NOT NULL DEFAULT 0,
            credit REAL NOT NULL DEFAULT 0
        );
        """
    )
    ensure_khata_reminder_schema(connection)
    connection.execute(
        "INSERT INTO customers(name, phone, auto_reminder_enabled) VALUES(?,?,1)",
        ("Ayesha", "03001234567"),
    )
    connection.execute(
        "INSERT INTO customer_ledger(customer_id, debit) VALUES(1, 1250.5)"
    )
    connection.execute(
        "INSERT INTO app_settings(key, value) VALUES('shop_name', 'SuperPOS')"
    )
    connection.execute(
        "UPDATE app_settings SET value='true' "
        "WHERE key='auto_khata_reminder_enabled'"
    )
    connection.execute(
        "UPDATE app_settings SET value='Reminder for {customer_name}: "
        "{balance} Rs at {shop_name}' WHERE key='khata_reminder_template'"
    )
    connection.commit()
    connection.close()

    sent_requests = []

    class FakeResponse:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    class FakeRequests:
        RequestException = Exception

        @staticmethod
        def get(url, timeout):
            return FakeResponse({"status": bridge_status})

        @staticmethod
        def post(url, json, timeout):
            sent_requests.append({"url": url, "json": json})
            return FakeResponse({"status": "success"})

    monkeypatch.setattr(
        reminder_service,
        "get_db_connection",
        lambda: sqlite3.connect(database_path),
    )
    monkeypatch.setattr(reminder_service, "requests", FakeRequests)
    monkeypatch.setattr(reminder_service, "_log", lambda *_args, **_kwargs: None)

    KhataReminderWorker().run()

    assert len(sent_requests) == int(expected_sent)
    if expected_sent:
        assert sent_requests[0]["json"] == {
            "number": "923001234567",
            "message": "Reminder for Ayesha: 1,250.50 Rs at SuperPOS",
        }
    verification = sqlite3.connect(database_path)
    last_sent = verification.execute(
        "SELECT last_reminder_sent_at FROM customers WHERE id = 1"
    ).fetchone()[0]
    verification.close()
    if expected_sent:
        assert datetime.fromisoformat(last_sent).tzinfo is not None
    else:
        assert last_sent is None
