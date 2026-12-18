"""Tests for the pure logic."""

import io
import zipfile

import pytest

from custom_components.private_updater.engine import (
    InstallError,
    RepoKind,
    RepoMeta,
    VersionSource,
    bump_resource_url,
    classify_repo,
    install_from_archive,
    installed_version,
    version_from_commit,
    version_from_release,
)

TOP = "example-ha-demo-abc1234/"


def make_zip(files: dict[str, str], top: str = TOP) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(top, "")
        for name, content in files.items():
            zf.writestr(top + name, content)
    return buf.getvalue()


PREFIX = "/local/private_updater/ha-demo-card/"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (PREFIX + "demo.js", PREFIX + "demo.js?v=1.2.0"),
        (PREFIX + "demo.js?v=1.1.0", PREFIX + "demo.js?v=1.2.0"),
        (PREFIX + "demo.js?x=1&v=1.1.0", PREFIX + "demo.js?x=1&v=1.2.0"),
        (PREFIX + "demo.js?v=1.2.0", None),
        ("/local/community/other/other.js?v=1", None),
        ("/local/private_updater/ha-demo-card-2/x.js", None),
    ],
)
def test_bump_resource_url(url, expected):
    assert bump_resource_url(url, PREFIX, "1.2.0") == expected


def test_classify_integration():
    meta = classify_repo("example/ha-demo", "main", ["hacs.json", "custom_components"], ["demo"])
    assert meta.kind is RepoKind.INTEGRATION
    assert meta.slug == "demo"
    assert meta.archive_dir == "custom_components/demo"
    assert meta.name == "ha-demo"


def test_classify_plugin():
    meta = classify_repo("example/ha-demo-card", "main", ["hacs.json", "dist", "src"], [])
    assert meta.kind is RepoKind.PLUGIN
    assert meta.slug == "ha-demo-card"
    assert meta.archive_dir == "dist"


@pytest.mark.parametrize(
    ("root", "integrations"),
    [
        (["custom_components"], ["demo"]),
        (["hacs.json", "custom_components"], ["one", "two"]),
        (["hacs.json", "src"], []),
    ],
)
def test_classify_rejects(root, integrations):
    with pytest.raises(InstallError):
        classify_repo("example/x", "main", root, integrations)


def test_version_from_release():
    remote = version_from_release(
        {"tag_name": "v1.2.0", "name": "", "body": "Notes", "html_url": "https://x/r"}
    )
    assert remote.version == "1.2.0"
    assert remote.ref == "v1.2.0"
    assert remote.source is VersionSource.RELEASE
    assert remote.summary == "v1.2.0"
    assert remote.notes == "Notes"


def test_version_from_commit_truncates_summary():
    remote = version_from_commit(
        {"sha": "3e7e974aaaaaaaa", "commit": {"message": "x" * 300 + "\n\nbody"}}
    )
    assert remote.version == "3e7e974"
    assert remote.ref == "3e7e974aaaaaaaa"
    assert remote.source is VersionSource.COMMIT
    assert len(remote.summary) == 255
    assert remote.summary.endswith("…")


INTEGRATION = RepoMeta("example/ha-demo", "main", RepoKind.INTEGRATION, "demo")
PLUGIN = RepoMeta("example/ha-demo-card", "main", RepoKind.PLUGIN, "ha-demo-card")


def test_installed_version_rules():
    assert installed_version(INTEGRATION, VersionSource.RELEASE, "1.0.0", "0.9.0") == "1.0.0"
    assert installed_version(INTEGRATION, VersionSource.COMMIT, "1.0.0", "abc1234") == "abc1234"
    assert installed_version(PLUGIN, VersionSource.COMMIT, None, None) is None


def test_install_replaces_target(tmp_path):
    target = tmp_path / "custom_components" / "demo"
    target.mkdir(parents=True)
    (target / "stale.py").write_text("old")
    archive = make_zip(
        {
            "custom_components/demo/__init__.py": "new",
            "custom_components/demo/translations/en.json": "{}",
            "README.md": "ignored",
            "custom_components/demo_other/x.py": "ignored",
        }
    )

    install_from_archive(archive, "custom_components/demo", target)

    assert sorted(p.relative_to(target).as_posix() for p in target.rglob("*")) == [
        "__init__.py",
        "translations",
        "translations/en.json",
    ]
    assert sorted(p.name for p in target.parent.iterdir()) == ["demo"]


def test_install_keeps_target_when_archive_lacks_folder(tmp_path):
    target = tmp_path / "www" / "private_updater" / "ha-demo-card"
    target.mkdir(parents=True)
    (target / "card.js").write_text("old")

    with pytest.raises(InstallError):
        install_from_archive(make_zip({"src/card.ts": "x"}), "dist", target)

    assert (target / "card.js").read_text() == "old"
    assert sorted(p.name for p in target.parent.iterdir()) == ["ha-demo-card"]


def test_install_rejects_path_traversal(tmp_path):
    target = tmp_path / "custom_components" / "demo"
    archive = make_zip({"custom_components/demo/../../../evil.py": "x"})

    with pytest.raises(InstallError):
        install_from_archive(archive, "custom_components/demo", target)

    assert not (tmp_path / "evil.py").exists()
    assert not target.exists()
