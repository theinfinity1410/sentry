import json
from uuid import uuid4

from sentry.cli import mcp
from sentry.core.trace import TraceWriter
from sentry.runtime.contracts import RunContext


def test_config_check_is_offline_and_invalid_fails(tmp_path, capsys):
    path = tmp_path / "config.yaml"
    path.write_text("version: 1\nprofiles:\n  assistant:\n    max_calls: 1\n", encoding="utf-8")
    assert mcp.main(["config", "check", "--config", str(path)]) == 0
    path.write_text("version: 99\nprofiles: {}\n", encoding="utf-8")
    assert mcp.main(["config", "check", "--config", str(path)]) == 2
    assert "invalid" in capsys.readouterr().err


def test_session_inspection_scopes_profile_and_session(tmp_path, capsys):
    db = tmp_path / "traces.duckdb"
    with TraceWriter(db) as writer:
        for profile, session in [("assistant", "one"), ("developer", "one"), ("assistant", "two")]:
            trace = uuid4()
            context = RunContext(
                trace_id=trace,
                root_id=trace,
                profile=profile,
                session_id=session,
                task_id="task",
                policy_revision="v1",
            )
            writer.start_run(context)
            writer.finish_run(trace, "completed")
    assert (
        mcp.main(
            ["session", "inspect", "--db", str(db), "--profile", "assistant", "--session-id", "one"]
        )
        == 0
    )
    runs = json.loads(capsys.readouterr().out)
    assert len(runs) == 1
    assert runs[0]["profile"] == "assistant" and runs[0]["session_id"] == "one"


def test_missing_database_does_not_create_it(tmp_path, capsys):
    db = tmp_path / "missing.duckdb"
    assert mcp.main(["session", "inspect", "--db", str(db), "--profile", "a", "--session-id", "s"]) == 2
    assert not db.exists()


def test_missing_mcp_dependency_gives_guidance_without_creating_db(tmp_path, monkeypatch, capsys):
    import builtins

    original = builtins.__import__

    def without_mcp(name, *args, **kwargs):
        if name == "mcp":
            raise ModuleNotFoundError("mcp")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_mcp)
    path = tmp_path / "config.yaml"
    path.write_text("version: 1\nprofiles:\n  assistant:\n    max_calls: 1\n", encoding="utf-8")
    db = tmp_path / "traces.duckdb"
    assert (
        mcp.main(["mcp", "serve", "--config", str(path), "--profile", "assistant", "--db", str(db)]) == 2
    )
    output = capsys.readouterr()
    assert not output.out and "sentry-labs[mcp]" in output.err
    assert not db.exists()
