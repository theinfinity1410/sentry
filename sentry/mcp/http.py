"""Authenticated MCP streamable HTTP transport."""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import os
import time
import uuid

import httpx
import jwt
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from sentry.mcp import PROTOCOL_VERSION

_MAX_BYTES = 1024 * 1024
_MAX_TOOLS = 4096


class _BoundedStream(httpx.AsyncByteStream):
    def __init__(self, stream):
        self.stream = stream

    async def __aiter__(self):
        total = 0
        async for chunk in self.stream:
            total += len(chunk)
            if total > _MAX_BYTES:
                raise RuntimeError("upstream response too large")
            yield chunk

    async def aclose(self):
        await self.stream.aclose()


class _Transport(httpx.AsyncBaseTransport):
    def __init__(self):
        self.inner = httpx.AsyncHTTPTransport(retries=0)

    async def handle_async_request(self, request):
        response = await self.inner.handle_async_request(request)
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            await response.aclose()
            raise RuntimeError("compressed upstream response rejected")
        response.stream = _BoundedStream(response.stream)
        return response

    async def aclose(self):
        await self.inner.aclose()


class HttpClient:
    def __init__(self, settings):
        self.settings = settings
        self._stack = None
        self._session = None
        self._schemas = None
        self._call_lock = asyncio.Lock()
        self._invalid = False

    async def _on_message(self, message):
        if isinstance(message, Exception) or (
            isinstance(message, types.ServerNotification)
            and isinstance(message.root, types.ToolListChangedNotification)
        ):
            self._invalid = True
            self._schemas = None

    async def __aenter__(self):
        from sentry.runtime.config import validate_destination

        validate_destination(self.settings.url, self.settings.allowed_hosts)
        token = os.environ.get(self.settings.token_env)
        if not token or "\r" in token or "\n" in token:
            raise RuntimeError("upstream credential unavailable")
        self._stack = contextlib.AsyncExitStack()
        try:
            client = await self._stack.enter_async_context(
                httpx.AsyncClient(
                    headers={"Authorization": "Bearer " + token, "Accept-Encoding": "identity"},
                    follow_redirects=False,
                    timeout=self.settings.timeout,
                    transport=_Transport(),
                    trust_env=False,
                )
            )
            streams = await self._stack.enter_async_context(
                streamable_http_client(self.settings.url, http_client=client)
            )
            self._session = await self._stack.enter_async_context(
                ClientSession(streams[0], streams[1], message_handler=self._on_message)
            )
            async with asyncio.timeout(self.settings.timeout):
                initialized = await self._session.initialize()
                if initialized.protocolVersion != PROTOCOL_VERSION:
                    raise RuntimeError("unsupported upstream protocol version")
            return self
        except BaseException:
            await self._stack.aclose()
            self._stack = None
            raise

    async def __aexit__(self, *args):
        if self._stack:
            await self._stack.aclose()
        self._session = None
        self._stack = None

    async def resource_page(self, cursor):
        async with self._call_lock:
            if self._session is None or self._invalid:
                raise RuntimeError("upstream unavailable")
            async with asyncio.timeout(self.settings.timeout):
                page = await self._session.list_resources(cursor=cursor)
            return page.model_dump(by_alias=True, exclude_none=True, mode="json")

    async def resource_read(self, uri):
        async with self._call_lock:
            if self._session is None or self._invalid:
                raise RuntimeError("upstream unavailable")
            async with asyncio.timeout(self.settings.timeout):
                from pydantic import AnyUrl

                result = await self._session.read_resource(AnyUrl(uri))
            return result.model_dump(by_alias=True, exclude_none=True, mode="json")

    async def discover(self):
        async with self._call_lock:
            return await self._discover()

    async def _discover(self):
        if self._invalid:
            raise RuntimeError("upstream catalog invalidated")
        try:
            return await self._read_catalog()
        except BaseException:
            self._schemas = None
            self._invalid = True
            raise

    async def _read_catalog(self):
        if self._session is None:
            raise RuntimeError("client is not connected")
        found, cursors = {}, set()
        total_bytes = 0
        cursor = None
        async with asyncio.timeout(self.settings.timeout):
            while True:
                page = await self._session.list_tools(cursor=cursor)
                total_bytes += len(page.model_dump_json().encode("utf-8"))
                if total_bytes > _MAX_BYTES or len(cursors) >= 256:
                    raise RuntimeError("upstream catalog too large")
                for tool in page.tools:
                    if not tool.name or tool.name in found or len(found) >= _MAX_TOOLS:
                        raise RuntimeError("invalid upstream tool catalog")
                    if tool.outputSchema is not None:
                        raise RuntimeError("upstream output schemas are unsupported")
                    found[tool.name] = tool.inputSchema
                cursor = page.nextCursor
                if cursor is None:
                    break
                if not cursor or cursor in cursors:
                    raise RuntimeError("invalid upstream cursor")
                cursors.add(cursor)
        if self._invalid or (self._schemas is not None and self._schemas != found):
            raise RuntimeError("upstream tool schemas changed")
        self._schemas = copy.deepcopy(found)
        return copy.deepcopy(found)

    async def call(self, name, arguments):
        async with self._call_lock:
            if self._session is None or self._schemas is None or name not in self._schemas:
                raise RuntimeError("upstream tool is not discovered")
            await self._discover()
            # The pinned SDK has no public handle for request cancellation.
            # Only one request may reserve the next ID on this session.
            request_id = self._session._request_id

            async def dispatch():
                if self._invalid:
                    raise RuntimeError("upstream catalog invalidated")
                return await self._session.call_tool(name, arguments)

            pending = asyncio.create_task(dispatch())
            try:
                async with asyncio.timeout(self.settings.timeout):
                    result = await asyncio.shield(pending)
            except (asyncio.CancelledError, TimeoutError):
                notification = types.ClientNotification(
                    types.CancelledNotification(
                        params=types.CancelledNotificationParams(requestId=request_id)
                    )
                )
                # Keep the SDK response stream alive until cancellation is
                # acknowledged. A silent upstream cannot hold shutdown open.
                try:
                    with contextlib.suppress(Exception):
                        async with asyncio.timeout(1):
                            await self._session.send_notification(notification)
                            await asyncio.shield(pending)
                finally:
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
                raise
        if result.isError:
            raise RuntimeError("upstream tool failed")
        text = "\n".join(item.text for item in result.content if getattr(item, "type", None) == "text")
        if len(text.encode("utf-8")) > _MAX_BYTES:
            raise RuntimeError("upstream response too large")
        return text


