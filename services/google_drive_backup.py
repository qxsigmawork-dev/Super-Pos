from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import sys
import tempfile
import threading
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


BACKUP_FOLDER_NAME = "SuperPOS_Backups"
BACKUP_NAME_PATTERN = re.compile(r"^super_pos_\d{8}_\d{6}_\d{6}_UTC\.db$")
DRIVE_SCOPE = ("https://www.googleapis.com/auth/drive.file",)
OPENID_SCOPE = "openid"
OAUTH_EMAIL_SCOPE = "https://www.googleapis.com/auth/userinfo.email"
GOOGLE_DRIVE_SCOPES = (DRIVE_SCOPE[0], OPENID_SCOPE, OAUTH_EMAIL_SCOPE)
GOOGLE_DRIVE_RECONNECT_REQUIRED = "google_drive_reconnect_required"
PRESERVED_SETTINGS = (
    "google_drive_credentials_path",
    "google_drive_auto_backup_on_exit",
    "google_drive_last_backup_status",
    "google_drive_account_email",
    GOOGLE_DRIVE_RECONNECT_REQUIRED,
)
_BACKUP_LOCK = threading.Lock()


class GoogleDriveError(RuntimeError):
    pass


class GoogleDriveAuthorizationError(GoogleDriveError):
    pass


class GoogleDriveNetworkError(GoogleDriveError):
    pass


