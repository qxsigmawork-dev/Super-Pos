import io
import json
import sqlite3
import zipfile

import pytest

from services import update_service
from services.update_service import (
    AppMetadata,
    ChannelRelease,
    ReleaseAsset,
    UpdateError,
    create_database_update_backup,
    download_release_asset,
    get_latest_release,
    is_newer_version,
    load_app_metadata,
    load_app_version,
    select_release_asset,
)


def _garments_release(tag, version, *, notes="", assets=None, draft=False):
    return {
        "tag_name": tag,
        "body": notes,
        "html_url": f"https://github.com/qxsigmawork-dev/Super-Pos/releases/tag/{tag}",
        "draft": draft,
        "assets": assets or [],
    }


def test_release_lookup_isolated_by_configured_channel(monkeypatch):
    releases = [
        _garments_release(
            "main-v99.0.0",
            "99.0.0",
            assets=[{
                "name": "SuperPOS_main_v99.0.0.zip",
                "browser_download_url": "https://github.com/main/update.zip",
                "size": 20,
            }],
        ),
        _garments_release(
            "other-store-v50.0.0",
            "50.0.0",
            assets=[{
                "name": "other.zip",
                "browser_download_url": "https://github.com/other/update.zip",
                "size": 20,
            }],
        ),
        _garments_release("garments-vinvalid", "invalid"),
        _garments_release("garments-v3.0.0-rc.1", "3.0.0-rc.1"),
        _garments_release("garments-v03.0.0", "03.0.0"),
        _garments_release("garments-v8.0.0", "8.0.0", draft=True),
        _garments_release(
            "garments-v1.9.0",
            "1.9.0",
            notes="Older garments notes",
            assets=[{
                "name": "SuperPOS_garments_v1.9.0.zip",
                "browser_download_url": "https://github.com/qxsigmawork-dev/Super-Pos/releases/download/garments-v1.9.0/SuperPOS_garments_v1.9.0.zip",
                "size": 20,
            }],
        ),
        _garments_release(
            "garments-v2.1.0",
            "2.1.0",
            notes="Garments-only changes",
            assets=[
                {
                    "name": "SuperPOS_garments_patch_v2.1.0_from_v1.9.0.zip",
                    "browser_download_url": "https://github.com/qxsigmawork-dev/Super-Pos/releases/download/garments-v2.1.0/patch.zip",
                    "size": 20,
                },
                {
                    "name": "generic.zip",
                    "browser_download_url": "https://github.com/qxsigmawork-dev/Super-Pos/releases/download/garments-v2.1.0/generic.zip",
                    "size": 20,
                },
                {
                    "name": "SuperPOS_garments_v2.1.0.zip",
                    "browser_download_url": "https://github.com/qxsigmawork-dev/Super-Pos/releases/download/garments-v2.1.0/SuperPOS_garments_v2.1.0.zip",
                    "size": 20,
                },
            ],
        ),
        _garments_release(
            "main-v1.2.0",
            "1.2.0",
            assets=[{
                "name": "SuperPOS_main_v1.2.0.zip",
                "browser_download_url": "https://github.com/qxsigmawork-dev/Super-Pos/releases/download/main-v1.2.0/SuperPOS_main_v1.2.0.zip",
                "size": 20,
            }],
        ),
    ]
    monkeypatch.setattr(
        update_service,
        "_request_releases_page",
        lambda page: releases if page == 1 else [],
    )

    latest = get_latest_release("garments")
    latest_main = get_latest_release("main")

    assert latest is not None
    assert latest.tag_name == "garments-v2.1.0"
    assert latest.version == "2.1.0"
    assert latest.notes == "Garments-only changes"
    assert latest.asset is not None
    assert latest.asset.name == "SuperPOS_garments_v2.1.0.zip"
    assert latest.patch_assets[0].base_version == "1.9.0"
    assert select_release_asset(latest, "1.9.0") == latest.patch_assets[0]
    assert select_release_asset(latest, "1.8.0") == latest.asset
    assert latest_main is not None
    assert latest_main.tag_name == "main-v99.0.0"
    assert latest_main.asset is not None
    assert latest_main.asset.name == "SuperPOS_main_v99.0.0.zip"


def test_release_lookup_paginates_before_selecting_latest(monkeypatch):
    first_page = [
        _garments_release(f"main-v{index}.0.0", f"{index}.0.0")
        for index in range(100)
    ]
    calls = []

    def request_page(page):
        calls.append(page)
        if page == 1:
            return first_page
        return [_garments_release("garments-v3.0.0", "3.0.0")]

    monkeypatch.setattr(update_service, "_request_releases_page", request_page)

    release = get_latest_release("garments")

    assert calls == [1, 2]
    assert release is not None
    assert release.tag_name == "garments-v3.0.0"
    assert release.asset is None


