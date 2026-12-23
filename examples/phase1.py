"""Two independent Python agents, one shared checkout and a memory repository."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from sentry.connectors.memory import MemoryRepository
from sentry.connectors.registry import RepositoryRegistry
from sentry.core.trace import TraceReader, TraceWriter
from sentry.runtime.application import Runtime
from sentry.runtime.registry import AgentRegistry


CONFIG = """\
version: 1
repositories:
  app:
    kind: local
    root: checkout
    exclude: [".git/**", "**/.env*", "**/*.pem"]
  handbook:
    kind: memory
profiles:
  developer:
    allow: [repo.app.search, repo.app.read]
    max_calls: 2
  assistant:
    allow: [repo.app.read, repo.handbook.read]
    read_paths:
      app: ["notes/**"]
    max_calls: 2
"""


async def developer(invoke, task):
    return [await invoke("repo.app.search", {"query": task, "path": "src"})]


async def assistant(invoke, task):
    return [
        await invoke("repo.app.read", {"path": "notes/today.txt"}),
        await invoke("repo.app.read", {"path": "src/app.py"}),
        await invoke("repo.app.search", {"query": task, "path": "src"}),
        await invoke("repo.handbook.read", {"path": "hours.txt"}),
    ]


async def demo(base: Path):
    checkout = base / "checkout"
    (checkout / "src").mkdir(parents=True)
    (checkout / "notes").mkdir()
    (checkout / "src/app.py").write_text("def launch(): pass", encoding="utf-8")
    (checkout / "notes/today.txt").write_text("Ship on Friday", encoding="utf-8")
    config = base / "runtime.yaml"
    config.write_text(CONFIG, encoding="utf-8")
    agents = AgentRegistry()
    agents.register("code", lambda: developer)
    agents.register("notes", lambda: assistant)
    repositories = RepositoryRegistry()
    repositories.register("memory", lambda settings, paths: MemoryRepository(
        {"hours.txt": "09:00 to 17:00"}, paths, settings.exclude
    ))
    db = base / "runs.duckdb"
    with TraceWriter(db) as journal:
        runtime = Runtime(config, agents, repositories, journal)
        dev, notes = await asyncio.gather(
            runtime.run("code", "developer", "launch", session_id="demo"),
            runtime.run("notes", "assistant", "launch", session_id="demo"),
        )
    assert dev[0].status == "ok" and dev[0].content["matches"]
    assert [call.status for call in notes] == ["ok", "denied", "denied", "ok"]
    assert notes[0].content["content"] == "Ship on Friday"
    assert notes[3].content["content"] == "09:00 to 17:00"
    with TraceReader(db) as reader:
        for run in reader.list_runs():
            print(run["profile"], run["status"], run["trace_id"])
            for call in reader.list_calls(run["trace_id"]):
                print("  ", call["status"], call["reason"])


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        asyncio.run(demo(Path(folder)))
