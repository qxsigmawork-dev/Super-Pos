from __future__ import annotations

import os
import re
import sqlite3
import tempfile
import threading
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


BACKUP_FOLDER_NAME = "SuperPOS_Backups"
BACKUP_NAME_PATTERN = re.compile(r"^super_pos_\d{8}_\d{6}_\d{6}_UTC\.db$")
DRIVE_SCOPE = ("https://www.googleapis.com/auth/drive.file",)
PRESERVED_SETTINGS = (
    "google_drive_credentials_path",
    "google_drive_auto_backup_on_exit",
    "google_drive_last_backup_status",
)
_BACKUP_LOCK = threading.Lock()


def backups_to_prune(backups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    newest_first = sorted(
        backups,
        key=lambda item: item.get("createdTime", ""),
        reverse=True,
    )
    return newest_first[20:]


def get_google_drive_data_dir() -> Path:
    """Return a per-user location for OAuth tokens and local restore safety copies."""
    root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    data_dir = root / "SuperPOS" / "GoogleDrive"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_google_drive_token_path() -> Path:
    return get_google_drive_data_dir() / "token.json"


def _validate_database(path: Path) -> None:
    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError("The database backup is missing or empty.")

    try:
        with closing(sqlite3.connect(str(path), timeout=30)) as connection:
            result = connection.execute("PRAGMA quick_check").fetchone()
            table_count = connection.execute(
                "SELECT COUNT(*) FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchone()[0]
    except sqlite3.Error as error:
        raise ValueError(f"The database backup is not a readable SQLite database: {error}") from error

    if not result or result[0] != "ok":
        raise ValueError("The database backup failed SQLite's integrity check.")
    if table_count == 0:
        raise ValueError("The database backup does not contain any application tables.")


def create_database_snapshot(database_path: str | Path, destination_path: str | Path) -> Path:
    """Create a consistent SQLite snapshot through the online backup API."""
    source_path = Path(database_path)
    destination = Path(destination_path)
    if source_path.resolve() == destination.resolve():
        raise ValueError("A database snapshot cannot overwrite the live database.")
    if not source_path.is_file():
        raise FileNotFoundError(f"Database not found: {source_path}")

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
        with closing(sqlite3.connect(str(source_path), timeout=30)) as source:
            with closing(sqlite3.connect(str(temporary_path), timeout=30)) as snapshot:
                source.backup(snapshot, pages=256, sleep=0.1)
        _validate_database(temporary_path)
        os.replace(temporary_path, destination)
    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()
    return destination


def restore_database_snapshot(
    database_path: str | Path,
    backup_path: str | Path,
    safety_backup_path: str | Path,
) -> Path:
    """Validate a backup, preserve the current DB, then restore through SQLite's backup API."""
    database = Path(database_path)
    backup = Path(backup_path)
    safety_backup = Path(safety_backup_path)
    if database.resolve() == backup.resolve():
        raise ValueError("The selected backup is the live database.")
    _validate_database(backup)
    create_database_snapshot(database, safety_backup)

    try:
        with closing(sqlite3.connect(str(database), timeout=30)) as current:
            try:
                placeholders = ",".join("?" for _ in PRESERVED_SETTINGS)
                preserved_settings = current.execute(
                    f"SELECT key, value FROM app_settings WHERE key IN ({placeholders})",
                    PRESERVED_SETTINGS,
                ).fetchall()
            except sqlite3.OperationalError as error:
                if "no such table" not in str(error).lower():
                    raise
                preserved_settings = []
        with closing(sqlite3.connect(str(backup), timeout=30)) as source:
            with closing(sqlite3.connect(str(database), timeout=30)) as destination:
                source.backup(destination, pages=256, sleep=0.1)
        if preserved_settings:
            with closing(sqlite3.connect(str(database), timeout=30)) as destination:
                destination.execute(
                    "CREATE TABLE IF NOT EXISTS app_settings "
                    "(key TEXT PRIMARY KEY, value TEXT)"
                )
                destination.executemany(
                    "INSERT INTO app_settings(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    preserved_settings,
                )
                destination.commit()
        _validate_database(database)
    except Exception as restore_error:
        try:
            with closing(sqlite3.connect(str(safety_backup), timeout=30)) as source:
                with closing(sqlite3.connect(str(database), timeout=30)) as destination:
                    source.backup(destination, pages=256, sleep=0.1)
        except Exception as rollback_error:
            raise RuntimeError(
                f"Restore failed ({restore_error}); recovery from the safety copy also failed "
                f"({rollback_error}). Safety copy: {safety_backup}"
            ) from restore_error
        raise RuntimeError(
            f"Restore failed; the original database was recovered from {safety_backup}: "
            f"{restore_error}"
        ) from restore_error
    return safety_backup


def _load_credentials(credentials_path: Path, token_path: Path, *, allow_oauth: bool) -> Any:
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as error:
        raise RuntimeError(f"Google Drive OAuth dependencies could not be loaded: {error}") from error

    credentials = None
    if token_path.is_file():
        try:
            credentials = Credentials.from_authorized_user_file(
                str(token_path), DRIVE_SCOPE
            )
        except (OSError, ValueError) as error:
            if not allow_oauth:
                raise RuntimeError(
                    "The saved Google Drive token is invalid. Reconnect Google Drive in Settings."
                ) from error
        if credentials and credentials.expired and credentials.refresh_token:
            try:
                credentials.refresh(Request())
            except Exception as error:
                if not allow_oauth:
                    raise RuntimeError(
                        f"Google Drive token refresh failed. Reconnect in Settings: {error}"
                    ) from error
                credentials = None

    if not credentials or not credentials.valid:
        if not allow_oauth:
            raise RuntimeError("Google Drive is not connected. Connect your account in Settings.")
        if not credentials_path.is_file():
            raise FileNotFoundError(
                f"OAuth credentials file not found: {credentials_path}. Select credentials.json."
            )
        flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), DRIVE_SCOPE)
        credentials = flow.run_local_server(
            port=0,
            open_browser=True,
            timeout_seconds=90,
        )

    token_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_token: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=token_path.parent,
            prefix=".token-",
            suffix=".tmp",
            delete=False,
        ) as token_file:
            temporary_token = Path(token_file.name)
            token_file.write(credentials.to_json())
        os.replace(temporary_token, token_path)
    finally:
        if temporary_token and temporary_token.exists():
            temporary_token.unlink()
    try:
        token_path.chmod(0o600)
    except OSError:
        pass
    return credentials


