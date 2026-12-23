from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import io
import time

import pytest

from sentry.approvals import ApprovalRequest, ApprovalStore
from sentry.cli.approval import prompt_approval


@pytest.fixture
def approval():
    return ApprovalRequest("alice", "dev", "patch", {"patch_digest": "abc"},
                           "file", "rev", "policy", "diff", time.time() + 60)


def test_deny_and_callback_failure(approval):
    store = ApprovalStore()
    assert store.request(approval, None) is None
    assert store.request(approval, lambda _: False) is None
    assert store.request(approval, lambda _: 1) is None
    def broken(_):
        raise RuntimeError()
    assert store.request(approval, broken) is None


def test_single_use_and_concurrent_consume(approval):
    store = ApprovalStore()
    token = store.request(approval, lambda _: True)
    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(lambda _: store.consume(token, approval), range(100)))
    assert sum(results) == 1
    assert not store.consume(token, approval)


@pytest.mark.parametrize("field,value", [("actor", "bob"), ("profile", "other"),
    ("tool", "other"), ("arguments", {"patch_digest": "changed"}),
    ("target", "other"), ("target_revision", "new"), ("policy_revision", "new"),
    ("diff", "changed"), ("expires_at", 1)])
def test_changed_request_is_denied(approval, field, value):
    store = ApprovalStore()
    token = store.request(approval, lambda _: True)
    assert not store.consume(token, replace(approval, **{field: value}))


def test_expiry_and_mutation_during_callback(approval, monkeypatch):
    store = ApprovalStore()
    monkeypatch.setattr("sentry.approvals.time.time", lambda: approval.expires_at)
    assert store.request(approval, lambda _: True) is None
    monkeypatch.setattr("sentry.approvals.time.time", lambda: approval.expires_at - 1)
    token = store.request(approval, lambda _: True)
    monkeypatch.setattr("sentry.approvals.time.time", lambda: approval.expires_at)
    assert not store.consume(token, approval)
    monkeypatch.setattr("sentry.approvals.time.time", lambda: approval.expires_at - 1)
    def mutate(req):
        req.arguments["patch_digest"] = "changed"
        return True
    assert store.request(approval, mutate) is None


def test_prompt_noninteractive_and_interactive(approval, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO())
    assert not prompt_approval(approval)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    assert prompt_approval(approval)
    output = capsys.readouterr().out
    assert "patch" in output and "file" in output and "diff" in output and "Expires:" in output
    monkeypatch.setattr("builtins.input", lambda _: "no")
    assert not prompt_approval(approval)

