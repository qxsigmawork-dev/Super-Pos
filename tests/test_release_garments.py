import json
import zipfile

import pytest

from release_garments import (
    ReleaseError,
    build_patch_archive,
    release_tag,
    require_clean_worktree,
    require_garments_branch,
    validate_release_archive,
    validate_patch_archive,
    validate_version,
)


def _make_archive(path, *, version="1.2.3", channel="garments", extras=()):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Super_POS.exe", b"exe")
        archive.writestr(
            "_internal/app_version.json",
            json.dumps({"version": version, "channel": channel}),
        )
        for name, content in extras:
            archive.writestr(name, content)
    return path


def _make_full_archive(path, *, version, files):
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
        archive.writestr(
            "_internal/app_version.json",
            json.dumps({"version": version, "channel": "garments"}),
        )
    return path


def test_release_version_and_tag_are_stable_garments_versions():
    assert validate_version("1.2.3") == "1.2.3"
    assert release_tag("1.2.3") == "garments-v1.2.3"
    with pytest.raises(ReleaseError, match="stable X.Y.Z"):
        validate_version("main-v1.2.3")
    with pytest.raises(ReleaseError, match="stable X.Y.Z"):
        validate_version("1.2.3-rc1")


def test_release_only_runs_on_garments_branch():
    require_garments_branch("garments")
    with pytest.raises(ReleaseError, match="only runs on the 'garments' branch"):
        require_garments_branch("main")


def test_release_cleanliness_ignores_only_whatsapp_auth_sessions():
    require_clean_worktree(
        " M whatsapp_bridge/auth_info_baileys/session.json\n"
        "?? whatsapp_bridge/auth_info_baileys/new-session.json\n"
    )
    with pytest.raises(ReleaseError, match="Commit or stash source changes"):
        require_clean_worktree(" M views/sales_window.py\n")


def test_release_archive_requires_matching_version_and_channel(tmp_path):
    archive_path = _make_archive(tmp_path / "garments.zip")
    validate_release_archive(archive_path, "1.2.3")
    with pytest.raises(ReleaseError, match="metadata must match"):
        validate_release_archive(archive_path, "1.2.4")


@pytest.mark.parametrize(
    "entry",
    [
        ("credentials.json", b"secret"),
        ("token.json", b"secret"),
        ("super_pos.db", b"database"),
        ("whatsapp_auth/session.json", b"session"),
        ("tests/test_data.json", b"test data"),
    ],
)
def test_release_archive_rejects_protected_or_local_files(tmp_path, entry):
    archive_path = _make_archive(tmp_path / "unsafe.zip", extras=[entry])
    with pytest.raises(ReleaseError, match="protected or local data"):
        validate_release_archive(archive_path, "1.2.3")


def test_patch_builder_includes_only_changed_files_and_valid_manifest(tmp_path):
    base_archive = _make_full_archive(
        tmp_path / "base.zip",
        version="1.2.3",
        files={
            "Super_POS.exe": b"old executable",
            "_internal/heavy_runtime.dll": b"large unchanged runtime",
            "_internal/old_module.dat": b"removed",
        },
    )
    app_directory = tmp_path / "built-app"
    (app_directory / "_internal").mkdir(parents=True)
    (app_directory / "Super_POS.exe").write_bytes(b"new executable")
    (app_directory / "_internal" / "heavy_runtime.dll").write_bytes(
        b"large unchanged runtime"
    )
    (app_directory / "_internal" / "app_version.json").write_text(
        '{"version":"1.2.4","channel":"garments"}',
        encoding="utf-8",
    )
    output = build_patch_archive(
        base_archive,
        app_directory,
        "1.2.4",
        tmp_path / "SuperPOS_garments_patch_v1.2.4_from_v1.2.3.zip",
    )

    validate_patch_archive(output, "1.2.4", "1.2.3")
    with zipfile.ZipFile(output) as archive:
        assert set(archive.namelist()) == {
            "_superpos_patch.json",
            "Super_POS.exe",
            "_internal/app_version.json",
        }
        manifest = json.loads(archive.read("_superpos_patch.json"))
    assert manifest["files"] == ["Super_POS.exe", "_internal/app_version.json"]
    assert manifest["delete"] == ["_internal/old_module.dat"]


def test_patch_builder_rejects_non_garments_base_and_protected_paths(tmp_path):
    wrong_channel = _make_archive(
        tmp_path / "wrong-channel.zip",
        version="1.2.3",
        channel="main",
    )
    app_directory = tmp_path / "app"
    app_directory.mkdir()
    with pytest.raises(ReleaseError, match="not a garments-channel"):
        build_patch_archive(
            wrong_channel,
            app_directory,
            "1.2.4",
            tmp_path / "patch.zip",
        )

    protected_base = _make_full_archive(
        tmp_path / "protected-base.zip",
        version="1.2.3",
        files={
            "Super_POS.exe": b"exe",
            "super_pos.db": b"database",
        },
    )
    with pytest.raises(ReleaseError, match="protected or local data"):
        build_patch_archive(
            protected_base,
            app_directory,
            "1.2.4",
            tmp_path / "patch.zip",
        )