def _nonempty_string(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _required_path(value: str | Path | None, label: str) -> Path:
    if value is None or not _nonempty_string(str(value)):
        raise ValueError(f"A {label} path is required.")
    return Path(value)


def _missing_refresh_fields(credentials: Any) -> list[str]:
    required_fields = ("refresh_token", "token_uri", "client_id", "client_secret")
    return [
        field
        for field in required_fields
        if not _nonempty_string(getattr(credentials, field, None))
    ]


def backups_to_prune(backups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    valid_backups = [
        item
        for item in backups
        if isinstance(item, dict) and _nonempty_string(item.get("id"))
    ]
    newest_first = sorted(
        valid_backups,
        key=lambda item: _nonempty_string(item.get("createdTime")),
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
    """Use one per-user token location regardless of cwd or app packaging."""
    return get_google_drive_data_dir() / "token.json"


def get_google_drive_connection_state(
    token_path: str | Path | None = None,
) -> tuple[str, str]:
    """Inspect saved credentials locally without making a network request."""
    saved_token_path = Path(token_path) if token_path else get_google_drive_token_path()
    if not saved_token_path.is_file():
        return "disconnected", ""

    try:
        from google.oauth2.credentials import Credentials
    except ImportError as error:
        return "unavailable", f"Google OAuth dependencies could not be loaded: {error}"

    try:
        credentials = Credentials.from_authorized_user_file(
            str(saved_token_path), GOOGLE_DRIVE_SCOPES
        )
        if credentials.refresh_token:
            missing_fields = _missing_refresh_fields(credentials)
            if missing_fields:
                return (
                    "reconnect",
                    "The saved Google Drive token is missing refresh data "
                    f"({', '.join(missing_fields)}). Reconnect your account.",
                )
        if credentials.valid:
            return "connected", ""
        if credentials.expired and credentials.refresh_token:
            return "connected", "The saved token will refresh when Drive is next used."
        if not _nonempty_string(credentials.token):
            return "reconnect", "The saved Google Drive token has no access token."
    except (OSError, ValueError, TypeError, KeyError) as error:
        return "reconnect", f"The saved Google Drive token is invalid: {error}"

    return (
        "reconnect",
        "The saved Google Drive token cannot be refreshed. Reconnect your account.",
    )


def _exception_chain(error: BaseException) -> list[BaseException]:
    chain: list[BaseException] = []
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append(current)
        current = current.__cause__ or current.__context__
    return chain


def _is_network_error(error: BaseException) -> bool:
    network_types: list[type[BaseException]] = [
        ConnectionError,
        TimeoutError,
        socket.gaierror,
    ]
    try:
        from google.auth.exceptions import TransportError

        network_types.append(TransportError)
    except ImportError:
        pass
    try:
        from requests.exceptions import ConnectionError as RequestsConnectionError
        from requests.exceptions import Timeout as RequestsTimeout

        network_types.extend((RequestsConnectionError, RequestsTimeout))
    except ImportError:
        pass
    try:
        import httplib2

        network_types.append(httplib2.error.ServerNotFoundError)
    except (ImportError, AttributeError):
        pass
    return any(
        isinstance(cause, tuple(network_types))
        or type(cause).__name__ == "ServerNotFoundError"
        for cause in _exception_chain(error)
    )


def _is_refresh_error(error: BaseException) -> bool:
    try:
        from google.auth.exceptions import RefreshError
    except ImportError:
        return False
    return isinstance(error, RefreshError)


def describe_google_drive_error(error: Exception) -> tuple[str, str]:
    """Return a user-facing error category and message without guessing offline."""
    chain = _exception_chain(error)
    for cause in chain:
        if isinstance(cause, GoogleDriveNetworkError) or _is_network_error(cause):
            message = str(cause) or str(error)
            if "internet connection" not in message.lower():
                message = (
                    "Could not reach Google Drive. Check your internet connection. "
                    f"Details: {message}"
                )
            return "network", message
        if isinstance(cause, GoogleDriveAuthorizationError):
            return "authorization", str(cause)

    for cause in chain:
        if _is_refresh_error(cause):
            return (
                "authorization",
                "Google Drive could not refresh the saved authorization. "
                f"Reconnect your account. Details: {cause}",
            )

    try:
        from googleapiclient.errors import HttpError
    except ImportError:
        return "general", str(error) or type(error).__name__

    for cause in chain:
        if not isinstance(cause, HttpError):
            continue
        response = getattr(cause, "resp", None)
        status = getattr(response, "status", None)
        body = getattr(cause, "content", b"")
        try:
            payload = json.loads(
                body.decode("utf-8") if isinstance(body, bytes) else body
            )
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError):
            payload = {}
        api_error = payload.get("error", {}) if isinstance(payload, dict) else {}
        if isinstance(api_error, dict):
            detail = str(api_error.get("message") or "").strip()
        else:
            detail = str(api_error).strip()
        detail = detail or str(getattr(cause, "reason", "")).strip() or str(cause)
        if status == 401:
            return (
                "authorization",
                "Google Drive rejected the saved authorization (HTTP 401). "
                f"Reconnect your account. Details: {detail}",
            )
        if status == 403:
            return (
                "api",
                "Google Drive denied access (HTTP 403). Check Drive API access and "
                f"the granted permissions. Details: {detail}",
            )
        return "api", f"Google Drive API error (HTTP {status}): {detail}"

    return "general", str(error) or type(error).__name__


def get_credentials_path(configured_path: str | Path | None = None) -> Path | None:
    """Find credentials beside source files, in PyInstaller resources, or by executable."""
    candidates: list[Path] = []
    if configured_path:
        candidates.append(Path(configured_path).expanduser())
    env_path = os.environ.get("SUPERPOS_GOOGLE_CREDENTIALS")
    if env_path:
        candidates.append(Path(env_path).expanduser())
    bundle_root = getattr(sys, "_MEIPASS", None)
    if bundle_root:
        candidates.append(Path(bundle_root) / "credentials.json")
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "credentials.json")
    project_root = Path(__file__).resolve().parent.parent
    candidates.extend(
        (project_root / "credentials.json", Path.cwd() / "credentials.json")
    )

    visited: set[Path] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved not in visited and resolved.is_file():
            return resolved
        visited.add(resolved)
    return None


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


def create_database_snapshot(
    database_path: str | Path | None, destination_path: str | Path | None
) -> Path:
    """Create a consistent SQLite snapshot through the online backup API."""
    source_path = _required_path(database_path, "database")
    destination = _required_path(destination_path, "snapshot destination")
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
    database_path: str | Path | None,
    backup_path: str | Path | None,
    safety_backup_path: str | Path | None,
) -> Path:
    """Validate a backup, preserve the current DB, then restore through SQLite's backup API."""
    database = _required_path(database_path, "database")
    backup = _required_path(backup_path, "restore backup")
    safety_backup = _required_path(safety_backup_path, "safety backup")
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


