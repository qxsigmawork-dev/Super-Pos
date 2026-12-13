import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from google.oauth2.credentials import Credentials

from services.google_drive_backup import (
    GOOGLE_DRIVE_RECONNECT_REQUIRED,
    GOOGLE_DRIVE_SCOPES,
    GoogleDriveAuthorizationError,
    GoogleDriveBackupService,
    GoogleDriveError,
    OPENID_SCOPE,
    _load_credentials,
    backups_to_prune,
    backup_on_app_exit,
    create_database_snapshot,
    describe_google_drive_error,
    get_google_drive_connection_state,
    get_google_drive_token_path,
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


def _write_authorized_user_token(path, *, expiry=None):
    credentials = Credentials(
        token="test-access-token",
        refresh_token="test-refresh-token",
        token_uri="https://oauth2.googleapis.com/token",
        client_id="test-client",
        client_secret="test-secret",
        scopes=GOOGLE_DRIVE_SCOPES,
        expiry=expiry,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(credentials.to_json(), encoding="utf-8")


def test_google_drive_token_path_is_stable_across_working_and_packaged_paths(
    monkeypatch, tmp_path
):
    from services import google_drive_backup

    local_app_data = tmp_path / "local-app-data"
    working_directory = tmp_path / "working-directory"
    executable_directory = tmp_path / "packaged-app"
    working_directory.mkdir()
    executable_directory.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))

    monkeypatch.chdir(working_directory)
    development_token_path = get_google_drive_token_path()
    monkeypatch.chdir(executable_directory)
    monkeypatch.setattr(google_drive_backup.sys, "frozen", True, raising=False)
    monkeypatch.setattr(
        google_drive_backup.sys,
        "executable",
        str(executable_directory / "SuperPOS.exe"),
    )

    assert get_google_drive_token_path() == development_token_path
    assert development_token_path == (
        local_app_data / "SuperPOS" / "GoogleDrive" / "token.json"
    )


def test_refreshable_token_is_connected_and_refresh_is_persisted(
    monkeypatch, tmp_path
):
    from google.oauth2.credentials import Credentials as OAuthCredentials

    token_path = tmp_path / "token.json"
    expired_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=5)
    _write_authorized_user_token(token_path, expiry=expired_at)
    token_data = json.loads(token_path.read_text(encoding="utf-8"))
    token_data["scopes"] = [
        scope for scope in GOOGLE_DRIVE_SCOPES if scope != OPENID_SCOPE
    ]
    token_path.write_text(json.dumps(token_data), encoding="utf-8")

    state, detail = get_google_drive_connection_state(token_path)
    assert state == "connected"
    assert "refresh" in detail.lower()

    def refresh(credentials, request):
        assert request is not None
        assert credentials.scopes == GOOGLE_DRIVE_SCOPES
        assert OPENID_SCOPE in credentials.scopes
        credentials.token = "refreshed-access-token"
        credentials.expiry = (
            datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)
        )

    monkeypatch.setattr(OAuthCredentials, "refresh", refresh)
    credentials = _load_credentials(None, token_path, allow_oauth=False)

    assert credentials.valid
    assert get_google_drive_connection_state(token_path) == ("connected", "")
    assert Credentials.from_authorized_user_file(str(token_path)).token == (
        "refreshed-access-token"
    )


def test_corrupt_token_is_reported_and_can_be_replaced_during_reconnect(
    monkeypatch, tmp_path
):
    from google_auth_oauthlib.flow import InstalledAppFlow

    token_path = tmp_path / "token.json"
    credentials_path = tmp_path / "credentials.json"
    token_path.write_text("{corrupt", encoding="utf-8")
    credentials_path.write_text("{}", encoding="utf-8")

    state, detail = get_google_drive_connection_state(token_path)
    assert state == "reconnect"
    assert "invalid" in detail.lower()
    with pytest.raises(GoogleDriveAuthorizationError, match="token is invalid"):
        _load_credentials(None, token_path, allow_oauth=False)

    replacement = Credentials(
        token="replacement-access-token",
        refresh_token="replacement-refresh-token",
        token_uri="https://oauth2.googleapis.com/token",
        client_id="test-client",
        client_secret="test-secret",
        scopes=GOOGLE_DRIVE_SCOPES,
    )

    class FakeFlow:
        def run_local_server(self, **_kwargs):
            assert _kwargs["access_type"] == "offline"
            return replacement

    def build_flow(cls, path, scopes):
        assert cls is InstalledAppFlow
        assert path == str(credentials_path)
        assert scopes == GOOGLE_DRIVE_SCOPES
        return FakeFlow()

    monkeypatch.setattr(
        InstalledAppFlow,
        "from_client_secrets_file",
        classmethod(build_flow),
    )

    credentials = _load_credentials(
        credentials_path, token_path, allow_oauth=True
    )

    assert credentials.token == "replacement-access-token"
    assert get_google_drive_connection_state(token_path)[0] == "connected"


