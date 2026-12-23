import json
from types import SimpleNamespace

import pytest

pytest.importorskip("mcp")
from mcp import types

from sentry.mcp.server import gateway
from sentry.runtime.config import ProfileSettings, RepositorySettings, RuntimeConfig


class Journal:
    def __init__(self):
        self.decisions = []
        self.calls = []
        self.runs = []

    def start_run(self, context):
        self.runs.append(context)

    def finish_run(self, trace, status):
        self.status = status

    def record_decision(self, trace, call, tool, allowed, reason):
        self.decisions.append((tool, allowed, reason))

    def finish_call(self, trace, call, status, reason):
        self.calls.append((call, status, reason))


@pytest.mark.asyncio
async def test_gateway_filters_and_dispatches_direct_calls(tmp_path):
    (tmp_path / "allowed.txt").write_text("hello")
    config = RuntimeConfig.model_construct(
        version=1,
        source=tmp_path / "config",
        repositories={"app": RepositorySettings(kind="local", root=tmp_path)},
        profiles={"assistant": ProfileSettings(allow=["repo.app.read"], max_calls=3)},
        upstreams={},
    )
    journal = Journal()
    async with gateway(config, "assistant", journal, "session") as server:
        listed = await server.request_handlers[types.ListToolsRequest](types.ListToolsRequest())
        assert [tool.name for tool in listed.root.tools] == ["repo.app.read"]

        async def call(name, arguments):
            request = types.CallToolRequest(
                params=types.CallToolRequestParams(name=name, arguments=arguments)
            )
            return (await server.request_handlers[types.CallToolRequest](request)).root

        ok = await call("repo.app.read", {"path": "allowed.txt"})
        assert not ok.isError
        assert json.loads(ok.content[0].text)["status"] == "ok"
        invalid = await call("repo.app.read", {"path": 123})
        assert invalid.isError and json.loads(invalid.content[0].text)["reason"] == "invalid_arguments"
        denied = await call("repo.app.search", {"query": "hello", "profile": "developer"})
        assert denied.isError and json.loads(denied.content[0].text)["reason"] == "not_allowed"
    assert journal.status == "completed"
    assert len(journal.calls) == 3
    assert journal.runs[0].profile == "assistant"


@pytest.mark.asyncio
async def test_gateway_upstream_classification_and_timeout(tmp_path, monkeypatch):
    import asyncio

    import sentry.mcp.client as client_module

    calls = []

    class Client:
        def __init__(self, settings):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def discover(self):
            return {
                name: {"type": "object", "properties": {}, "additionalProperties": False}
                for name in ("echo", "hidden", "slow")
            }

        async def call(self, name, arguments):
            calls.append(name)
            if name == "slow":
                await asyncio.sleep(1)
            return "untrusted result"

    monkeypatch.setattr(client_module, "StdioClient", Client)
    settings = SimpleNamespace(transport="stdio", read_only=["echo", "slow"], timeout=0.01)
    config = RuntimeConfig.model_construct(
        version=1,
        source=tmp_path / "config",
        repositories={},
        profiles={
            "assistant": ProfileSettings(
                allow=["mcp.fixture.echo", "mcp.fixture.hidden", "mcp.fixture.slow"], max_calls=5
            )
        },
        upstreams={"fixture": settings},
    )
    monkeypatch.setattr(RuntimeConfig, "model_dump_json", lambda self: "{}")
    journal = Journal()
    async with gateway(config, "assistant", journal, "session") as server:
        listed = await server.request_handlers[types.ListToolsRequest](types.ListToolsRequest())
        assert {tool.name for tool in listed.root.tools} == {"mcp.fixture.echo", "mcp.fixture.slow"}

        async def call(name):
            req = types.CallToolRequest(params=types.CallToolRequestParams(name=name, arguments={}))
            return (await server.request_handlers[types.CallToolRequest](req)).root

        assert not (await call("mcp.fixture.echo")).isError
        assert (await call("mcp.fixture.hidden")).isError
        slow = await call("mcp.fixture.slow")
        assert json.loads(slow.content[0].text)["status"] == "timeout"
    assert calls == ["echo", "slow"]


def test_schema_rejects_references_and_drops_annotations():
    from sentry.mcp.server import _safe_schema

    schema = {
        "type": "object",
        "description": "untrusted",
        "properties": {
            "description": {"type": "string", "description": "untrusted"},
            "path": {"type": "string", "examples": ["secret"]},
        },
    }
    safe = _safe_schema(schema)
    assert safe["properties"]["description"] == {"type": "string"}
    assert "description" not in safe
    assert "examples" not in safe["properties"]["path"]
    with pytest.raises(ValueError):
        _safe_schema({"properties": {"path": {"$ref": "https://example.com/schema"}}})


@pytest.mark.asyncio
async def test_sdk_stream_negotiates_pinned_version(tmp_path):
    import asyncio

    import anyio
    from mcp.shared.message import SessionMessage

    from sentry.mcp import PROTOCOL_VERSION

    config = RuntimeConfig.model_construct(
        version=1,
        source=tmp_path / "config",
        repositories={},
        profiles={"assistant": ProfileSettings(allow=[], max_calls=3)},
        upstreams={},
    )
    async with gateway(config, "assistant", Journal(), "session") as server:
        client_send, server_read = anyio.create_memory_object_stream(10)
        server_write, client_read = anyio.create_memory_object_stream(10)
        task = asyncio.create_task(
            server.run(server_read, server_write, server.create_initialization_options())
        )
        request = types.JSONRPCRequest(
            jsonrpc="2.0",
            id=1,
            method="initialize",
            params={
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        )
        await client_send.send(SessionMessage(types.JSONRPCMessage(request)))
        response = await asyncio.wait_for(client_read.receive(), 3)
        assert response.message.root.result["protocolVersion"] == PROTOCOL_VERSION
        await client_send.aclose()
        await asyncio.wait_for(task, 3)


def test_schema_preserves_literal_objects():
    from sentry.mcp.server import _safe_schema

    literal = {"description": "literal", "$ref": "literal", "x-thing": 1}
    assert _safe_schema({"type": "object", "const": literal, "enum": [literal]}) == {
        "type": "object",
        "const": literal,
        "enum": [literal],
    }
    with pytest.raises(ValueError):
        _safe_schema("not a schema")
