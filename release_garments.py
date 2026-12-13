from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath


ROOT = Path(__file__).resolve().parent
CHANNEL = "garments"
REPOSITORY = "qxsigmawork-dev/Super-Pos"
VERSION_PATTERN = re.compile(
    r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z"
)
AUTH_SESSION_ROOT = "whatsapp_bridge/auth_info_baileys"
PROTECTED_NAMES = {
    ".env",
    "camera_config.json",
    "config.json",
    "credentials.json",
    "license.key",
    "super_pos.db",
    "token.json",
}
EXCLUDED_PATH_PARTS = {
    "__pycache__",
    "__tests__",
    "auth_info_baileys",
    "logs",
    "test",
    "test-data",
    "test_data",
    "testdata",
    "tests",
    "whatsapp_auth",
}


class ReleaseError(RuntimeError):
    """A validation or release workflow error with a user-facing message."""


def validate_version(version: str) -> str:
    if not VERSION_PATTERN.fullmatch(version):
        raise ReleaseError(
            "Version must be stable X.Y.Z format (for example: 1.2.3), "
            "without a channel prefix."
        )
    return version


def release_tag(version: str) -> str:
    return f"{CHANNEL}-v{validate_version(version)}"


def require_garments_branch(branch: str) -> None:
    if branch != CHANNEL:
        raise ReleaseError(
            f"This release command only runs on the '{CHANNEL}' branch "
            f"(current branch: {branch or 'detached HEAD'})."
        )


def worktree_changes(status_output: str) -> list[str]:
    changes = []
    for line in status_output.splitlines():
        path = line[3:].replace("\\", "/").strip()
        if path == AUTH_SESSION_ROOT or path.startswith(AUTH_SESSION_ROOT + "/"):
            continue
        changes.append(line)
    return changes


def require_clean_worktree(status_output: str) -> None:
    changes = worktree_changes(status_output)
    if changes:
        formatted = "\n".join(f"  {line}" for line in changes)
        raise ReleaseError(
            "Commit or stash source changes before publishing. WhatsApp auth "
            f"session files are excluded from this check.\n{formatted}"
        )