def test_version_and_embedded_channel_handling(tmp_path):
    version_path = tmp_path / "app_version.json"
    version_path.write_bytes(
        b'\xef\xbb\xbf{"version":"1.2.3","channel":"garments"}'
    )

    assert load_app_version(version_path) == "1.2.3"
    assert load_app_metadata(version_path) == AppMetadata("1.2.3", "garments")
    assert is_newer_version("1.2.4", "1.2.3")
    assert not is_newer_version("1.2.3", "1.2.3")

    version_path.write_text(
        json.dumps({"version": "1.2.3", "channel": "invalid/channel"}),
        encoding="utf-8",
    )
    with pytest.raises(UpdateError, match="Update channels"):
        load_app_version(version_path)


def _update_zip_bytes(channel="garments"):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Super_POS.exe", b"exe")
        archive.writestr(
            "_internal/app_version.json",
            json.dumps({"version": "2.0.0", "channel": channel}).encode("utf-8"),
        )
    return buffer.getvalue()


def test_download_reports_progress_and_validates_zip(monkeypatch, tmp_path):
    payload = _update_zip_bytes()

    class FakeResponse(io.BytesIO):
        def __init__(self, content):
            super().__init__(content)
            self.headers = {"Content-Length": str(len(content))}

    monkeypatch.setattr(
        update_service.urllib.request,
        "urlopen",
        lambda *args, **kwargs: FakeResponse(payload),
    )
    progress = []
    destination = tmp_path / "updates" / "update.zip"
    asset = ReleaseAsset(
        name="SuperPOS_garments_v2.0.0.zip",
        url="https://github.com/qxsigmawork-dev/Super-Pos/releases/download/garments-v2.0.0/update.zip",
        size=len(payload),
    )

    downloaded = download_release_asset(
        asset,
        destination,
        expected_version="2.0.0",
        expected_channel="garments",
        progress=lambda received, total: progress.append((received, total)),
    )

    assert downloaded == destination
    assert destination.read_bytes() == payload
    assert progress[-1] == (len(payload), len(payload))
    assert not destination.with_name(destination.name + ".part").exists()


def test_download_rejects_non_github_asset_and_user_data_archive(monkeypatch, tmp_path):
    asset = ReleaseAsset("update.zip", "https://example.com/update.zip", 10)
    with pytest.raises(UpdateError, match="trusted GitHub HTTPS"):
        download_release_asset(
            asset,
            tmp_path / "update.zip",
            expected_version="2.0.0",
            expected_channel="garments",
        )

    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr("Super_POS.exe", b"exe")
        archive.writestr("_internal/credentials.json", b"secret")

    class FakeResponse(io.BytesIO):
        def __init__(self, content):
            super().__init__(content)
            self.headers = {"Content-Length": str(len(content))}

    monkeypatch.setattr(
        update_service.urllib.request,
        "urlopen",
        lambda *args, **kwargs: FakeResponse(payload.getvalue()),
    )
    protected_asset = ReleaseAsset(
        "update.zip",
        "https://github.com/qxsigmawork-dev/Super-Pos/releases/download/garments-v2.0.0/update.zip",
        len(payload.getvalue()),
    )
    with pytest.raises(UpdateError, match="user data"):
        download_release_asset(
            protected_asset,
            tmp_path / "protected.zip",
            expected_version="2.0.0",
            expected_channel="garments",
        )
    assert not (tmp_path / "protected.zip").exists()

    wrong_channel = io.BytesIO()
    with zipfile.ZipFile(wrong_channel, "w") as archive:
        archive.writestr("Super_POS.exe", b"exe")
        archive.writestr(
            "_internal/app_version.json",
            b'{"version":"2.0.0","channel":"main"}',
        )

    monkeypatch.setattr(
        update_service.urllib.request,
        "urlopen",
        lambda *args, **kwargs: FakeResponse(wrong_channel.getvalue()),
    )
    wrong_channel_asset = ReleaseAsset(
        "update.zip",
        "https://github.com/qxsigmawork-dev/Super-Pos/releases/download/garments-v2.0.0/update.zip",
        len(wrong_channel.getvalue()),
    )
    with pytest.raises(UpdateError, match="selected channel release"):
        download_release_asset(
            wrong_channel_asset,
            tmp_path / "wrong-channel.zip",
            expected_version="2.0.0",
            expected_channel="garments",
        )


