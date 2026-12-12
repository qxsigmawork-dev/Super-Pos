import sqlite3
from contextlib import closing

import pytest

from services.google_drive_backup import (
    backups_to_prune,
    backup_on_app_exit,
    create_database_snapshot,
    restore_database_snapshot,
)


def _create_database(path, value):
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE items (name TEXT NOT NULL)")
        connection.execute("INSERT INTO items(name) VALUES (?)", (value,))
        connection.commit()


def _read_items(path):
    with closing(sqlite3.connect(path)) as connection:
        return [
            row[0]
            for row in connection.execute("SELECT name FROM items ORDER BY name")
        ]


def test_snapshot_uses_committed_state_while_another_connection_has_a_transaction(tmp_path):
    database_path = tmp_path / "super_pos.db"
    snapshot_path = tmp_path / "snapshot.db"
    _create_database(database_path, "committed")

    writer = sqlite3.connect(database_path)
    try:
        writer.execute("PRAGMA journal_mode = WAL")
        writer.execute("BEGIN")
        writer.execute("INSERT INTO items(name) VALUES ('uncommitted')")

        create_database_snapshot(database_path, snapshot_path)

        assert _read_items(snapshot_path) == ["committed"]
    finally:
        writer.rollback()
        writer.close()


def test_restore_preserves_a_recoverable_copy_of_the_live_database(tmp_path):
    database_path = tmp_path / "super_pos.db"
    backup_path = tmp_path / "drive_backup.db"
    safety_path = tmp_path / "before_restore.db"
    _create_database(database_path, "current")
    _create_database(backup_path, "restored")

    result = restore_database_snapshot(database_path, backup_path, safety_path)

    assert result == safety_path
    assert _read_items(database_path) == ["restored"]
    assert _read_items(safety_path) == ["current"]


def test_restore_keeps_the_current_google_drive_preferences(tmp_path):
    database_path = tmp_path / "super_pos.db"
    backup_path = tmp_path / "drive_backup.db"
    safety_path = tmp_path / "before_restore.db"
    _create_database(database_path, "current")
    _create_database(backup_path, "restored")
    with closing(sqlite3.connect(database_path)) as connection:
        connection.execute(
            "CREATE TABLE app_settings (key TEXT PRIMARY KEY, value TEXT)"
        )
        connection.executemany(
            "INSERT INTO app_settings(key, value) VALUES(?, ?)",
            [
                ("google_drive_credentials_path", "C:/user/credentials.json"),
                ("google_drive_auto_backup_on_exit", "true"),
            ],
        )
        connection.commit()

    restore_database_snapshot(database_path, backup_path, safety_path)

    with closing(sqlite3.connect(database_path)) as connection:
        assert dict(
            connection.execute(
                "SELECT key, value FROM app_settings WHERE key LIKE 'google_drive_%'"
            )
        ) == {
            "google_drive_credentials_path": "C:/user/credentials.json",
            "google_drive_auto_backup_on_exit": "true",
        }


def test_invalid_restore_is_rejected_without_changing_live_data(tmp_path):
    database_path = tmp_path / "super_pos.db"
    invalid_backup = tmp_path / "invalid.db"
    safety_path = tmp_path / "before_restore.db"
    _create_database(database_path, "current")
    invalid_backup.write_bytes(b"not a database")

    with pytest.raises(ValueError, match="readable SQLite"):
        restore_database_snapshot(database_path, invalid_backup, safety_path)

    assert _read_items(database_path) == ["current"]
    assert not safety_path.exists()


def test_drive_retention_prunes_only_backups_older_than_the_newest_twenty():
    backups = [
        {"id": str(index), "createdTime": f"2026-01-{index:02d}T00:00:00Z"}
        for index in range(1, 26)
    ]

    assert [item["id"] for item in backups_to_prune(backups)] == [
        "5",
        "4",
        "3",
        "2",
        "1",
    ]


def test_settings_exposes_drive_actions_and_persists_exit_backup_toggle(
    monkeypatch, tmp_path
):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from services import google_drive_backup
    from views.system_settings_window import SystemSettingsWindow

    class SettingsStore:
        def __init__(self):
            self.values = {}

        def get_setting(self, key, default=""):
            return self.values.get(key, default)

        def set_setting(self, key, value):
            self.values[key] = value

    app = QApplication.instance() or QApplication([])
    store = SettingsStore()
    monkeypatch.setattr(
        google_drive_backup,
        "get_google_drive_token_path",
        lambda: tmp_path / "token.json",
    )
    window = SystemSettingsWindow(db_manager=store)
    try:
        assert window.google_drive_connect_button.text() == "Connect Google Drive"
        assert window.google_drive_backup_button.text() == "Backup Now"
        assert window.google_drive_restore_button.text() == "Restore Backup"

        window.google_drive_auto_backup_check.setChecked(True)

        assert store.values["google_drive_auto_backup_on_exit"] == "true"
    finally:
        window.close()
        app.processEvents()


def test_enabled_exit_backup_runs_and_persists_its_status(monkeypatch, tmp_path):
    database_path = tmp_path / "super_pos.db"
    _create_database(database_path, "current")
    with closing(sqlite3.connect(database_path)) as connection:
        connection.execute(
            "CREATE TABLE app_settings (key TEXT PRIMARY KEY, value TEXT)"
        )
        connection.executemany(
            "INSERT INTO app_settings(key, value) VALUES(?, ?)",
            [
                ("google_drive_auto_backup_on_exit", "true"),
                ("google_drive_credentials_path", "credentials.json"),
            ],
        )
        connection.commit()

    expected_database_path = database_path

    class FakeDriveBackupService:
        def __init__(self, credentials_path, *, database_path):
            assert credentials_path == "credentials.json"
            assert database_path == expected_database_path

        def backup_now(self):
            return "Backup uploaded."

    monkeypatch.setattr(
        "services.google_drive_backup.GoogleDriveBackupService",
        FakeDriveBackupService,
    )

    backup_on_app_exit(database_path)

    with closing(sqlite3.connect(database_path)) as connection:
        status = connection.execute(
            "SELECT value FROM app_settings "
            "WHERE key = 'google_drive_last_backup_status'"
        ).fetchone()[0]
    assert status == "Backup uploaded."
