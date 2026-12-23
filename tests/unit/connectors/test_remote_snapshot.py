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


def test_workspace_rechecks_access_and_pins_during_search(tmp_path, monkeypatch):
    git(tmp_path, "init")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    for name in ("a", "b"):
        (tmp_path / name).write_text("needle old")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "base")
    base = git(tmp_path, "rev-parse", "HEAD")
    blob = git(tmp_path, "rev-parse", "HEAD:a")
    git(tmp_path, "update-index", "--add", "--cacheinfo", f"120000,{blob},link")
    git(tmp_path, "update-index", "--add", "--cacheinfo", f"160000,{base},nested")
    git(tmp_path, "commit", "-m", "links")
    grants = {("alice", "project")}
    options = dict(enabled=True, owner="alice", authorize=lambda o, r: (o, r) in grants)
    with pytest.raises(PermissionError):
        RemoteWorkspace(tmp_path, repository="other", **options)
    workspace = RemoteWorkspace(tmp_path, repository="project", **options)
    assert workspace.list()["entries"] == ["a", "b"]
    for hidden in ("link", "nested"):
        with pytest.raises(FileNotFoundError):
            workspace.read(hidden)
    read = workspace.read

    def advance(path):
        if path == "a":
            (tmp_path / "b").write_text("needle new")
            git(tmp_path, "add", "b")
            git(tmp_path, "commit", "-m", "advance")
        return read(path)

    monkeypatch.setattr(workspace, "read", advance)
    result = workspace.search("needle")
    assert result["commit"] != git(tmp_path, "rev-parse", "HEAD")
    assert [m["snippet"] for m in result["matches"]] == ["needle old"] * 2
    grants.clear()
    for action in (workspace.list, lambda: workspace.read("b"), lambda: workspace.search("needle")):
        with pytest.raises(PermissionError):
            action()
