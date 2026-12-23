"""A real authenticated gateway session with an intercepted outbound HTTP endpoint."""

import json
import time
from uuid import UUID

import pytest

pytest.importorskip("mcp")
import httpx
import jwt

from sentry.core.trace import TraceReader, TraceWriter
from sentry.mcp import PROTOCOL_VERSION
from sentry.mcp.http import _HttpApp
from sentry.runtime.config import RuntimeConfig


@pytest.mark.asyncio
async def test_http_chain_uses_only_upstream_credentials(tmp_path, monkeypatch, caplog):
    signing = "a test-only key with at least thirty-two bytes"
    inbound = jwt.encode(
        dict(iss="issuer", aud="gateway", exp=int(time.time()) + 120, sub="alice", scope="tools"),
        signing,
        algorithm="HS256",
    )
    outbound = "private-outbound-sentinel"
    monkeypatch.setenv("SIGNING", signing)
    monkeypatch.setenv("OUTBOUND", outbound)
    config = RuntimeConfig(
        version=1,
        source=tmp_path / "config.yaml",
        profiles={"dev": {"allow": ["mcp.remote.echo"], "max_calls": 2}},
        upstreams={
            "remote": dict(
                transport="http",
                url="https://remote.test/mcp",
                allowed_hosts=["remote.test"],
                token_env="OUTBOUND",
                read_only=["echo"],
            )
        },
        http=dict(
            origins=["https://host.test"],
            issuer="issuer",
            audience="gateway",
            key_env="SIGNING",
            scopes=["tools"],
            principals={"alice": ["dev"]},
        ),
    )
    methods = []

    def remote(request):
        assert request.headers["authorization"] == "Bearer " + outbound
        rpc = json.loads(request.content)
        methods.append(rpc["method"])
        if "id" not in rpc:
            return httpx.Response(202)
        if rpc["method"] == "initialize":
            result = dict(
                protocolVersion=PROTOCOL_VERSION,
                capabilities={"tools": {}},
                serverInfo={"name": "example", "version": "1"},
            )
        elif rpc["method"] == "tools/list":
            result = {"tools": [{"name": "echo", "inputSchema": {"type": "object"}}]}
        else:
            assert rpc["method"] == "tools/call"
            result = {"content": [{"type": "text", "text": "ok"}]}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": rpc["id"], "result": result})

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **kwargs: httpx.MockTransport(remote))
    db = tmp_path / "http.duckdb"
    with TraceWriter(db) as journal:
        app = _HttpApp(config, "dev", journal)
        headers = {
            "Authorization": "Bearer " + inbound,
            "Accept": "application/json, text/event-stream",
            "Origin": "https://host.test",
        }
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost", headers=headers
        ) as client:
            try:
                init = await client.post(
                    "/mcp",
                    json={
                        "jsonrpc": "2.0",
                        "method": "initialize",
                        "id": 1,
                        "params": {
                            "protocolVersion": PROTOCOL_VERSION,
                            "capabilities": {},
                            "clientInfo": {"name": "fixture", "version": "1"},
                        },
                    },
                )
                assert init.status_code == 200
                session = init.headers["x-sentry-session-id"]
                client.headers["mcp-session-id"] = init.headers["mcp-session-id"]
                client.headers["mcp-protocol-version"] = PROTOCOL_VERSION
                await client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})
                reply = await client.post(
                    "/mcp",
                    json={
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {"name": "mcp.remote.echo", "arguments": {}},
                    },
                )
                assert json.loads(reply.json()["result"]["content"][0]["text"])["status"] == "ok"
                assert (await client.delete("/mcp")).status_code == 200
            finally:
                await app.close()
    assert methods.count("tools/call") == 1
    with TraceReader(db) as reader:
        (run,) = reader.list_runs()
        assert run["session_id"] == session and run["status"] == "completed"
        calls = reader.list_calls(UUID(run["trace_id"]))
        assert len(calls) == 1 and calls[0]["status"] == "ok"
        for credential in (inbound, signing, outbound):
            assert credential not in repr((run, calls, caplog.text))
