import subprocess
import pytest
from sentry.connectors.remote.snapshot import GitSnapshot
from sentry.connectors.remote.workspace import RemoteWorkspace


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True).stdout.decode().strip()


def test_snapshot_pins_branch_and_hides_siblings(tmp_path):
    git(tmp_path, "init")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "file").write_text("needle old")
    (tmp_path / "b" / "secret").write_text("needle secret")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "initial")
    snapshot = GitSnapshot(tmp_path, subtree="a")
    old = snapshot.commit
    (tmp_path / "a" / "file").write_text("needle new")
    git(tmp_path, "commit", "-am", "advance")
    assert snapshot.list() == {"entries": ["file"], "truncated": False, "commit": old}
    assert snapshot.search("needle")["matches"][0]["snippet"] == "needle old"
    assert snapshot.read("file")["commit"] == old
    with pytest.raises(ValueError):
        snapshot.read("../b/secret")
    with pytest.raises(PermissionError):
        RemoteWorkspace(tmp_path)


def test_snapshot_restrictions_and_links(tmp_path):
    git(tmp_path, "init")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    (tmp_path / "ok").mkdir()
    (tmp_path / "ok" / "file").write_text("hello")
    (tmp_path / "secret").write_text("hello")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "initial")
    repo = GitSnapshot(tmp_path, allowed_paths=["ok/**"])
    assert repo.list()["entries"] == ["ok/file"]
    with pytest.raises(PermissionError):
        repo.read("secret")