class _Session:
    def __init__(self, subject, expires):
        self.subject, self.expires = subject, expires
        self.ready = asyncio.Event()
        self.stop = asyncio.Event()
        self.manager = None
        self.task = None


class _HttpApp:
    def __init__(self, config, profile, journal):
        self.config, self.profile, self.journal = config, profile, journal
        self.settings = config.http
        self.sessions = {}
        self.tasks = set()
        self.lock = asyncio.Lock()

    def authenticate(self, request):
        key = os.environ.get(self.settings.key_env)
        auth = request.headers.get("authorization", "")
        if not key or len(key.encode()) < 32 or not auth.startswith("Bearer "):
            raise ValueError("authentication required")
        claims = jwt.decode(
            auth[7:],
            key,
            algorithms=["HS256"],
            issuer=self.settings.issuer,
            audience=self.settings.audience,
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
        subject = claims.get("sub")
        scope = claims.get("scope", "")
        if not isinstance(subject, str) or not isinstance(scope, str):
            raise ValueError("invalid claims")
        if not set(self.settings.scopes).issubset(scope.split()):
            raise ValueError("insufficient scope")
        if self.profile not in self.settings.principals.get(subject, []):
            raise ValueError("profile not permitted")
        return subject

    async def _run(self, session, session_id):
        from sentry.mcp.server import gateway

        try:
            async with gateway(self.config, self.profile, self.journal, session_id) as server:
                manager = StreamableHTTPSessionManager(server, json_response=True)
                async with manager.run():
                    session.manager = manager
                    session.ready.set()
                    await session.stop.wait()
        except Exception:
            # Never log upstream transport exceptions or bearer headers.
            session.manager = None
        finally:
            session.ready.set()

    async def expire_sessions(self):
        while True:
            await asyncio.sleep(min(1.0, self.settings.session_ttl))
            async with self.lock:
                now = time.monotonic()
                for key, session in list(self.sessions.items()):
                    if session.expires <= now:
                        self.sessions.pop(key, None)
                        session.stop.set()

    async def close(self):
        sessions = list(self.sessions.values())
        self.sessions.clear()
        for session in sessions:
            session.stop.set()
        # DELETE and expiry can remove a session before its journal has flushed.
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return
        request = Request(scope, receive)
        if request.url.path != "/mcp" or request.method not in ("POST", "GET", "DELETE"):
            await PlainTextResponse("Not found", 404)(scope, receive, send)
            return
        origin = request.headers.get("origin")
        if origin is not None and origin not in self.settings.origins:
            await PlainTextResponse("Forbidden", 403)(scope, receive, send)
            return
        try:
            subject = self.authenticate(request)
        except (jwt.PyJWTError, ValueError, TypeError):
            await PlainTextResponse("Unauthorized", 401)(scope, receive, send)
            return
        # Buffer requests with a fixed ceiling before passing them to the SDK.
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > _MAX_BYTES:
                await PlainTextResponse("Request too large", 413)(scope, receive, send)
                return
            if not message.get("more_body", False):
                break
        first = True

        async def replay():
            nonlocal first
            if first:
                first = False
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        sid = request.headers.get("mcp-session-id")
        async with self.lock:
            now = time.monotonic()
            for key, old in list(self.sessions.items()):
                if old.expires <= now or (old.task and old.task.done()):
                    self.sessions.pop(key, None)
                    old.stop.set()
            session = self.sessions.get(sid) if sid else None
            if sid and (session is None or session.subject != subject):
                await PlainTextResponse("Session not found", 404)(scope, replay, send)
                return
            if not sid:
                try:
                    initial = json.loads(body)
                    types.JSONRPCRequest.model_validate(initial)
                    types.InitializeRequest.model_validate(initial)
                except (ValueError, UnicodeDecodeError):
                    await PlainTextResponse("Invalid initialization", 400)(scope, replay, send)
                    return
                if request.method != "POST" or len(self.sessions) >= self.settings.max_sessions:
                    await PlainTextResponse("Session unavailable", 503)(scope, replay, send)
                    return
                session = _Session(subject, now + self.settings.session_ttl)
                # Temporary key reserves capacity until the SDK emits its session id.
                sid = uuid.uuid4().hex
                self.sessions[sid] = session
                session.task = asyncio.create_task(self._run(session, sid))
                self.tasks.add(session.task)
                session.task.add_done_callback(self.tasks.discard)
        await session.ready.wait()
        if session.manager is None:
            self.sessions.pop(sid, None)
            await PlainTextResponse("Service unavailable", 503)(scope, replay, send)
            return
        failed = False
        trace_session = sid

        async def capture(message):
            nonlocal sid, failed
            if message["type"] == "http.response.start":
                failed = message.get("status", 500) >= 400
                if not failed and request.headers.get("mcp-session-id") is None:
                    message.setdefault("headers", []).append(
                        (b"x-sentry-session-id", trace_session.encode())
                    )
                for key, value in message.get("headers", []):
                    if key.lower() == b"mcp-session-id":
                        new_id = value.decode("ascii")
                        async with self.lock:
                            self.sessions.pop(sid, None)
                            self.sessions[new_id] = session
                            sid = new_id
            await send(message)

        try:
            await session.manager.handle_request(scope, replay, capture)
        finally:
            if (
                request.method == "DELETE"
                or (failed and request.headers.get("mcp-session-id") is None)
                or not session.manager._server_instances
            ):
                async with self.lock:
                    self.sessions.pop(sid, None)
                session.stop.set()


async def serve_http(config, profile, journal):
    """Serve only when the HTTP transport was explicitly configured."""
    if config.http is None:
        raise ValueError("HTTP transport is not configured")
    if len(os.environ.get(config.http.key_env, "").encode()) < 32:
        raise RuntimeError("HTTP authentication unavailable")
    import uvicorn

    app = _HttpApp(config, profile, journal)
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=config.http.host,
            port=config.http.port,
            lifespan="off",
            access_log=False,
            log_level="warning",
        )
    )
    expiry_task = asyncio.create_task(app.expire_sessions())
    try:
        await server.serve()
    finally:
        expiry_task.cancel()
        await asyncio.gather(expiry_task, return_exceptions=True)
        await app.close()
