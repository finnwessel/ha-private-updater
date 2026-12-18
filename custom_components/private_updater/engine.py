"""Pure logic without Home Assistant imports: repo kinds, versions, archive install."""

from __future__ import annotations

import io
import shutil
import zipfile
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

HACS_MANIFEST = "hacs.json"
INTEGRATION_DIR = "custom_components"
PLUGIN_DIR = "dist"
SHORT_SHA_LENGTH = 7
SUMMARY_MAX_LENGTH = 255
NEW_SUFFIX = ".private_updater_new"
OLD_SUFFIX = ".private_updater_old"


class RepoKind(StrEnum):
    INTEGRATION = "integration"
    PLUGIN = "plugin"


class VersionSource(StrEnum):
    RELEASE = "release"
    COMMIT = "commit"


class InstallError(Exception):
    """The archive does not contain what the repo kind needs."""


@dataclass(frozen=True)
class RepoMeta:
    full_name: str
    default_branch: str
    kind: RepoKind
    # Integration domain (folder below custom_components) or repo name for plugins.
    slug: str

    @property
    def name(self) -> str:
        return self.full_name.split("/", 1)[1]

    @property
    def archive_dir(self) -> str:
        """Folder inside the repo that gets installed."""
        if self.kind is RepoKind.INTEGRATION:
            return f"{INTEGRATION_DIR}/{self.slug}"
        return PLUGIN_DIR


@dataclass(frozen=True)
class RemoteVersion:
    version: str
    ref: str
    source: VersionSource
    summary: str | None
    notes: str | None
    url: str | None


@dataclass(frozen=True)
class RepoState:
    meta: RepoMeta
    remote: RemoteVersion
    installed: str | None


def installed_version(
    meta: RepoMeta, source: VersionSource, manifest_version: str | None, recorded: str | None
) -> str | None:
    """Which version counts as installed.

    For integrations with releases the manifest on disk is the truth, so installs done
    by hand or by HACS are recognised. Otherwise only the updater's own record knows.
    """
    if meta.kind is RepoKind.INTEGRATION and source is VersionSource.RELEASE:
        return manifest_version
    return recorded


def classify_repo(
    full_name: str, default_branch: str, root_names: list[str], integration_dirs: list[str]
) -> RepoMeta:
    """Decide how a repo is installed, the same way HACS lays it out.

    ``root_names`` are the entries in the repo root, ``integration_dirs`` the folders
    below ``custom_components`` (empty if there is none).
    """
    if HACS_MANIFEST not in root_names:
        raise InstallError(f"{full_name} has no {HACS_MANIFEST}")
    if len(integration_dirs) == 1:
        return RepoMeta(full_name, default_branch, RepoKind.INTEGRATION, integration_dirs[0])
    if integration_dirs:
        raise InstallError(
            f"{full_name} has several integrations in {INTEGRATION_DIR}: "
            f"{', '.join(sorted(integration_dirs))}"
        )
    if PLUGIN_DIR in root_names:
        return RepoMeta(full_name, default_branch, RepoKind.PLUGIN, full_name.split("/", 1)[1])
    raise InstallError(f"{full_name} has neither {INTEGRATION_DIR}/<domain> nor {PLUGIN_DIR}/")


def version_from_release(release: dict) -> RemoteVersion:
    tag = release["tag_name"]
    body = release.get("body") or None
    return RemoteVersion(
        version=tag.removeprefix("v"),
        ref=tag,
        source=VersionSource.RELEASE,
        summary=_truncate(release.get("name") or tag),
        notes=body,
        url=release.get("html_url"),
    )


def version_from_commit(commit: dict) -> RemoteVersion:
    sha = commit["sha"]
    message = commit["commit"]["message"]
    return RemoteVersion(
        version=sha[:SHORT_SHA_LENGTH],
        ref=sha,
        source=VersionSource.COMMIT,
        summary=_truncate(message.splitlines()[0]),
        notes=message,
        url=commit.get("html_url"),
    )


def _truncate(text: str) -> str:
    if len(text) <= SUMMARY_MAX_LENGTH:
        return text
    return text[: SUMMARY_MAX_LENGTH - 1] + "…"


def bump_resource_url(url: str, path_prefix: str, version: str) -> str | None:
    """Set ``?v=<version>`` on a card resource URL below ``path_prefix``.

    The browser caches ``/local/`` for a month, so a new version needs a new URL.
    Returns ``None`` if the URL is not below ``path_prefix`` or already has this version.
    """
    parts = urlsplit(url)
    if not parts.path.startswith(path_prefix):
        return None
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "v"]
    query.append(("v", version))
    new_url = urlunsplit(parts._replace(query=urlencode(query)))
    return None if new_url == url else new_url


def install_from_archive(archive: bytes, archive_dir: str, target: Path) -> None:
    """Replace ``target`` with ``archive_dir`` from a GitHub zipball.

    GitHub puts everything below one top folder (``<owner>-<repo>-<sha>/``). The new
    content is unpacked next to the target first and swapped in by renaming, so a
    broken download never leaves a half-written folder behind.
    """
    new_dir = target.with_name(target.name + NEW_SUFFIX)
    old_dir = target.with_name(target.name + OLD_SUFFIX)
    for leftover in (new_dir, old_dir):
        shutil.rmtree(leftover, ignore_errors=True)
    target.parent.mkdir(parents=True, exist_ok=True)

    try:
        _extract_dir(archive, PurePosixPath(archive_dir), new_dir)
    except BaseException:
        shutil.rmtree(new_dir, ignore_errors=True)
        raise

    if target.exists():
        target.rename(old_dir)
    try:
        new_dir.rename(target)
    except BaseException:
        if old_dir.exists():
            old_dir.rename(target)
        raise
    shutil.rmtree(old_dir, ignore_errors=True)


def _extract_dir(archive: bytes, archive_dir: PurePosixPath, dest: Path) -> None:
    written = 0
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        for info in zf.infolist():
            parts = PurePosixPath(info.filename).parts
            # Drop GitHub's top folder, keep only what lies below archive_dir.
            inner = PurePosixPath(*parts[1:]) if len(parts) > 1 else None
            if inner is None or not inner.is_relative_to(archive_dir) or inner == archive_dir:
                continue
            relative = inner.relative_to(archive_dir)
            if relative.is_absolute() or ".." in relative.parts:
                raise InstallError(f"Unsafe path in archive: {info.filename}")
            path = dest.joinpath(*relative.parts)
            if info.is_dir():
                path.mkdir(parents=True, exist_ok=True)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, path.open("wb") as out:
                shutil.copyfileobj(src, out)
            written += 1
    if not written:
        raise InstallError(f"Archive contains no files below {archive_dir}/")