def test_token_with_null_refresh_fields_is_reported_as_needing_reconnect(tmp_path):
    token_path = tmp_path / "token.json"
    _write_authorized_user_token(token_path)
    token_data = json.loads(token_path.read_text(encoding="utf-8"))
    token_data["client_secret"] = None
    token_path.write_text(json.dumps(token_data), encoding="utf-8")

    state, detail = get_google_drive_connection_state(token_path)
    assert state == "reconnect"
    assert "client_secret" in detail
    with pytest.raises(GoogleDriveAuthorizationError, match="missing refresh data"):
        _load_credentials(None, token_path, allow_oauth=False)


def test_google_refresh_accepts_the_returned_openid_scope():
    from oauthlib.oauth2 import WebApplicationClient

    response = json.dumps(
        {
            "access_token": "test-access-token",
            "token_type": "Bearer",
            "expires_in": 3600,
            "scope": " ".join(GOOGLE_DRIVE_SCOPES),
        }
    )
    parsed = WebApplicationClient("test-client").parse_request_body_response(
        response, scope=GOOGLE_DRIVE_SCOPES
    )

    assert OPENID_SCOPE in parsed["scope"]


def test_missing_oauth_browser_callback_has_clear_error(monkeypatch, tmp_path):
    from google_auth_oauthlib.flow import InstalledAppFlow

    token_path = tmp_path / "token.json"
    credentials_path = tmp_path / "credentials.json"
    credentials_path.write_text("{}", encoding="utf-8")

    class FakeFlow:
        def run_local_server(self, **kwargs):
            assert kwargs["timeout_seconds"] == 90
            raise AttributeError("'NoneType' object has no attribute 'replace'")

    def build_flow(cls, path, scopes):
        assert cls is InstalledAppFlow
        assert path == str(credentials_path)
        assert scopes == GOOGLE_DRIVE_SCOPES
        return FakeFlow()

    monkeypatch.setattr(
        InstalledAppFlow,
        "from_client_secrets_file",
        classmethod(build_flow),
    )

    with pytest.raises(
        GoogleDriveAuthorizationError, match="did not receive a browser sign-in callback"
    ):
        _load_credentials(credentials_path, token_path, allow_oauth=True)


def test_invalid_grant_removes_revoked_token_and_reports_reconnect(monkeypatch, tmp_path):
    from google.auth.exceptions import RefreshError
    from google.oauth2.credentials import Credentials as OAuthCredentials

    token_path = tmp_path / "token.json"
    expired_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=5)
    _write_authorized_user_token(token_path, expiry=expired_at)

    def refresh(credentials, request):
        assert credentials.expired
        assert request is not None
        raise RefreshError("invalid_grant: Token has been expired or revoked.")

    monkeypatch.setattr(OAuthCredentials, "refresh", refresh)

    with pytest.raises(GoogleDriveAuthorizationError, match="expired or was revoked"):
        _load_credentials(None, token_path, allow_oauth=False)

    assert not token_path.exists()
    assert get_google_drive_connection_state(token_path)[0] == "disconnected"


def test_drive_errors_distinguish_network_and_api_failures():
    from google.auth.exceptions import RefreshError
    from googleapiclient.errors import HttpError
    from httplib2 import Response

    category, message = describe_google_drive_error(ConnectionError("network unreachable"))
    assert category == "network"
    assert "internet connection" in message.lower()
    assert "network unreachable" in message

    category, message = describe_google_drive_error(
        RefreshError("invalid_grant: Token has been expired or revoked.")
    )
    assert category == "authorization"
    assert "Reconnect your account" in message

    api_error = HttpError(
        Response({"status": "403"}),
        b'{"error":{"message":"Drive API access is disabled"}}',
    )
    category, message = describe_google_drive_error(api_error)
    assert category == "api"
    assert "HTTP 403" in message
    assert "Drive API access is disabled" in message


