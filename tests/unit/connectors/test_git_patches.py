from dataclasses import dataclass
import subprocess
import sys
import time
import types

import pytest

from sentry.connectors.git import GitPatches


@dataclass(frozen=True)
class Request:
    actor: str
    profile: str
    tool: str
    arguments: dict
    target: str
    target_revision: str
    policy_revision: str
    diff: str
    expires_at: float


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "sentry.approvals", types.SimpleNamespace(ApprovalRequest=Request))
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "Test"], check=True)
    (tmp_path / "a.txt").write_text("original\n", encoding="utf-8")
    (tmp_path / "other.txt").write_text("untouched\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-qm", "base"], check=True)
    patches = GitPatches(tmp_path, ["*.txt"])
    if not patches._supported():
        monkeypatch.setattr(patches, "_supported", lambda: True)
        monkeypatch.setattr(patches, "_replace", lambda path, old, new: (tmp_path / path).write_text(new, encoding="utf-8"))
    return tmp_path, patches


class Store:
    def __init__(self):
        self.used = False
    def consume(self, token, request):
        if self.used or token != "approved":
            return False
        self.used = True
        return True


def request(patches, preview):
    return patches.approval_request(preview, actor="alice", profile="dev", policy_revision="1", expires_at=time.time()+60)


def test_apply_preserves_unrelated_dirty_file_and_rejects_replay(repo):
    root, patches = repo
    (root / "other.txt").write_text("dirty\n", encoding="utf-8")
    preview = patches.preview({"a.txt": "changed\n"})
    approval = request(patches, preview)
    store = Store()
    record = patches.apply(preview, approval, "approved", store, authorize=lambda p: True, actor="alice", profile="dev", policy_revision="1")
    assert record["outcome"] == "applied"
    assert (root / "a.txt").read_text() == "changed\n"
    assert (root / "other.txt").read_text() == "dirty\n"
    with pytest.raises(PermissionError):
        patches.apply(preview, approval, "approved", store, authorize=lambda p: True, actor="alice", profile="dev", policy_revision="1")


def test_stale_file_policy_and_path_denied(repo):
    root, patches = repo
    preview = patches.preview({"a.txt": "changed\n"})
    approval = request(patches, preview)
    (root / "a.txt").write_text("different\n", encoding="utf-8")
    with pytest.raises(PermissionError):
        patches.apply(preview, approval, "approved", Store(), authorize=lambda p: True, actor="alice", profile="dev", policy_revision="1")
    with pytest.raises(PermissionError):
        patches.apply(preview, approval, "approved", Store(), authorize=lambda p: True, actor="alice", profile="dev", policy_revision="2")
    with pytest.raises(ValueError):
        patches.preview({"../escape.txt": "x\n"})


def test_interrupted_write_requires_reconciliation(repo, monkeypatch):
    root, patches = repo
    preview = patches.preview({"a.txt": "changed\n", "other.txt": "changed too\n"})
    approval = request(patches, preview)
    real_replace = patches._replace
    def interrupt(path, old, new):
        if path == "other.txt":
            raise OSError("interrupted")
        real_replace(path, old, new)
    monkeypatch.setattr(patches, "_replace", interrupt)
    with pytest.raises(OSError):
        patches.apply(preview, approval, "approved", Store(), authorize=lambda p: True, actor="alice", profile="dev", policy_revision="1")
    import json
    records = [json.loads(p.read_text()) for p in patches.state.glob("*.json")]
    assert records[0]["outcome"] == "uncertain"
    assert records[0]["paths"] == ["a.txt", "other.txt"]
    fresh = patches.preview({"other.txt": "new\n"})
    with pytest.raises(RuntimeError, match="unreconciled"):
        patches.apply(fresh, request(patches, fresh), "approved", Store(), authorize=lambda p: True, actor="alice", profile="dev", policy_revision="1")


def test_unsupported_platform_fails_closed(repo, monkeypatch):
    root, patches = repo
    preview = patches.preview({"a.txt": "changed\n"})
    monkeypatch.setattr(patches, "_supported", lambda: False)
    with pytest.raises(NotImplementedError):
        patches.apply(preview, request(patches, preview), "approved", Store(), authorize=lambda p: True, actor="alice", profile="dev", policy_revision="1")
    assert (root / "a.txt").read_text() == "original\n"

def test_fresh_identity_and_explicit_grant_required(repo):
    root, patches = repo
    preview = patches.preview({"a.txt": "changed\n"})
    approval = request(patches, preview)
    for actor, profile, grant in [("bob", "dev", True), ("alice", "other", True), ("alice", "dev", "yes")]:
        with pytest.raises(PermissionError):
            patches.apply(preview, approval, "approved", Store(), actor=actor, profile=profile,
                          authorize=lambda path: grant, policy_revision="1")
    assert (root / "a.txt").read_text() == "original\n"