def test_patch_archive_validation_checks_base_and_payload_manifest(tmp_path):
    archive_path = tmp_path / "patch.zip"
    manifest = {
        "format": "superpos-patch",
        "schema": 1,
        "channel": "garments",
        "base_version": "1.9.0",
        "version": "2.1.0",
        "files": ["_internal/app_version.json", "_internal/new_module.dat"],
        "delete": ["_internal/old_module.dat"],
    }
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("_superpos_patch.json", json.dumps(manifest))
        archive.writestr(
            "_internal/app_version.json",
            '{"version":"2.1.0","channel":"garments"}',
        )
        archive.writestr("_internal/new_module.dat", b"new")

    validated = update_service._validate_update_archive(
        archive_path,
        "2.1.0",
        "garments",
        "1.9.0",
    )
    assert validated.kind == "patch"
    assert validated.base_version == "1.9.0"

    with pytest.raises(UpdateError, match="does not match"):
        update_service._validate_update_archive(
            archive_path,
            "2.1.0",
            "garments",
            "1.8.0",
        )


def test_patch_archive_rejects_protected_paths_and_manifest_mismatches(tmp_path):
    archive_path = tmp_path / "unsafe-patch.zip"
    manifest = {
        "format": "superpos-patch",
        "schema": 1,
        "channel": "garments",
        "base_version": "1.9.0",
        "version": "2.1.0",
        "files": ["_internal/app_version.json", "super_pos.db"],
        "delete": [],
    }
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("_superpos_patch.json", json.dumps(manifest))
        archive.writestr(
            "_internal/app_version.json",
            '{"version":"2.1.0","channel":"garments"}',
        )
        archive.writestr("super_pos.db", b"database")

    with pytest.raises(UpdateError, match="user data"):
        update_service._validate_update_archive(
            archive_path,
            "2.1.0",
            "garments",
            "1.9.0",
        )


def test_database_update_backup_is_a_verified_copy(tmp_path):
    database_path = tmp_path / "super_pos.db"
    connection = sqlite3.connect(database_path)
    connection.execute("CREATE TABLE sample (value TEXT NOT NULL)")
    connection.execute("INSERT INTO sample VALUES ('preserved')")
    connection.commit()
    connection.close()

    backup_path = create_database_update_backup(
        database_path,
        tmp_path / "local-backups",
    )

    backup = sqlite3.connect(backup_path)
    assert backup.execute("SELECT value FROM sample").fetchone() == ("preserved",)
    backup.close()
    source = sqlite3.connect(database_path)
    assert source.execute("SELECT value FROM sample").fetchone() == ("preserved",)
    source.close()


def test_system_settings_exposes_channel_updates_tab():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from views.system_settings_window import SystemSettingsWindow

    class SettingsStore:
        def __init__(self):
            self.values = {}
            self.connection = sqlite3.connect(":memory:")

        def get_setting(self, key, default=""):
            return self.values.get(key, default)

        def set_setting(self, key, value):
            self.values[key] = value

    app = QApplication.instance() or QApplication([])
    store = SettingsStore()
    window = SystemSettingsWindow(db_manager=store)
    try:
        window.resize(1000, 700)
        window.show()
        tab_index = next(
            index
            for index in range(window.tabs.count())
            if window.tabs.tabText(index) == "Updates"
        )
        window.tabs.setCurrentIndex(tab_index)
        app.processEvents()
        assert window.update_channel_label.text() == "main"
        assert window.check_updates_button.text() == "Check for Update"
        assert window.install_update_button.text() == "Install Update"
        assert window.install_update_button.isHidden()
        assert window.release_notes_edit.isReadOnly()
        assert window.release_notes_edit.width() > 0
        assert window.release_notes_edit.height() >= 190
        assert window.tabs.widget(tab_index).findChild(
            type(window.release_notes_edit)
        ) is window.release_notes_edit
        window._handle_release_check(
            ChannelRelease(
                tag_name="main-v2.0.0",
                version="2.0.0",
                notes="Main update notes",
                page_url="https://github.com/qxsigmawork-dev/Super-Pos/releases/tag/main-v2.0.0",
                asset=ReleaseAsset(
                    "SuperPOS_main_v2.0.0.zip",
                    "https://github.com/qxsigmawork-dev/Super-Pos/releases/download/main-v2.0.0/update.zip",
                    1024,
                ),
            )
        )
        assert not window.install_update_button.isHidden()
        assert window.latest_release_version_label.text() == "2.0.0 (main-v2.0.0)"
        assert window.release_notes_edit.toPlainText() == "Main update notes"
    finally:
        window.close()
        app.processEvents()
        store.connection.close()
