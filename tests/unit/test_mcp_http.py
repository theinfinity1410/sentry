import asyncio
import time
from types import SimpleNamespace

import pytest

jwt = pytest.importorskip("jwt")
pytest.importorskip("mcp")
from sentry.mcp.http import _HttpApp


def app(monkeypatch):
    monkeypatch.setenv("MCP_TEST_KEY", "a sufficiently long test key for hs256")
    settings = SimpleNamespace(
        key_env="MCP_TEST_KEY",
        issuer="issuer",
        audience="audience",
        scopes=["tools"],
        principals={"alice": ["dev"], "bob": ["dev"]},
        origins=["https://example.test"],
        max_sessions=2,
        session_ttl=60,
    )
    return _HttpApp(SimpleNamespace(http=settings), "dev", None)


def token(**overrides):
    claims = dict(sub="alice", iss="issuer", aud="audience", exp=int(time.time()) + 60, scope="tools")
    claims.update(overrides)
    return jwt.encode(claims, "a sufficiently long test key for hs256", algorithm="HS256")


async def request(application, bearer, origin=None, session=None):
    headers = [(b"authorization", ("Bearer " + bearer).encode())]
    if origin:
        headers.append((b"origin", origin.encode()))
    if session:
        headers.append((b"mcp-session-id", session.encode()))
    scope = dict(
        type="http",
        method="POST",
        path="/mcp",
        query_string=b"",
        scheme="http",
        server=("localhost", 80),
        headers=headers,
    )
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"{}", "more_body": False}

    async def send(message):
        sent.append(message)

    await application(scope, receive, send)
    return sent[0]["status"]


@pytest.mark.asyncio
async def test_authentication_and_origin_fail_closed(monkeypatch):
    application = app(monkeypatch)
    assert await request(application, token(aud="wrong")) == 401
    assert await request(application, token(exp=int(time.time()) - 1)) == 401
    assert await request(application, token(scope="other")) == 401
    assert await request(application, token(), origin="https://evil.test") == 403
    assert await request(application, token(), session="missing") == 404
    monkeypatch.delenv("MCP_TEST_KEY")
    assert await request(application, token()) == 401


@pytest.mark.asyncio
async def test_session_is_bound_to_subject(monkeypatch):
    application = app(monkeypatch)
    application.sessions["known"] = SimpleNamespace(
        subject="alice", expires=time.monotonic() + 60, task=None
    )
    assert await request(application, token(sub="bob"), session="known") == 404
    assert await request(application, token(), session="unknown") == 404
    application.sessions["known"].expires = time.monotonic() - 1
    application.sessions["known"].stop = asyncio.Event()
    assert await request(application, token(), session="known") == 404


@pytest.mark.asyncio
async def test_initialization_must_precede_gateway(monkeypatch):
    application = app(monkeypatch)
    assert await request(application, token()) == 400
    assert not application.sessions


@pytest.mark.asyncio
async def test_schema_change_prevents_dispatch():
    from mcp.types import ListToolsResult, Tool

    from sentry.mcp.http import HttpClient

    class FakeSession:
        schema = {"type": "object"}
        called = False

        async def list_tools(self, cursor=None):
            return ListToolsResult(tools=[Tool(name="echo", inputSchema=self.schema)])

        async def call_tool(self, name, arguments):
            self.called = True
            raise AssertionError("changed schema must not dispatch")

    client = HttpClient(SimpleNamespace(timeout=1))
    client._session = FakeSession()
    snapshot = await client.discover()
    snapshot["echo"]["type"] = "mutated"
    client._session.schema = {"type": "string"}
    with pytest.raises(RuntimeError, match="schemas changed"):
        await client.call("echo", {})
    assert not client._session.called


@pytest.mark.asyncio
async def test_sdk_initialization_and_session_isolation(monkeypatch):
    import contextlib

    import httpx
    from mcp.server.lowlevel import Server

    import sentry.mcp.server as server_module

    @contextlib.asynccontextmanager
    async def fake_gateway(*args):
        yield Server("http-test")

    monkeypatch.setattr(server_module, "gateway", fake_gateway)
    application = app(monkeypatch)
    headers = {"Authorization": "Bearer " + token(), "Accept": "application/json, text/event-stream"}
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application), base_url="http://localhost"
    ) as client:
        response = await client.post("/mcp", headers=headers, json=payload)
        assert response.status_code == 200
        session_id = response.headers["mcp-session-id"]
        assert session_id in application.sessions
        other = dict(
            headers, Authorization="Bearer " + token(sub="bob"), **{"Mcp-Session-Id": session_id}
        )
        assert (await client.post("/mcp", headers=other, json=payload)).status_code == 404
        headers["Mcp-Session-Id"] = session_id
        assert (await client.delete("/mcp", headers=headers)).status_code == 200
    await application.close()