def test_folder_and_backup_metadata_ignore_null_drive_fields(tmp_path):
    class FakeRequest:
        def __init__(self, value):
            self.value = value

        def execute(self):
            return self.value

    class FakeFiles:
        def list(self, **kwargs):
            assert "q" in kwargs
            return FakeRequest({"files": [{"id": None}, {"name": "folder", "id": ""}]})

        def create(self, **kwargs):
            assert kwargs["body"]["mimeType"] == "application/vnd.google-apps.folder"
            return FakeRequest({"id": "valid-folder-id"})

    class FakeService:
        def files(self):
            return FakeFiles()

    service = GoogleDriveBackupService(None, database_path=tmp_path / "super_pos.db")
    assert service._get_backup_folder_id(FakeService()) == "valid-folder-id"
    with pytest.raises(ValueError, match="empty backup folder ID"):
        service._list_backups(FakeService(), None)
    with pytest.raises(ValueError, match="No Google Drive backup was selected"):
        service.restore_backup(None)

    class BackupFiles(FakeFiles):
        def list(self, **kwargs):
            assert "valid-folder-id" in kwargs["q"]
            return FakeRequest(
                {
                    "files": [
                        {
                            "id": "valid-backup-id",
                            "name": "super_pos_20261212_115800_000001_UTC.db",
                            "createdTime": None,
                        },
                        {
                            "id": None,
                            "name": "super_pos_20261212_115800_000002_UTC.db",
                        },
                        {"id": "no-name", "name": None},
                    ]
                }
            )

    class BackupService:
        def files(self):
            return BackupFiles()

    backups = service._list_backups(BackupService(), "valid-folder-id")
    assert backups == [
        {
            "id": "valid-backup-id",
            "name": "super_pos_20261212_115800_000001_UTC.db",
            "createdTime": "",
        }
    ]
    assert backups_to_prune(
        [{"id": "valid-backup-id", "createdTime": None}, {"id": None}]
    ) == []

    class MissingFolderIdFiles(FakeFiles):
        def create(self, **kwargs):
            assert kwargs["fields"] == "id"
            return FakeRequest({"id": None})

    class MissingFolderIdService:
        def files(self):
            return MissingFolderIdFiles()

    with pytest.raises(GoogleDriveError, match="valid ID for the backup folder"):
        service._get_backup_folder_id(MissingFolderIdService())


def test_account_email_rejects_a_null_profile_value(monkeypatch, tmp_path):
    from services import google_drive_backup

    class FakeUserInfo:
        def get(self):
            return self

        def execute(self):
            return {"email": None}

    class FakeOAuthService:
        def userinfo(self):
            return FakeUserInfo()

    def build_oauth_service(credentials):
        assert credentials is not None
        return FakeOAuthService()

    service = GoogleDriveBackupService(None, database_path=tmp_path / "super_pos.db")
    monkeypatch.setattr(service, "_credentials", lambda: object())
    monkeypatch.setattr(
        google_drive_backup,
        "_build_oauth_service",
        build_oauth_service,
    )

    with pytest.raises(RuntimeError, match="did not return an account email"):
        service.account_email()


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


def test_snapshot_and_restore_require_nonempty_paths():
    with pytest.raises(ValueError, match="database path is required"):
        create_database_snapshot(None, None)
    with pytest.raises(ValueError, match="database path is required"):
        restore_database_snapshot(None, None, None)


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
                (GOOGLE_DRIVE_RECONNECT_REQUIRED, "true"),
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
            GOOGLE_DRIVE_RECONNECT_REQUIRED: "true",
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


def test_backup_closes_snapshot_upload_handle_before_deleting_temp_file(
    monkeypatch, tmp_path
):
    database_path = tmp_path / "super_pos.db"
    _create_database(database_path, "upload")
    drive_backup = GoogleDriveBackupService(
        None, database_path=database_path, token_path=tmp_path / "token.json"
    )
    upload_state = {}

    class FakeRequest:
        def execute(self):
            assert not upload_state["stream"].closed
            assert upload_state["path"].is_file()
            return {"id": "uploaded-backup-id"}

    class FakeFiles:
        def create(self, *, body, media_body, fields):
            upload_state["path"] = Path(media_body._fd.name)
            upload_state["stream"] = media_body._fd
            assert body["parents"] == ["backup-folder-id"]
            assert fields == "id"
            return FakeRequest()

    class FakeDrive:
        def files(self):
            return FakeFiles()

    def get_backup_folder_id(service):
        assert service is not None
        return "backup-folder-id"

    def list_backups(service, folder_id):
        assert service is not None
        assert folder_id == "backup-folder-id"
        return []

    monkeypatch.setattr(drive_backup, "_service", lambda: FakeDrive())
    monkeypatch.setattr(drive_backup, "_get_backup_folder_id", get_backup_folder_id)
    monkeypatch.setattr(drive_backup, "_list_backups", list_backups)

    result = drive_backup.backup_now()

    assert result.startswith("Backup uploaded to Google Drive")
    assert upload_state["stream"].closed
    assert not upload_state["path"].exists()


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
    store.connection = sqlite3.connect(":memory:")
    monkeypatch.setattr(
        google_drive_backup,
        "get_google_drive_token_path",
        lambda: tmp_path / "token.json",
    )
    window = SystemSettingsWindow(db_manager=store)
    try:
        recycle_tab_index = next(
            index
            for index in range(window.tabs.count())
            if window.tabs.tabText(index) == "Recycle Bin"
        )
        recycle_tab = window.tabs.widget(recycle_tab_index)
        assert window.recycle_bin_widget.parentWidget() is recycle_tab
        assert window.delete_pin_enabled_check.parentWidget().parentWidget() is recycle_tab
        assert window.recycle_bin_widget.table.columnWidth(4) >= 150
        assert window.google_drive_connect_button.text() == "Connect Google Drive"
        assert window.google_drive_backup_button.text() == "Backup Now"
        assert window.google_drive_restore_button.text() == "Restore Backup"

        window.google_drive_auto_backup_check.setChecked(True)

        assert store.values["google_drive_auto_backup_on_exit"] == "true"
    finally:
        window.close()
        app.processEvents()
        store.connection.close()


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


