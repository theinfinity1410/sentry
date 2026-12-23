"""A pre-runtime database must remain readable without loading any plugins."""
from pathlib import Path
from uuid import UUID

import duckdb

from sentry.core.trace import TraceReader, TraceWriter


def test_legacy_database_survives_runtime_writer(tmp_path):
    db = tmp_path / "previous.duckdb"
    fixture = Path(__file__).parents[1] / "fixtures/phase1_legacy.sql"
    with duckdb.connect(str(db)) as connection:
        connection.execute(fixture.read_text(encoding="utf-8"))
    trace_id = UUID("00000000-0000-4000-8000-000000000001")
    with TraceReader(db) as reader:
        before = reader.read_trace(trace_id)
        assert before.events[0].content == "legacy"
    with TraceWriter(db):
        pass
    with TraceReader(db) as reader:
        assert reader.read_trace(trace_id) == before
    # The pre-runtime query must still work after additive migrations.
    with duckdb.connect(str(db), read_only=True) as connection:
        assert connection.execute(
            "SELECT payload->>'content' FROM events WHERE trace_id = ? ORDER BY seq",
            [str(trace_id)],
        ).fetchall() == [("legacy",)]
