from uuid import uuid4

from sentry.core.events import ModelMessage, ToolCall, ToolResult
from sentry.core.replay import replay
from sentry.core.trace import TraceReader, TraceWriter
from sentry.runtime.contracts import RunContext
from sentry.adapters.replay_exec import replay_execution


def test_sessions_restart_and_structural_replay(tmp_path):
    db = tmp_path / 'sessions.duckdb'
    first, second, call = uuid4(), uuid4(), uuid4()
    with TraceWriter(db) as writer:
        journal = writer
        for tid, profile in [(first, 'developer'), (second, 'assistant')]:
            journal.start_run(RunContext(tid, tid, profile, 'session', 'task-id', 'rev'))
        journal.record_decision(first, call, 'repo.read', False, 'denied')
        journal.finish_call(first, call, 'denied', 'denied')
        journal.finish_run(first, 'completed')
    with TraceWriter(db):
        pass
    with TraceReader(db) as reader:
        runs = {r['trace_id']: r for r in reader.list_runs()}
        assert runs[str(first)]['status'] == 'completed'
        assert runs[str(second)]['status'] == 'interrupted'
        assert reader.list_calls(first)[0]['status'] == 'denied'
    assert replay(first, db).exit_code == 0
    assert replay(second, db).exit_code == 0
    assert replay_execution(first, db).exit_code == 2


def test_storage_omits_nested_payloads_and_export(tmp_path):
    db, out = tmp_path / 'safe.duckdb', tmp_path / 'safe.parquet'
    tid, call = uuid4(), uuid4()
    secret = 'SECRET-unique-nested-value'
    with TraceWriter(db) as writer:
        writer.append(ModelMessage(msg_id=uuid4(), trace_id=tid, seq=0, role='user', content=secret, model_id='model', response_id=secret))
        writer.append(ToolCall(trace_id=tid, seq=1, call_id=call, tool='tool', args={'nested': {'secret': secret}}))
        writer.append(ToolResult(trace_id=tid, seq=2, call_id=call, tool='tool', result={'secret': secret}, error=secret, is_error=True))
        writer.export_parquet(out)
        assert secret not in str(writer.connection.execute('select * from events').fetchall())
    assert secret.encode() not in out.read_bytes()
    report = replay(tid, db)
    assert report.omitted_count == 1 and report.exit_code == 0
    assert replay_execution(tid, db).exit_code == 2


def test_single_writer_and_interrupted_call(tmp_path):
    import pytest

    db = tmp_path / "journal.duckdb"
    tid, cid = uuid4(), uuid4()
    with TraceWriter(db) as writer:
        writer.start_run(RunContext(tid, tid, "dev", "s", "t", "v"))
        writer.record_decision(tid, cid, "repo.app.read", True, "allowed")
        with pytest.raises(RuntimeError, match="already open"):
            TraceWriter(db)
    with TraceWriter(db):
        pass
    with TraceReader(db) as reader:
        assert reader.list_calls(tid)[0]["status"] == "interrupted"
