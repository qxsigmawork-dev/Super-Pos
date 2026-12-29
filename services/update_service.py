from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Callable

from packaging.version import InvalidVersion, Version

from db_helper import DB_PATH
from utils.db_path_resolver import get_resource_path


GITHUB_RELEASES_API = "https://api.github.com/repos/qxsigmawork-dev/Super-Pos/releases"
DEFAULT_UPDATE_CHANNEL = "main"
_STABLE_VERSION_PATTERN = re.compile(
    r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z"
)
_CHANNEL_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
MAX_RELEASE_ASSET_BYTES = 2 * 1024 * 1024 * 1024
MAX_UNCOMPRESSED_UPDATE_BYTES = 8 * 1024 * 1024 * 1024
_USER_DATA_NAMES = {
    ".env",
    "camera_config.json",
    "config.json",
    "credentials.json",
    "license.key",
    "super_pos.db",
    "token.json",
}


class UpdateError(RuntimeError):
    """An expected release, download, backup, or installer error."""


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    url: str
    size: int | None
    base_version: str | None = None


@dataclass(frozen=True)
class AppMetadata:
    version: str
    channel: str


@dataclass(frozen=True)
class ChannelRelease:
    tag_name: str
    version: str
    notes: str
    page_url: str
    asset: ReleaseAsset | None
    patch_assets: tuple[ReleaseAsset, ...] = ()


@dataclass(frozen=True)
class ValidatedUpdateArchive:
    kind: str
    base_version: str | None = None


def validate_channel(channel: str) -> str:
    if not isinstance(channel, str) or not _CHANNEL_PATTERN.fullmatch(channel):
        raise UpdateError(
            "Update channels must use lowercase letters, digits, and hyphens."
        )
    return channel


def load_app_metadata(version_file: str | Path | None = None) -> AppMetadata:
    """Read the version and isolated release channel embedded by the build."""
    path = Path(version_file) if version_file else Path(
        get_resource_path("app_version.json")
    )
    if not path.is_file():
        channel = os.environ.get("SUPERPOS_UPDATE_CHANNEL", DEFAULT_UPDATE_CHANNEL)
        return AppMetadata("0.0.0", validate_channel(channel))

    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise UpdateError(f"Could not read the app version file: {error}") from error

    version = payload.get("version") if isinstance(payload, dict) else None
    channel = payload.get("channel") if isinstance(payload, dict) else None
    if not isinstance(channel, str) or not isinstance(version, str):
        raise UpdateError("The installed app version metadata is invalid.")
    try:
        Version(version)
    except InvalidVersion as error:
        raise UpdateError(f"Invalid installed app version: {version}") from error
    return AppMetadata(version, validate_channel(channel))


def load_app_version(version_file: str | Path | None = None) -> str:
    return load_app_metadata(version_file).version


def _version_from_tag(tag_name: object, channel: str) -> Version | None:
    tag_prefix = f"{channel}-v"
    if not isinstance(tag_name, str) or not tag_name.startswith(tag_prefix):
        return None
    version_text = tag_name[len(tag_prefix):]
    if not _STABLE_VERSION_PATTERN.fullmatch(version_text):
        return None
    try:
        return Version(version_text)
    except InvalidVersion:
        return None


def _release_asset(
    release: dict,
    version: Version,
    channel: str,
) -> tuple[ReleaseAsset | None, tuple[ReleaseAsset, ...]]:
    assets = release.get("assets", [])
    if not isinstance(assets, list):
        return None, ()

    zip_assets = [
        asset for asset in assets
        if isinstance(asset, dict)
        and isinstance(asset.get("name"), str)
        and asset["name"].lower().endswith(".zip")
        and isinstance(asset.get("browser_download_url"), str)
    ]
    if not zip_assets:
        return None, ()

    expected_name = f"SuperPOS_{channel}_v{version}.zip".casefold()

    def create_asset(asset: dict, base_version: str | None = None) -> ReleaseAsset:
        size = asset.get("size")
        return ReleaseAsset(
            name=asset["name"],
            url=asset["browser_download_url"],
            size=size if isinstance(size, int) and size >= 0 else None,
            base_version=base_version,
        )

    full_assets = [
        asset for asset in zip_assets
        if asset["name"].casefold() == expected_name
    ]
    full_asset = create_asset(full_assets[0]) if full_assets else None
    patch_pattern = re.compile(
        rf"SuperPOS_{re.escape(channel)}_patch_v{re.escape(str(version))}"
        r"_from_v((?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*))\.zip\Z",
        re.IGNORECASE,
    )
    patch_assets = []
    for asset in zip_assets:
        match = patch_pattern.fullmatch(asset["name"])
        if match:
            patch_assets.append(create_asset(asset, match.group(1)))
    return full_asset, tuple(patch_assets)


