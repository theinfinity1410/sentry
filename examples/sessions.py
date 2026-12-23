"""Persist two independent runs; labels are trusted IDs, never task text."""
from pathlib import Path
from uuid import uuid4

from sentry.core.trace import Journal, TraceReader, TraceWriter
from sentry.runtime.contracts import RunContext

path = Path("sessions.duckdb")
with TraceWriter(path) as writer:
    journal = Journal(writer)
    for profile in ("developer", "assistant"):
        trace_id, call_id = uuid4(), uuid4()
        journal.start_run(RunContext(trace_id, trace_id, profile, "session-1", "task-1", "policy-1"))
        journal.record_decision(trace_id, call_id, "repo.read", profile == "developer", "policy")
        journal.finish_call(trace_id, call_id, "ok" if profile == "developer" else "denied", "policy")
        journal.finish_run(trace_id, "completed")
with TraceReader(path) as reader:
    for run in reader.list_runs():
        print(run, reader.list_calls(run["trace_id"]))
