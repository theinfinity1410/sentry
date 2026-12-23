"""Offline scheduled repository digest. Run with python -m examples.phase4."""
from datetime import datetime, timezone
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time

from sentry.adapters import HookDecision, LangGraphAdapter, NoOpHooks
from sentry.approvals import ApprovalStore
from sentry.automation.scheduler import JobStore, Scheduler
from sentry.connectors.remote.snapshot import GitSnapshot
from sentry.integrations import Authority, Messaging


class Outbox:
    def __init__(self):
        self.sent = []

    def authorized(self, owner, account, operation):
        return (owner, account, operation) == ("alice", "demo", "messaging.send")

    def send_message(self, owner, arguments, revision):
        if not self.authorized(owner, arguments["account"], "messaging.send") or revision != "v1":
            raise PermissionError
        self.sent.append(arguments)


class ReadOnly(NoOpHooks):
    def on_tool_call(self, call):
        return HookDecision(allow=call.tool == "summary" and call.args == {"text": "TODO"})


def demo(base: Path, reviewer):
    repo = base / "checkout"
    repo.mkdir()
    (repo / "notes.txt").write_text("TODO: review\nDone\n", encoding="utf-8")
    for args in (["init", "-q"], ["add", "notes.txt"],
                 ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                  "commit", "-qm", "Fixture"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True)

    now = datetime(2026, 1, 1, 9, tzinfo=timezone.utc)
    store = JobStore(base / "jobs.db")
    store.create("digest", "alice", "reader", "UTC", "09:00", after=now.replace(hour=8))
    summaries = []

    def summarize(job, run):
        snapshot = GitSnapshot(repo, allowed_paths=["notes.txt"])

        def summary(text):
            matches = snapshot.search(text)["matches"]
            return f"Open items: {len(matches)} at {snapshot.commit}"

        graph = LangGraphAdapter(tools={"summary": summary}, task_text="TODO")
        answer = graph.run(job.id, hooks=ReadOnly())
        if any(getattr(event, "is_error", False) for event in answer.trace.events):
            raise RuntimeError("summary failed")
        summaries.append(answer.text)

    worker = Scheduler(store, authorize=lambda j: (j.owner, j.profile) == ("alice", "reader"),
                       execute=summarize)
    run, = worker.poll(now)
    if run.status != "succeeded" or worker.poll(now):
        raise RuntimeError("unexpected scheduler outcome")

    # The reader cannot send messages. A separate, trusted sender reviews the draft.
    outbox = Outbox()
    sender = Messaging(Authority("alice", "sender", "demo", "v1", writes_enabled=True),
                       outbox, ApprovalStore(), lambda a, op: op == "messaging.send")
    draft = sender.draft_message("reports", ["team@example.invalid"], summaries[0],
                                 timezone="UTC", revision="v1", expires_at=time.time() + 60)
    token = sender.approve(draft, reviewer)
    if token:
        sender.submit(draft, token)
    return outbox.sent


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        # Deterministic approval for this disposable fake destination only.
        sent = demo(Path(directory), lambda r: r.arguments["recipients"] == ["team@example.invalid"])
        print(f"Fake deliveries: {len(sent)}")
