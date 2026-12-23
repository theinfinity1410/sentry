"""Offline, installed-wheel demo. Run with python examples/mcp/demo.py."""

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from uuid import UUID

import yaml
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from sentry.core.replay import replay
from sentry.core.trace import TraceReader
from sentry.mcp import PROTOCOL_VERSION


async def demo(root: Path):
    checkout = root / "checkout"
    for folder in ("src", "notes"):
        (checkout / folder).mkdir(parents=True)
    (checkout / "src/app.py").write_text("launch = True", encoding="utf-8")
    (checkout / "notes/today.txt").write_text("Friday", encoding="utf-8")
    secret = "private-echo-sentinel"
    fixture = Path(__file__).with_name("echo.py").resolve()
    config = root / "gateway.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "repositories": {"app": {"kind": "local", "root": "checkout"}},
                "upstreams": {
                    name: {
                        "transport": "stdio",
                        "read_only": ["echo"],
                        "timeout": 3,
                        "argv": [sys.executable, "-I", str(fixture), str(root / name)],
                    }
                    for name in ("one", "two")
                },
                "profiles": {
                    "developer": {
                        "allow": ["repo.app.search", "mcp.one.echo", "mcp.two.echo"],
                        "max_calls": 3,
                    },
                    "assistant": {
                        "allow": ["repo.app.read"],
                        "read_paths": {"app": ["notes/**"]},
                        "max_calls": 2,
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    for profile in ("developer", "assistant"):
        db = root / f"{profile}.duckdb"
        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "sentry",
                "mcp",
                "serve",
                "--config",
                str(config),
                "--profile",
                profile,
                "--db",
                str(db),
                "--session-id",
                "demo",
            ],
        )
        ids = []

        async def call(name, arguments, status):
            reply = await session.call_tool(name, arguments)
            body = json.loads(reply.content[0].text)
            assert body["status"] == status and reply.isError == (status != "ok")
            ids.append(body["call_id"])
            return body.get("content")

        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            assert (await session.initialize()).protocolVersion == PROTOCOL_VERSION
            names = {t.name for t in (await session.list_tools()).tools}
            search = {"path": "src", "query": "launch"}
            if profile == "developer":
                assert names == {"repo.app.search", "mcp.one.echo", "mcp.two.echo"}
                assert "app.py" in str(await call("repo.app.search", search, "ok"))
                await call("mcp.one.echo", {"value": 123}, "invalid")
                assert await call("mcp.one.echo", {"value": secret}, "ok") == secret
                await call("mcp.two.echo", {"value": "slow"}, "timeout")
            else:
                assert names == {"repo.app.read"}
                assert "Friday" in str(await call("repo.app.read", {"path": "notes/today.txt"}, "ok"))
                await call("repo.app.search", search, "denied")
                await call("repo.app.read", {"path": "src/app.py"}, "denied")
                await call("mcp.one.echo", {"value": secret, "profile": "developer"}, "denied")
            await call("repo.app.write", {"path": "src/app.py"}, "denied")
        with TraceReader(db) as reader:
            (run,) = reader.list_runs()
            assert run["profile"] == profile and run["session_id"] == "demo"
            assert run["status"] == "completed"
            trace = UUID(run["trace_id"])
            calls = reader.list_calls(trace)
            assert [row["call_id"] for row in calls] == ids
            assert all(row["reason"] for row in calls)
            assert secret not in repr((run, calls, list(reader.iter_events(trace))))
        assert replay(trace, db).omitted_count == len(ids)
        assert all((root / name).read_bytes() == b"x" for name in ("one", "two"))
        print(profile, [row["status"] for row in calls])


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(demo(Path(tmp)))
