import asyncio
import sys
from types import SimpleNamespace

import pytest

from sentry.mcp.client import StdioClient

FIXTURE = r"""
import json, os, sys, time
mode = sys.argv[1]
count = 0
for line in sys.stdin:
    req = json.loads(line)
    if "id" not in req:
        continue
    method = req["method"]
    if method == "initialize":
        result = {"protocolVersion": "2025-11-25"}
    elif method == "tools/list":
        count += 1
        if mode == "loop":
            result = {"tools": [], "nextCursor": "same"}
        elif mode == "malformed":
            result = {"tools": "bad"}
        elif mode == "duplicate":
            result = {"tools": [{"name": "echo", "inputSchema": {}}, {"name": "echo", "inputSchema": {}}]}
        elif mode == "pages":
            result = {"tools": [{"name": "echo" if count == 1 else "other", "inputSchema": {}}]}
            if count == 1:
                result["nextCursor"] = "second"
        elif mode == "large":
            result = {"tools": [{"name": "x" * 600000, "inputSchema": {}}], "nextCursor": "second"} if count == 1 else {"tools": [{"name": "y" * 600000, "inputSchema": {}}]}
        elif mode == "notification":
            print(json.dumps({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}), flush=True)
            result = {"tools": []}
        else:
            schema = {"type": "object", "version": count if mode == "change" else 1}
            result = {"tools": [{"name": "echo", "inputSchema": schema}]}
    elif method == "tools/call":
        if mode == "slow":
            time.sleep(10)
        if mode == "die":
            sys.exit(1)
        result = {"content": [{"type": "text", "text": os.environ.get("SENTRY_CLIENT_SECRET", "absent") if mode == "env" else req["params"]["arguments"]["value"]}]}
    print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": result}), flush=True)
"""


def settings(tmp_path, mode="ok", timeout=1):
    fixture = tmp_path / "mcp_client_fixture.py"
    fixture.write_text(FIXTURE, encoding="utf-8")
    return SimpleNamespace(argv=[sys.executable, str(fixture), mode], env=[], timeout=timeout)


def test_discovery_snapshot_and_call(tmp_path):
    async def run():
        async with StdioClient(settings(tmp_path)) as client:
            schemas = await client.discover()
            schemas["echo"]["type"] = "changed"
            assert (await client.discover())["echo"]["type"] == "object"
            assert await client.call("echo", {"value": "hello"}) == "hello"
            process = client._process
        assert process.returncode is not None

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["loop", "change"])
def test_invalid_discovery_closes_process(tmp_path, mode):
    async def run():
        async with StdioClient(settings(tmp_path, mode)) as client:
            process = client._process
            if mode == "change":
                await client.discover()
            with pytest.raises(RuntimeError):
                await client.discover()
            assert process.returncode is not None
            with pytest.raises(RuntimeError):
                await client.call("echo", {})

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["slow", "die"])
def test_failed_call_closes_process(tmp_path, mode):
    async def run():
        async with StdioClient(settings(tmp_path, mode, timeout=3)) as client:
            await client.discover()
            process = client._process
            with pytest.raises(TimeoutError if mode == "slow" else RuntimeError):
                await client.call("echo", {"value": "x"})
            assert process.returncode is not None

    asyncio.run(run())


def test_cancel_closes_process(tmp_path):
    async def run():
        async with StdioClient(settings(tmp_path, "slow")) as client:
            await client.discover()
            process = client._process
            task = asyncio.create_task(client.call("echo", {"value": "x"}))
            await asyncio.sleep(0.1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert process.returncode is not None

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["malformed", "duplicate", "large", "notification"])
def test_bad_catalog_fails_closed(tmp_path, mode):
    async def run():
        async with StdioClient(settings(tmp_path, mode, timeout=3)) as client:
            with pytest.raises(RuntimeError):
                await client.discover()

    asyncio.run(run())


def test_valid_pagination(tmp_path):
    async def run():
        async with StdioClient(settings(tmp_path, "pages", timeout=3)) as client:
            assert set(await client.discover()) == {"echo", "other"}

    asyncio.run(run())


def test_schema_change_before_call(tmp_path):
    async def run():
        async with StdioClient(settings(tmp_path, "change", timeout=3)) as client:
            await client.discover()
            with pytest.raises(RuntimeError, match="schemas changed"):
                await client.call("echo", {"value": "x"})

    asyncio.run(run())


def test_environment_allowlist(tmp_path, monkeypatch):
    monkeypatch.setenv("SENTRY_CLIENT_SECRET", "secret")

    async def run():
        config = settings(tmp_path, "env", timeout=3)
        async with StdioClient(config) as client:
            await client.discover()
            assert await client.call("echo", {}) == "absent"
        config.env = ["SENTRY_CLIENT_SECRET"]
        async with StdioClient(config) as client:
            await client.discover()
            assert await client.call("echo", {}) == "secret"

    asyncio.run(run())