def _build_drive_service(credentials: Any) -> Any:
    try:
        import httplib2
        from google_auth_httplib2 import AuthorizedHttp
        from googleapiclient.discovery import build
    except ImportError as error:
        raise RuntimeError(f"Google Drive API dependencies could not be loaded: {error}") from error

    authorized_http = AuthorizedHttp(credentials, http=httplib2.Http(timeout=30))
    return build("drive", "v3", http=authorized_http, cache_discovery=False)


class GoogleDriveBackupService:
    def __init__(
        self,
        credentials_path: str | Path,
        *,
        database_path: str | Path,
        token_path: str | Path | None = None,
    ):
        self.credentials_path = Path(credentials_path)
        self.database_path = Path(database_path)
        self.token_path = Path(token_path) if token_path else get_google_drive_token_path()

    def _service(self, *, allow_oauth: bool = False) -> Any:
        credentials = _load_credentials(
            self.credentials_path,
            self.token_path,
            allow_oauth=allow_oauth,
        )
        return _build_drive_service(credentials)

    def connect(self) -> str:
        service = self._service(allow_oauth=True)
        service.files().list(pageSize=1, fields="files(id)").execute()
        return "Google Drive connected."

    def _get_backup_folder_id(self, service: Any) -> str:
        response = (
            service.files()
            .list(
                q=(
                    "mimeType = 'application/vnd.google-apps.folder' and "
                    f"name = '{BACKUP_FOLDER_NAME}' and trashed = false"
                ),
                spaces="drive",
                pageSize=100,
                fields="files(id,name)",
            )
            .execute()
        )
        folders = response.get("files", [])
        if folders:
            return folders[0]["id"]

        folder = (
            service.files()
            .create(
                body={
                    "name": BACKUP_FOLDER_NAME,
                    "mimeType": "application/vnd.google-apps.folder",
                },
                fields="id",
            )
            .execute()
        )
        return folder["id"]

    def _list_backups(self, service: Any, folder_id: str) -> list[dict[str, Any]]:
        backups: list[dict[str, Any]] = []
        page_token = None
        while True:
            response = (
                service.files()
                .list(
                    q=f"'{folder_id}' in parents and trashed = false",
                    spaces="drive",
                    pageSize=100,
                    orderBy="createdTime desc",
                    pageToken=page_token,
                    fields="nextPageToken,files(id,name,createdTime,size)",
                )
                .execute()
            )
            backups.extend(
                item
                for item in response.get("files", [])
                if BACKUP_NAME_PATTERN.fullmatch(item.get("name", ""))
            )
            page_token = response.get("nextPageToken")
            if not page_token:
                break
        return backups

    def list_backups(self) -> list[dict[str, Any]]:
        service = self._service()
        folder_id = self._get_backup_folder_id(service)
        return self._list_backups(service, folder_id)

    def backup_now(self) -> str:
        if not _BACKUP_LOCK.acquire(blocking=False):
            raise RuntimeError("A Google Drive backup is already in progress.")
        snapshot_path: Path | None = None
        try:
            service = self._service()
            folder_id = self._get_backup_folder_id(service)
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
            filename = f"super_pos_{timestamp}_UTC.db"

            with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as temporary:
                snapshot_path = Path(temporary.name)
            snapshot_path.unlink()
            create_database_snapshot(self.database_path, snapshot_path)

            try:
                from googleapiclient.http import MediaFileUpload
            except ImportError as error:
                raise RuntimeError(
                    f"Google Drive upload dependencies could not be loaded: {error}"
                ) from error

            media = MediaFileUpload(
                str(snapshot_path),
                mimetype="application/x-sqlite3",
                resumable=True,
            )
            service.files().create(
                body={"name": filename, "parents": [folder_id]},
                media_body=media,
                fields="id",
            ).execute()

            backups = self._list_backups(service, folder_id)
            retention_warning = ""
            for old_backup in backups_to_prune(backups):
                try:
                    service.files().delete(fileId=old_backup["id"]).execute()
                except Exception as error:
                    retention_warning = f" Backup uploaded, but retention cleanup failed: {error}"
                    break
            return f"Backup uploaded to Google Drive as {filename}.{retention_warning}"
        finally:
            if snapshot_path and snapshot_path.exists():
                snapshot_path.unlink()
            _BACKUP_LOCK.release()

    def restore_backup(self, file_id: str) -> str:
        if not file_id:
            raise ValueError("No Google Drive backup was selected.")
        if not _BACKUP_LOCK.acquire(blocking=False):
            raise RuntimeError("A Google Drive backup or restore is already in progress.")

        downloaded_path: Path | None = None
        try:
            service = self._service()
            folder_id = self._get_backup_folder_id(service)
            known_backups = self._list_backups(service, folder_id)
            if not any(item.get("id") == file_id for item in known_backups):
                raise ValueError("The selected file is not a SuperPOS backup in Google Drive.")
            try:
                from googleapiclient.http import MediaIoBaseDownload
            except ImportError as error:
                raise RuntimeError(
                    f"Google Drive download dependencies could not be loaded: {error}"
                ) from error

            with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as temporary:
                downloaded_path = Path(temporary.name)
                downloader = MediaIoBaseDownload(
                    temporary,
                    service.files().get_media(fileId=file_id),
                    chunksize=1024 * 1024,
                )
                done = False
                while not done:
                    _, done = downloader.next_chunk()

            timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
            safety_path = (
                get_google_drive_data_dir()
                / "local_safety_backups"
                / f"before_restore_{timestamp}_UTC.db"
            )
            restore_database_snapshot(self.database_path, downloaded_path, safety_path)
            return f"Database restored. Previous data is preserved at {safety_path}."
        finally:
            if downloaded_path and downloaded_path.exists():
                downloaded_path.unlink()
            _BACKUP_LOCK.release()