def test_database_create_backup_tab_contains_drive_account_and_actions(
    monkeypatch, tmp_path
):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from services import google_drive_backup
    from views import database_hub_widget

    database_path = tmp_path / "super_pos.db"
    token_path = tmp_path / "token.json"
    _write_authorized_user_token(token_path)
    with closing(sqlite3.connect(database_path)) as connection:
        connection.execute(
            "CREATE TABLE app_settings (key TEXT PRIMARY KEY, value TEXT)"
        )
        connection.execute(
            "INSERT INTO app_settings(key, value) VALUES "
            "('google_drive_account_email', 'customer@example.com'), "
            "(?, 'false')",
            (GOOGLE_DRIVE_RECONNECT_REQUIRED,),
        )
        connection.commit()

    monkeypatch.setattr(database_hub_widget, "DB_PATH", str(database_path))
    monkeypatch.setattr(
        database_hub_widget,
        "get_resource_path",
        lambda resource: str(tmp_path / resource),
    )
    monkeypatch.setattr(
        google_drive_backup,
        "get_google_drive_token_path",
        lambda: token_path,
    )
    app = QApplication.instance() or QApplication([])
    widget = database_hub_widget.DatabaseBackupWidget()
    try:
        assert widget.google_drive_connect_button.text() == "Connect Google Drive"
        assert (
            widget.google_drive_account_menu_button.text()
            == "Switch / Disconnect Account"
        )
        assert widget.google_drive_account_label.text().startswith(
            "Connected Google account: customer@example.com"
        )
        assert widget.google_drive_backup_button.text() == "Backup Now"
        assert widget.google_drive_restore_button.text() == "Restore Backup"
        started_workers = []

        class FakeSignal:
            def connect(self, callback):
                self.callback = callback

            def emit(self):
                self.callback()

        class FakeWorker:
            def __init__(
                self, operation, worker_database_path, credentials_path, *, file_id=""
            ):
                self.operation = operation
                self.database_path = worker_database_path
                self.credentials_path = credentials_path
                self.file_id = file_id
                self.result = FakeSignal()
                self.finished = FakeSignal()
                started_workers.append(self)

            def setParent(self, parent):
                assert parent is not None

            def start(self):
                self.finished.emit()

            def deleteLater(self):
                pass

        monkeypatch.setattr(database_hub_widget, "DatabaseDriveWorker", FakeWorker)
        monkeypatch.setattr(
            widget,
            "_choose_google_drive_credentials",
            lambda: pytest.fail("A saved token must be enough to start a backup."),
        )
        widget._google_drive_credentials_path = ""
        widget._start_google_drive_operation("backup")

        assert len(started_workers) == 1
        assert started_workers[0].credentials_path is None

        def ignore_warning(*args):
            assert args[1] == "Google Drive"

        monkeypatch.setattr(
            database_hub_widget.QMessageBox, "warning", ignore_warning
        )
        widget._handle_google_drive_result(
            "backup",
            False,
            "Google Drive authorization has expired. Reconnect your account.",
            "authorization",
        )
        with closing(sqlite3.connect(database_path)) as connection:
            assert connection.execute(
                "SELECT value FROM app_settings WHERE key = ?",
                (GOOGLE_DRIVE_RECONNECT_REQUIRED,),
            ).fetchone()[0] == "true"
        widget._load_google_drive_settings()
        assert "needs reconnection" in widget.google_drive_account_label.text().lower()

        widget._handle_google_drive_result(
            "connect", True, "customer@example.com", None
        )
        with closing(sqlite3.connect(database_path)) as connection:
            assert connection.execute(
                "SELECT value FROM app_settings WHERE key = ?",
                (GOOGLE_DRIVE_RECONNECT_REQUIRED,),
            ).fetchone()[0] == "false"

        widget.google_drive_auto_backup_check.setChecked(True)
        with closing(sqlite3.connect(database_path)) as connection:
            assert connection.execute(
                "SELECT value FROM app_settings "
                "WHERE key='google_drive_auto_backup_on_exit'"
            ).fetchone()[0] == "true"
    finally:
        widget.close()
        app.processEvents()