def _request_releases_page(page: int) -> list:
    query = urllib.parse.urlencode({"per_page": 100, "page": page})
    request = urllib.request.Request(
        f"{GITHUB_RELEASES_API}?{query}",
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "SuperPOS-Garments-Updater",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (
        OSError,
        TimeoutError,
        urllib.error.URLError,
        json.JSONDecodeError,
        UnicodeDecodeError,
    ) as error:
        raise UpdateError(f"Could not check GitHub Releases: {error}") from error

    if not isinstance(payload, list):
        raise UpdateError("GitHub returned an unexpected releases response.")
    return payload


def get_latest_release(
    channel: str = DEFAULT_UPDATE_CHANNEL,
    is_cancelled: Callable[[], bool] | None = None,
) -> ChannelRelease | None:
    """Return the newest published release tagged for the requested channel only."""
    validate_channel(channel)
    matches: list[tuple[Version, dict]] = []
    page = 1
    while True:
        if is_cancelled and is_cancelled():
            raise UpdateError("Update check was cancelled.")
        releases = _request_releases_page(page)
        for release in releases:
            if not isinstance(release, dict) or release.get("draft") is True:
                continue
            version = _version_from_tag(release.get("tag_name"), channel)
            if version is not None:
                matches.append((version, release))
        if len(releases) < 100:
            break
        page += 1

    if not matches:
        return None
    version, release = max(matches, key=lambda match: match[0])
    tag_name = release["tag_name"]
    full_asset, patch_assets = _release_asset(release, version, channel)
    return ChannelRelease(
        tag_name=tag_name,
        version=str(version),
        notes=str(release.get("body") or ""),
        page_url=str(release.get("html_url") or ""),
        asset=full_asset,
        patch_assets=patch_assets,
    )


def select_release_asset(
    release: ChannelRelease,
    installed_version: str,
) -> ReleaseAsset | None:
    """Prefer a patch exactly based on this installation, else use the full ZIP."""
    for patch in release.patch_assets:
        if patch.base_version == installed_version:
            return patch
    return release.asset


def is_newer_version(latest_version: str, current_version: str) -> bool:
    try:
        return Version(latest_version) > Version(current_version)
    except InvalidVersion as error:
        raise UpdateError(f"Cannot compare app versions: {error}") from error


def download_release_asset(
    asset: ReleaseAsset,
    destination: str | Path,
    *,
    expected_version: str,
    expected_channel: str,
    progress: Callable[[int, int | None], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> Path:
    """Download a GitHub-hosted release zip to a temporary file, then rename it."""
    try:
        parsed_url = urllib.parse.urlparse(asset.url)
    except ValueError as error:
        raise UpdateError("The release asset URL is invalid.") from error
    if parsed_url.scheme != "https" or parsed_url.hostname != "github.com":
        raise UpdateError("The release asset URL is not a trusted GitHub HTTPS URL.")

    target = Path(destination)
    partial = target.with_name(target.name + ".part")
    try:
        request = urllib.request.Request(
            asset.url,
            headers={"User-Agent": "SuperPOS-Garments-Updater"},
        )
    except (TypeError, ValueError) as error:
        raise UpdateError("The release asset URL is invalid.") from error
    received = 0
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            response = urllib.request.urlopen(request, timeout=30)
        except (OSError, TimeoutError, urllib.error.URLError) as error:
            raise UpdateError(f"Could not download the update: {error}") from error

        with response:
            content_length = response.headers.get("Content-Length")
            try:
                total = int(content_length) if content_length else asset.size
            except ValueError:
                total = asset.size
            if total is not None and total > MAX_RELEASE_ASSET_BYTES:
                raise UpdateError("The release archive exceeds the 2 GB download limit.")
            with partial.open("wb") as downloaded:
                while True:
                    if is_cancelled and is_cancelled():
                        raise UpdateError("Update download was cancelled.")
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    received += len(chunk)
                    if received > MAX_RELEASE_ASSET_BYTES:
                        raise UpdateError(
                            "The release archive exceeds the 2 GB download limit."
                        )
                    downloaded.write(chunk)
                    if progress:
                        progress(received, total)
        if received == 0:
            raise UpdateError("GitHub returned an empty update archive.")
        if asset.size is not None and received != asset.size:
            raise UpdateError(
                f"The downloaded archive size ({received}) does not match "
                f"the release asset size ({asset.size})."
            )
        _validate_update_archive(
            partial,
            expected_version,
            expected_channel,
            asset.base_version,
        )
        os.replace(partial, target)
        return target
    except (http.client.HTTPException, OSError, UpdateError) as error:
        try:
            partial.unlink(missing_ok=True)
        except OSError as cleanup_error:
            raise UpdateError(
                f"{error} Temporary download cleanup also failed: {cleanup_error}"
            ) from cleanup_error
        if isinstance(error, UpdateError):
            raise
        raise UpdateError(f"Could not save the update archive: {error}") from error


def _validate_update_archive(
    archive_path: str | Path,
    expected_version: str,
    expected_channel: str,
    expected_base_version: str | None = None,
) -> ValidatedUpdateArchive:
    protected_names = _USER_DATA_NAMES | {"whatsapp_auth"}
    try:
        expected = Version(expected_version)
    except InvalidVersion as error:
        raise UpdateError(f"Invalid target update version: {expected_version}") from error
    validate_channel(expected_channel)
    try:
        with zipfile.ZipFile(archive_path) as archive:
            names = set()
            entries = {}
            casefolded_names = set()
            version_files = []
            uncompressed_size = 0
            for entry in archive.infolist():
                archive_name = entry.filename.replace("\\", "/")
                _validate_archive_path(archive_name)
                posix_path = PurePosixPath(archive_name)
                parts = tuple(part.casefold() for part in posix_path.parts)
                if (
                    any(part in protected_names for part in parts)
                    or "auth_info_baileys" in parts
                    or any(
                        part.endswith((".db", ".sqlite", ".sqlite3"))
                        for part in parts
                    )
                ):
                    raise UpdateError(
                        "The update archive contains user data that must not be "
                        "distributed."
                    )
                uncompressed_size += entry.file_size
                if uncompressed_size > MAX_UNCOMPRESSED_UPDATE_BYTES:
                    raise UpdateError(
                        "The expanded update archive exceeds the 8 GB safety limit."
                    )
                if not entry.is_dir():
                    normalized_name = archive_name.rstrip("/")
                    names.add(normalized_name)
                    if normalized_name in entries:
                        raise UpdateError(
                            "The update archive contains duplicate file paths."
                        )
                    if normalized_name.casefold() in casefolded_names:
                        raise UpdateError(
                            "The update archive contains case-conflicting file paths."
                        )
                    casefolded_names.add(normalized_name.casefold())
                    entries[normalized_name] = entry
                    if archive_name.casefold() in {
                        "app_version.json",
                        "_internal/app_version.json",
                    }:
                        version_files.append(entry)
            if len(version_files) != 1 or version_files[0].file_size > 16 * 1024:
                raise UpdateError(
                    "The update archive is missing valid channel version metadata."
                )
            try:
                metadata = json.loads(archive.read(version_files[0]).decode("utf-8-sig"))
                embedded_version = Version(metadata["version"])
            except (
                KeyError,
                TypeError,
                UnicodeDecodeError,
                json.JSONDecodeError,
                InvalidVersion,
            ) as error:
                raise UpdateError(
                    "The update archive contains invalid version metadata."
                ) from error
            if (
                not isinstance(metadata, dict)
                or metadata.get("channel") != expected_channel
                or embedded_version != expected
            ):
                raise UpdateError(
                    "The update archive does not match the selected channel release."
                )
            manifest_entry = entries.get("_superpos_patch.json")
            if manifest_entry is None:
                if "Super_POS.exe" not in names:
                    raise UpdateError(
                        "The full update archive does not contain Super_POS.exe at its root."
                    )
                if expected_base_version is not None:
                    raise UpdateError(
                        "The selected patch asset contains a full release archive."
                    )
                return ValidatedUpdateArchive("full")

            if manifest_entry.file_size > 1024 * 1024:
                raise UpdateError("The patch manifest is larger than the allowed limit.")
            try:
                manifest = json.loads(
                    archive.read(manifest_entry).decode("utf-8-sig")
                )
                base_version = manifest["base_version"]
                parsed_base_version = Version(base_version)
            except (
                KeyError,
                TypeError,
                UnicodeDecodeError,
                json.JSONDecodeError,
                InvalidVersion,
            ) as error:
                raise UpdateError("The patch manifest is invalid.") from error
            if (
                not isinstance(manifest, dict)
                or manifest.get("format") != "superpos-patch"
                or manifest.get("schema") != 1
                or manifest.get("channel") != expected_channel
                or manifest.get("version") != expected_version
                or not isinstance(base_version, str)
                or not _STABLE_VERSION_PATTERN.fullmatch(base_version)
                or parsed_base_version >= expected
                or (
                    expected_base_version is not None
                    and base_version != expected_base_version
                )
            ):
                raise UpdateError("The patch manifest does not match this release.")

            changed = manifest.get("files")
            deleted = manifest.get("delete")
            if (
                not isinstance(changed, list)
                or not isinstance(deleted, list)
                or any(not isinstance(item, str) for item in changed + deleted)
            ):
                raise UpdateError("The patch manifest has invalid file lists.")
            changed_names = [_validate_archive_path(name) for name in changed]
            deleted_names = [_validate_archive_path(name) for name in deleted]
            if (
                len(changed_names) != len(set(changed_names))
                or len(deleted_names) != len(set(deleted_names))
                or set(changed_names) & set(deleted_names)
                or "_superpos_patch.json" in {
                    name.casefold() for name in changed_names + deleted_names
                }
                or set(names) != set(changed_names) | {"_superpos_patch.json"}
            ):
                raise UpdateError("Patch archive contents do not match its manifest.")
            if not any(
                name.casefold() in {"app_version.json", "_internal/app_version.json"}
                for name in changed_names
            ):
                raise UpdateError("The patch does not update app version metadata.")
            return ValidatedUpdateArchive("patch", str(parsed_base_version))
    except zipfile.BadZipFile as error:
        raise UpdateError("The downloaded release asset is not a valid ZIP archive.") from error
    except OSError as error:
        raise UpdateError(f"Could not validate the downloaded update archive: {error}") from error


def _validate_archive_path(archive_name: str) -> str:
    normalized_name = archive_name.replace("\\", "/")
    posix_path = PurePosixPath(normalized_name)
    windows_path = PureWindowsPath(normalized_name)
    if (
        not posix_path.parts
        or posix_path.is_absolute()
        or windows_path.is_absolute()
        or windows_path.drive
        or ".." in posix_path.parts
    ):
        raise UpdateError("The update archive contains an unsafe path.")
    parts = tuple(part.casefold() for part in posix_path.parts)
    if (
        any(part in _USER_DATA_NAMES for part in parts)
        or any(part in {"auth_info_baileys", "whatsapp_auth"} for part in parts)
        or any(part.endswith((".db", ".sqlite", ".sqlite3")) for part in parts)
    ):
        raise UpdateError(
            "The update archive contains user data that must not be distributed."
        )
    return posix_path.as_posix()


def create_database_update_backup(
    database_path: str | Path = DB_PATH,
    backup_root: str | Path | None = None,
) -> Path:
    """Create and verify an online SQLite backup before replacing app files."""
    source_path = Path(database_path)
    if not source_path.is_file():
        raise UpdateError(f"Database file was not found: {source_path}")

    if backup_root is None:
        local_app_data = Path(
            os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        )
        backup_root = local_app_data / "SuperPOS" / "update_backups"
    backup_directory = Path(backup_root)
    try:
        backup_directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        destination = backup_directory / f"super_pos_before_update_{stamp}.db"
        partial = destination.with_suffix(".db.part")
        source = None
        target = None
        try:
            source = sqlite3.connect(str(source_path), timeout=30)
            target = sqlite3.connect(str(partial), timeout=30)
            source.execute("PRAGMA busy_timeout = 30000")
            source.backup(target)
            integrity = target.execute("PRAGMA integrity_check").fetchone()
            if not integrity or integrity[0] != "ok":
                raise UpdateError("The database backup failed its integrity check.")
        finally:
            if target is not None:
                target.close()
            if source is not None:
                source.close()
        os.replace(partial, destination)
        return destination
    except UpdateError:
        if "partial" in locals():
            partial.unlink(missing_ok=True)
        raise
    except (OSError, sqlite3.Error) as error:
        if "partial" in locals():
            partial.unlink(missing_ok=True)
        raise UpdateError(f"Could not create the pre-update database backup: {error}") from error


def launch_windows_updater(
    archive_path: str | Path,
    database_backup_path: str | Path,
    expected_version: str,
    expected_channel: str,
) -> int:
    """Start the detached updater that waits for this process to exit."""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        raise UpdateError("Self-install is available only in the packaged Windows app.")

    app_directory = Path(sys.executable).resolve().parent
    executable = app_directory / "Super_POS.exe"
    if not executable.is_file():
        raise UpdateError(f"Could not find the installed app executable: {executable}")
    archive = Path(archive_path).resolve()
    backup = Path(database_backup_path).resolve()
    if not archive.is_file() or not backup.is_file():
        raise UpdateError("The update archive or database backup is missing.")
    validated = _validate_update_archive(
        archive, expected_version, expected_channel
    )
    expected_base_version = ""
    if validated.kind == "patch":
        installed_version = load_app_metadata().version
        if installed_version != validated.base_version:
            raise UpdateError(
                f"This patch requires version {validated.base_version}; "
                f"the installed version is {installed_version}. Use the full release."
            )
        expected_base_version = validated.base_version or ""

    helper_sources = (
        Path(get_resource_path("updater.bat")),
        Path(get_resource_path("updater.ps1")),
    )
    if not all(path.is_file() for path in helper_sources):
        raise UpdateError("The Windows update helper is missing from this build.")

    local_app_data = Path(
        os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    )
    helper_directory = None
    try:
        local_app_data.mkdir(parents=True, exist_ok=True)
        helper_directory = Path(
            tempfile.mkdtemp(prefix="SuperPOS-updater-", dir=local_app_data)
        )
        for source in helper_sources:
            (helper_directory / source.name).write_bytes(source.read_bytes())
        batch_file = helper_directory / "updater.bat"
        command = [
            os.environ.get("COMSPEC", "cmd.exe"),
            "/c",
            str(batch_file),
            str(os.getpid()),
            str(archive),
            str(app_directory),
            str(backup),
            expected_version,
            expected_base_version,
            expected_channel,
        ]
        creation_flags = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
        process = subprocess.Popen(
            command,
            cwd=str(helper_directory),
            close_fds=True,
            creationflags=creation_flags,
        )
    except OSError as error:
        if helper_directory is not None:
            shutil.rmtree(helper_directory, ignore_errors=True)
        raise UpdateError(f"Could not start the Windows updater: {error}") from error
    return process.pid