def _load_credentials(
    credentials_path: Path | None,
    token_path: Path,
    *,
    allow_oauth: bool,
    switch_account: bool = False,
) -> Any:
    try:
        from google.auth.exceptions import RefreshError
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as error:
        raise RuntimeError(f"Google Drive OAuth dependencies could not be loaded: {error}") from error

    credentials = None
    if not switch_account and token_path.is_file():
        try:
            credentials = Credentials.from_authorized_user_file(
                str(token_path), GOOGLE_DRIVE_SCOPES
            )
        except (OSError, ValueError, TypeError, KeyError) as error:
            if not allow_oauth:
                raise GoogleDriveAuthorizationError(
                    "The saved Google Drive token is invalid. Reconnect Google Drive in Settings."
                ) from error
        if credentials and credentials.refresh_token:
            missing_fields = _missing_refresh_fields(credentials)
            if missing_fields:
                if not allow_oauth:
                    raise GoogleDriveAuthorizationError(
                        "The saved Google Drive token is missing refresh data "
                        f"({', '.join(missing_fields)}). Reconnect your account."
                    )
                credentials = None
        if credentials and credentials.expired and credentials.refresh_token:
            try:
                credentials.refresh(Request())
            except Exception as error:
                if _is_network_error(error):
                    raise GoogleDriveNetworkError(
                        "Could not reach Google's token service. Check your internet "
                        f"connection. Details: {error}"
                    ) from error
                if isinstance(error, RefreshError):
                    if "invalid_grant" in str(error).lower():
                        try:
                            token_path.unlink()
                        except FileNotFoundError:
                            pass
                        except OSError as cleanup_error:
                            raise GoogleDriveAuthorizationError(
                                "Google rejected the saved authorization, but its "
                                f"token could not be removed: {cleanup_error}"
                            ) from error
                    if not allow_oauth:
                        raise GoogleDriveAuthorizationError(
                            "Google Drive authorization has expired or was revoked. "
                            f"Reconnect your account. Details: {error}"
                        ) from error
                    credentials = None
                else:
                    raise GoogleDriveError(
                        f"Google Drive token refresh failed: {error}"
                    ) from error

    if not credentials or not credentials.valid:
        if not allow_oauth:
            raise GoogleDriveAuthorizationError(
                "Google Drive is not connected or needs reconnection. "
                "Connect your account in Settings."
            )
        if credentials_path is None or not credentials_path.is_file():
            raise FileNotFoundError(
                f"OAuth credentials file not found: {credentials_path}. Select credentials.json."
            )
        flow = InstalledAppFlow.from_client_secrets_file(
            str(credentials_path), GOOGLE_DRIVE_SCOPES
        )
        try:
            credentials = flow.run_local_server(
                port=0,
                open_browser=True,
                timeout_seconds=90,
                access_type="offline",
                prompt="select_account consent",
            )
        except AttributeError as error:
            error_text = str(error).lower()
            if "nonetype" in error_text and "replace" in error_text:
                raise GoogleDriveAuthorizationError(
                    "Google OAuth did not receive a browser sign-in callback before "
                    "the authorization window closed. Reconnect and complete sign-in."
                ) from error
            raise

    if credentials is None:
        raise GoogleDriveAuthorizationError(
            "Google OAuth did not return an authorized account. Reconnect and try again."
        )
    if credentials.refresh_token:
        missing_fields = _missing_refresh_fields(credentials)
        if missing_fields:
            raise GoogleDriveAuthorizationError(
                "Google OAuth returned incomplete refresh data "
                f"({', '.join(missing_fields)}). Reconnect your account."
            )
    token_json = credentials.to_json()
    if not isinstance(token_json, str) or not token_json.strip():
        raise GoogleDriveAuthorizationError(
            "Google OAuth returned an invalid token. Reconnect your account."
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
            token_file.write(token_json)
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
    if credentials is None:
        raise GoogleDriveAuthorizationError(
            "Google Drive has no authorized credentials. Reconnect your account."
        )
    try:
        import httplib2
        from google_auth_httplib2 import AuthorizedHttp
        from googleapiclient.discovery import build
    except ImportError as error:
        raise RuntimeError(f"Google Drive API dependencies could not be loaded: {error}") from error

    authorized_http = AuthorizedHttp(credentials, http=httplib2.Http(timeout=30))
    return build("drive", "v3", http=authorized_http, cache_discovery=False)


def _build_oauth_service(credentials: Any) -> Any:
    if credentials is None:
        raise GoogleDriveAuthorizationError(
            "Google Drive has no authorized credentials. Reconnect your account."
        )
    try:
        import httplib2
        from google_auth_httplib2 import AuthorizedHttp
        from googleapiclient.discovery import build
    except ImportError as error:
        raise RuntimeError(
            f"Google account profile dependencies could not be loaded: {error}"
        ) from error
    authorized_http = AuthorizedHttp(credentials, http=httplib2.Http(timeout=30))
    return build("oauth2", "v2", http=authorized_http, cache_discovery=False)


class GoogleDriveBackupService:
    def __init__(
        self,
        credentials_path: str | Path | None = None,
        *,
        database_path: str | Path,
        token_path: str | Path | None = None,
    ):
        self.credentials_path = get_credentials_path(credentials_path)
        self.database_path = _required_path(database_path, "database")
        self.token_path = Path(token_path) if token_path else get_google_drive_token_path()

    def _credentials(
        self, *, allow_oauth: bool = False, switch_account: bool = False
    ) -> Any:
        credentials = _load_credentials(
            self.credentials_path,
            self.token_path,
            allow_oauth=allow_oauth,
            switch_account=switch_account,
        )
        return credentials

    def _service(self, *, allow_oauth: bool = False, switch_account: bool = False) -> Any:
        return _build_drive_service(
            self._credentials(
                allow_oauth=allow_oauth,
                switch_account=switch_account,
            )
        )

    def account_email(self) -> str:
        credentials = self._credentials()
        profile = _build_oauth_service(credentials).userinfo().get().execute()
        email = _nonempty_string(profile.get("email")) if isinstance(profile, dict) else ""
        if not email:
            raise RuntimeError("Google did not return an account email.")
        return email

    def connect(self, *, switch_account: bool = False) -> str:
        credentials = self._credentials(
            allow_oauth=True, switch_account=switch_account
        )
        drive = _build_drive_service(credentials)
        drive.files().list(pageSize=1, fields="files(id)").execute()
        try:
            profile = _build_oauth_service(credentials).userinfo().get().execute()
        except Exception as error:
            response = getattr(error, "resp", None)
            if switch_account or getattr(response, "status", None) != 403:
                raise
            credentials = self._credentials(
                allow_oauth=True, switch_account=True
            )
            _build_drive_service(credentials).files().list(
                pageSize=1, fields="files(id)"
            ).execute()
            profile = _build_oauth_service(credentials).userinfo().get().execute()
        email = _nonempty_string(profile.get("email")) if isinstance(profile, dict) else ""
        if not email:
            raise RuntimeError("Google did not return an account email.")
        return email

    def disconnect(self) -> str:
        if self.token_path.exists():
            self.token_path.unlink()
        return "Google Drive disconnected. Existing cloud backups were not deleted."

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
        folders = response.get("files", []) if isinstance(response, dict) else []
        if not isinstance(folders, list):
            folders = []
        for folder in folders:
            if isinstance(folder, dict):
                folder_id = _nonempty_string(folder.get("id"))
                if folder_id:
                    return folder_id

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
        folder_id = _nonempty_string(folder.get("id")) if isinstance(folder, dict) else ""
        if not folder_id:
            raise GoogleDriveError(
                "Google Drive did not return a valid ID for the backup folder."
            )
        return folder_id

    def _list_backups(
        self, service: Any, folder_id: str | None
    ) -> list[dict[str, Any]]:
        folder_id = _nonempty_string(folder_id)
        if not folder_id:
            raise ValueError("Google Drive returned an empty backup folder ID.")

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
            if not isinstance(response, dict):
                raise GoogleDriveError(
                    "Google Drive returned invalid backup listing data."
                )
            items = response.get("files", [])
            if items is None:
                items = []
            if not isinstance(items, list):
                raise GoogleDriveError(
                    "Google Drive returned invalid backup file metadata."
                )
            for item in items:
                if not isinstance(item, dict):
                    raise GoogleDriveError(
                        "Google Drive returned invalid backup file metadata."
                    )
                name = _nonempty_string(item.get("name"))
                file_id = _nonempty_string(item.get("id"))
                if not file_id or not BACKUP_NAME_PATTERN.fullmatch(name):
                    continue
                backup = dict(item)
                backup["name"] = name
                backup["id"] = file_id
                backup["createdTime"] = _nonempty_string(item.get("createdTime"))
                backups.append(backup)
            page_token = _nonempty_string(response.get("nextPageToken")) or None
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
                from googleapiclient.http import MediaIoBaseUpload
            except ImportError as error:
                raise RuntimeError(
                    f"Google Drive upload dependencies could not be loaded: {error}"
                ) from error

            with snapshot_path.open("rb") as snapshot_file:
                media = MediaIoBaseUpload(
                    snapshot_file,
                    mimetype="application/x-sqlite3",
                    resumable=True,
                )
                uploaded = (
                    service.files()
                    .create(
                        body={"name": filename, "parents": [folder_id]},
                        media_body=media,
                        fields="id",
                    )
                    .execute()
                )
            if not isinstance(uploaded, dict) or not _nonempty_string(
                uploaded.get("id")
            ):
                raise GoogleDriveError(
                    "Google Drive did not confirm the uploaded backup with a file ID."
                )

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

    def restore_backup(self, file_id: str | None) -> str:
        file_id = _nonempty_string(file_id)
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
    if not enabled:
        return
    credentials_path = (
        str(credentials_row[0]) if credentials_row and credentials_row[0] else None
    )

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
