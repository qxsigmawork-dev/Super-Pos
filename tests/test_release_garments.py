import json
import zipfile

import pytest

from release_garments import (
    ReleaseError,
    release_tag,
    require_clean_worktree,
    require_garments_branch,
    validate_release_archive,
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