def validate_release_archive(archive_path: Path, version: str) -> None:
    expected_version = validate_version(version)
    if not archive_path.is_file():
        raise ReleaseError(f"Release ZIP was not created: {archive_path}")

    try:
        with zipfile.ZipFile(archive_path) as archive:
            files: set[str] = set()
            version_entries = []
            for entry in archive.infolist():
                name = entry.filename.replace("\\", "/")
                posix_path = PurePosixPath(name)
                windows_path = PureWindowsPath(name)
                if (
                    posix_path.is_absolute()
                    or windows_path.is_absolute()
                    or windows_path.drive
                    or ".." in posix_path.parts
                ):
                    raise ReleaseError("Release ZIP contains an unsafe path.")

                parts = tuple(part.casefold() for part in posix_path.parts)
                leaf = parts[-1] if parts else ""
                if (
                    leaf in PROTECTED_NAMES
                    or leaf.endswith(
                        (".db", ".sqlite", ".sqlite3", ".log", ".pyc", ".pyo")
                    )
                    or any(part in EXCLUDED_PATH_PARTS for part in parts)
                ):
                    raise ReleaseError(
                        f"Release ZIP contains protected or local data: {name}"
                    )

                if entry.is_dir():
                    continue
                files.add(name.rstrip("/"))
                if name.casefold() in {
                    "app_version.json",
                    "_internal/app_version.json",
                }:
                    version_entries.append(entry)

            if "Super_POS.exe" not in files:
                raise ReleaseError(
                    "Release ZIP must contain Super_POS.exe at its root."
                )
            if len(version_entries) != 1:
                raise ReleaseError(
                    "Release ZIP must contain exactly one app_version.json."
                )
            metadata = json.loads(
                archive.read(version_entries[0]).decode("utf-8-sig")
            )
    except (OSError, zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ReleaseError(f"Could not validate release ZIP: {error}") from error

    if (
        not isinstance(metadata, dict)
        or metadata.get("channel") != CHANNEL
        or metadata.get("version") != expected_version
    ):
        raise ReleaseError(
            f"Release ZIP metadata must match {CHANNEL}-v{expected_version}."
        )


def _git(*args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(ROOT), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise ReleaseError(f"Git command failed: {detail}")
    return result.stdout.strip()


def _run_build(version: str) -> Path:
    powershell = shutil.which("powershell.exe") or shutil.which("pwsh.exe")
    if not powershell:
        raise ReleaseError("PowerShell is required to run build_release.ps1.")

    result = subprocess.run(
        [
            powershell,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "build_release.ps1"),
            "-Version",
            version,
            "-Channel",
            CHANNEL,
        ],
        cwd=ROOT,
        check=False,
    )
    if result.returncode:
        raise ReleaseError(f"Release build failed with exit code {result.returncode}.")

    return (
        ROOT
        / "dist"
        / f"{CHANNEL}-release"
        / "releases"
        / f"SuperPOS_{CHANNEL}_v{version}.zip"
    )


def _manual_upload_instructions(tag: str, archive_path: Path, target: str) -> None:
    release_url = f"https://github.com/{REPOSITORY}/releases/new?tag={tag}"
    print("\nUpload is ready; GitHub CLI is unavailable or not authenticated.")
    print(f"Repository: https://github.com/{REPOSITORY}")
    print(f"Release tag: {tag}")
    print(f"ZIP asset: {archive_path}")
    print(f"Create the release and upload the ZIP: {release_url}")
    print(
        "On GitHub, set the target branch to 'garments' when creating the tag, "
        "and publish it as a stable release, not a prerelease."
    )
    print(
        "If you install and authenticate GitHub CLI, this command will publish it:\n"
        f'gh release create {tag} "{archive_path}" --repo {REPOSITORY} '
        f'--title "Garments {tag}" --notes "Garments client update {tag}." '
        f"--target {target}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build and publish a channel-isolated Garments client release."
    )
    parser.add_argument(
        "version",
        nargs="?",
        help="Stable X.Y.Z version; if omitted, the script prompts for one.",
    )
    args = parser.parse_args(argv)

    try:
        expected_python = ROOT / ".venv" / "Scripts" / "python.exe"
        if not expected_python.is_file():
            raise ReleaseError(
                f"Project virtual environment is missing: {expected_python}"
            )
        if Path(sys.executable).resolve() != expected_python.resolve():
            raise ReleaseError(
                "Run this through garments_update.bat so the project .venv is used."
            )

        require_garments_branch(_git("branch", "--show-current"))
        require_clean_worktree(_git("status", "--porcelain", "--untracked-files=all"))

        version_input = args.version
        if version_input is None:
            version_input = input("Garments release version (X.Y.Z): ").strip()
        version = validate_version(version_input.strip())
        tag = release_tag(version)
        if _git("tag", "--list", tag):
            raise ReleaseError(f"Local Git tag already exists: {tag}")

        target = _git("rev-parse", "HEAD")
        print(f"Building {tag} from commit {target}...")
        archive_path = _run_build(version)
        validate_release_archive(archive_path, version)
        print(f"Verified release ZIP: {archive_path}")

        gh = shutil.which("gh")
        if gh is None or subprocess.run(
            [gh, "auth", "status"],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode:
            _manual_upload_instructions(tag, archive_path, target)
            return 0

        remote_tag = subprocess.run(
            [
                "git",
                "-C",
                str(ROOT),
                "ls-remote",
                "--exit-code",
                "--refs",
                "origin",
                f"refs/tags/{tag}",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if remote_tag.returncode == 0:
            raise ReleaseError(
                f"Remote Git tag already exists: {tag}. Choose a new version."
            )
        if remote_tag.returncode != 2:
            detail = (remote_tag.stderr or remote_tag.stdout).strip()
            raise ReleaseError(
                f"Could not check the remote tag before publishing: {detail}"
            )

        result = subprocess.run(
            [
                gh,
                "release",
                "create",
                tag,
                str(archive_path),
                "--repo",
                REPOSITORY,
                "--title",
                f"Garments {tag}",
                "--notes",
                f"Garments client update {tag}.",
                "--target",
                target,
            ],
            cwd=ROOT,
            check=False,
        )
        if result.returncode:
            print(
                "\nGitHub Release creation failed. The verified ZIP is ready "
                "for manual upload."
            )
            _manual_upload_instructions(tag, archive_path, target)
            return result.returncode

        print(f"Published {tag} with {archive_path.name}.")
        print("Clients can install it from System Settings > Updates.")
        return 0
    except (ReleaseError, OSError, subprocess.SubprocessError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
