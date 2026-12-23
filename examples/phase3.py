"""Offline, disposable Phase 3 workflow. Run with python -m examples.phase3."""
import asyncio
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

from sentry.approvals import ApprovalStore
from sentry.assistants.conversations import ConversationStore, Turn
from sentry.assistants.memory import MemoryStore
from sentry.assistants.profiles import AssistantProfile, ProfileRegistry
from sentry.assistants.session import AssistantSession
from sentry.connectors.git import GitPatches
from sentry.connectors.local import LocalRepository
from sentry.core.trace import TraceReader, TraceWriter
from sentry.runtime.contracts import RunContext, Tool
from sentry.runtime.dispatcher import Dispatcher
from sentry.runtime.teams import Authority, DelegationEnvelope, Task, Team


async def demo(base: Path):
    checkout = base / "checkout"
    checkout.mkdir()
    file = checkout / "notes.txt"
    file.write_bytes(b"Draft\n")
    for command in (["init", "-q"], ["add", "notes.txt"],
                    ["-c", "user.name=Demo", "-c", "user.email=demo@example.invalid",
                     "commit", "-qm", "Initial notes"]):
        subprocess.run(["git", "-C", str(checkout), *command], check=True)

    owner, name, session = "owner", "editor", "session"
    path = base / "conversation.db"
    ConversationStore(path).append(owner, name, session, Turn("user", "Review notes"))
    profiles = ProfileRegistry()
    repo = LocalRepository(checkout, ["notes.txt"])
    tools = [Tool("repo.app.search", {"type": "object"}, repo.search),
             Tool("repo.app.read", {"type": "object"}, repo.read)]
    grants = Authority(frozenset(t.id for t in tools), (), 2)
    profiles.register(AssistantProfile(owner, name, agent="editor", tools=tuple(grants.allow)))
    memory = MemoryStore()
    assert memory.save(owner, name, "disabled") is None
    root = uuid4()
    context = RunContext(root, root, name, session, "review", "policy-1")
    db = base / "runs.duckdb"
    with TraceWriter(db) as journal:
        journal.start_run(context)
        dispatcher = Dispatcher(context, grants.profile(), tools, journal)
        team = Team(context, owner, grants, tools, journal)
        status = "failed"
        try:
            async def search(invoke, inputs):
                result = await invoke("repo.app.search", {"query": "Draft"})
                return result.content["matches"][0]["path"]

            async def review(invoke, inputs):
                result = await invoke("repo.app.read", {"path": "notes.txt"})
                return result.content["content"]

            async def editor(invoke, turn):
                assert turn.history == (Turn("user", "Review notes"),)
                tasks = tuple(Task(DelegationEnvelope(owner, key, (), grants), fn, str)
                              for key, fn in (("search", search), ("review", review)))
                results = await team.run(tasks, concurrency=2)
                assert results["search"].value == "notes.txt"
                assert results["review"].value == "Draft\n"
                assert (await invoke("repo.app.read", {"path": "notes.txt"})).reason == "call_limit"
                return "Reviewed notes.txt"

            assistant = AssistantSession(profiles, {"editor": lambda: editor},
                                         authorize=lambda p: p.owner_id == owner,
                                         conversations=ConversationStore(path), memory=memory)
            await assistant.send(owner, name, session, "Continue", dispatcher)
            patches = GitPatches(checkout, ["notes.txt"])
            preview = patches.preview({"notes.txt": "Reviewed\n"})
            request = patches.approval_request(preview, actor=owner, profile=name,
                                               policy_revision=context.policy_revision,
                                               expires_at=time.time() + 30)
            if patches._supported():
                approvals = ApprovalStore()
                # Deterministic reviewer for this disposable fixture only.
                token = approvals.request(request, lambda r: r.diff == (
                    "--- a/notes.txt\n+++ b/notes.txt\n@@ -1 +1 @@\n-Draft\n+Reviewed\n"))
                assert token
                try:
                    patches.apply(preview, request, token, approvals, actor=owner,
                                  profile=name, policy_revision="changed", authorize=lambda p: True)
                except PermissionError:
                    assert file.read_bytes() == b"Draft\n"
                else:
                    raise AssertionError("stale approval accepted")
                call = uuid4()
                journal.record_decision(root, call, request.tool, True, "approved")
                try:
                    record = patches.apply(preview, request, token, approvals, actor=owner,
                                           profile=name, policy_revision=context.policy_revision,
                                           authorize=lambda p: p == "notes.txt")
                except BaseException:
                    journal.finish_call(root, call, "unknown", "inspect_recovery_record")
                    raise
                journal.finish_call(root, call, "ok", record["outcome"])
                assert file.read_bytes() == b"Reviewed\n"
                assert not approvals.consume(token, request)
            else:
                print("Patch writes unavailable. Preview only.")
                assert file.read_bytes() == b"Draft\n"
            status = "completed"
        finally:
            team.close()
            dispatcher.close()
            journal.finish_run(root, status)
    with TraceReader(db) as reader:
        runs = reader.list_runs()
        assert len(runs) == 3 and all(r["status"] == "completed" for r in runs)
        assert sum(str(r["parent_id"]) == str(root) for r in runs) == 2
        for run in runs:
            print(run["task_id"], run["status"], run["parent_id"])
            for call in reader.list_calls(run["trace_id"]):
                print(" ", call["status"], call["reason"])


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        asyncio.run(demo(Path(folder)))