@pytest.mark.asyncio
async def test_network_sdk_client_credentials_and_cancellation(monkeypatch):
    import contextlib
    import socket

    import uvicorn
    from mcp.server.lowlevel import Server
    from mcp.types import TextContent, Tool

    import sentry.mcp.server as server_module
    from sentry.mcp.http import HttpClient

    started = asyncio.Event()
    cancelled = asyncio.Event()
    received = []
    server = Server("http-test")

    @server.list_tools()
    async def tools():
        return [
            Tool(name="echo", inputSchema={"type": "object"}),
            Tool(name="slow", inputSchema={"type": "object"}),
        ]

    @server.call_tool()
    async def call(name, arguments):
        if name == "slow":
            started.set()
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                cancelled.set()
                raise
        return [TextContent(type="text", text="ok")]

    @contextlib.asynccontextmanager
    async def fake_gateway(*args):
        yield server

    monkeypatch.setattr(server_module, "gateway", fake_gateway)
    application = app(monkeypatch)
    upstream_token = token()
    monkeypatch.setenv("MCP_UPSTREAM_TEST_TOKEN", upstream_token)

    async def capture(scope, receive, send):
        if scope["type"] == "http":
            received.extend(v.decode() for k, v in scope["headers"] if k.lower() == b"authorization")
        await application(scope, receive, send)

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    port = sock.getsockname()[1]
    web = uvicorn.Server(uvicorn.Config(capture, lifespan="off", log_level="critical", access_log=False))
    task = asyncio.create_task(web.serve(sockets=[sock]))
    try:
        for _ in range(100):
            if web.started:
                break
            await asyncio.sleep(0.01)
        settings = SimpleNamespace(
            url=f"http://127.0.0.1:{port}/mcp",
            allowed_hosts=["127.0.0.1"],
            token_env="MCP_UPSTREAM_TEST_TOKEN",
            timeout=5,
        )
        async with HttpClient(settings) as upstream:
            assert set(await upstream.discover()) == {"echo", "slow"}
            assert await upstream.call("echo", {}) == "ok"
            pending = asyncio.create_task(upstream.call("slow", {}))
            await asyncio.wait_for(started.wait(), 5)
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
            await asyncio.wait_for(cancelled.wait(), 5)
        assert received and all(value == "Bearer " + upstream_token for value in received)
        assert not application.sessions
    finally:
        web.should_exit = True
        await asyncio.wait_for(task, 10)
        await application.close()
        sock.close()


@pytest.mark.asyncio
async def test_disconnected_initialization_does_not_create_session(monkeypatch):
    application = app(monkeypatch)
    scope = dict(
        type="http",
        method="POST",
        path="/mcp",
        query_string=b"",
        scheme="http",
        server=("localhost", 80),
        headers=[(b"authorization", ("Bearer " + token()).encode())],
    )

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        raise AssertionError("disconnected client must not receive a response")

    await application(scope, receive, send)
    assert not application.sessions


@pytest.mark.asyncio
async def test_blocked_destination_before_credentials(monkeypatch):
    from sentry.mcp.http import HttpClient

    client = HttpClient(
        SimpleNamespace(
            url="http://evil.example/mcp",
            allowed_hosts=["localhost"],
            token_env="MISSING_TEST_TOKEN",
            timeout=1,
        )
    )
    with pytest.raises(ValueError):
        await client.__aenter__()


@pytest.mark.asyncio
@pytest.mark.parametrize("notify", [True, False])
async def test_failed_rediscovery_invalidates_snapshot(notify):
    from mcp import types
    from sentry.mcp.http import HttpClient

    client = HttpClient(SimpleNamespace(timeout=1))
    tool = types.Tool(name="echo", inputSchema={"type": "object"})

    async def list_tools(cursor=None):
        if client._schemas is None:
            return types.ListToolsResult(tools=[tool])
        if notify:
            await client._on_message(types.ServerNotification(types.ToolListChangedNotification()))
            return types.ListToolsResult(tools=[tool])
        return types.ListToolsResult(tools=[tool, tool])

    client._session = SimpleNamespace(list_tools=list_tools)
    await client.discover()
    with pytest.raises(RuntimeError):
        await client.call("echo", {})
    assert client._schemas is None
    with pytest.raises(RuntimeError, match="invalidated"):
        await client.discover()