def backup_on_app_exit(database_path: str | Path) -> None:
    """Run the opt-in exit backup off the UI thread, with a bounded shutdown wait."""
    try:
        with closing(sqlite3.connect(str(database_path), timeout=5)) as connection:
            row = connection.execute(
                "SELECT value FROM app_settings "
                "WHERE key = 'google_drive_auto_backup_on_exit'"
            ).fetchone()
            credentials_row = connection.execute(
                "SELECT value FROM app_settings "
                "WHERE key = 'google_drive_credentials_path'"
            ).fetchone()
    except sqlite3.OperationalError as error:
        if "no such table" in str(error).lower():
            return
        print(f"Google Drive exit backup could not read settings: {error}")
        return
    except sqlite3.Error as error:
        print(f"Google Drive exit backup could not read settings: {error}")
        return

    enabled = bool(row and str(row[0]).strip().lower() in {"1", "true", "yes", "on"})
    credentials_path = str(credentials_row[0]) if credentials_row and credentials_row[0] else ""
    if not enabled:
        return
    if not credentials_path:
        message = "Auto-backup is enabled, but credentials.json is not configured."
        print(f"Google Drive exit backup: {message}")
        _save_exit_backup_status(database_path, message)
        return

    errors: list[str] = []
    results: list[str] = []

    def run_backup() -> None:
        try:
            results.append(
                GoogleDriveBackupService(
                    credentials_path, database_path=database_path
                ).backup_now()
            )
        except Exception as error:
            errors.append(str(error))

    worker = threading.Thread(target=run_backup, name="GoogleDriveExitBackup", daemon=True)
    worker.start()
    worker.join(timeout=120)
    if worker.is_alive():
        message = "Auto-backup timed out after 120 seconds."
        print(f"Google Drive exit backup: {message}")
    elif errors:
        message = f"Auto-backup failed: {errors[0]}"
        print(f"Google Drive exit backup: {message}")
    else:
        message = results[0] if results else "Auto-backup completed without a result."
    _save_exit_backup_status(database_path, message)


def _save_exit_backup_status(database_path: str | Path, message: str) -> None:
    try:
        with closing(sqlite3.connect(str(database_path), timeout=5)) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS app_settings "
                "(key TEXT PRIMARY KEY, value TEXT)"
            )
            connection.execute(
                "INSERT INTO app_settings(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("google_drive_last_backup_status", message),
            )
            connection.commit()
    except sqlite3.Error as error:
        print(f"Google Drive exit backup status could not be saved: {error}")
