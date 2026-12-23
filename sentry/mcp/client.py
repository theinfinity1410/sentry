"""Bounded MCP stdio client for trusted, explicitly configured upstreams."""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

from sentry.mcp import PROTOCOL_VERSION

_MAX_MESSAGE = 1024 * 1024
_MAX_TOOLS = 4096
_MAX_PAGES = 256


class StdioClient:
    """One subprocess and one serialized JSON-RPC stream per upstream."""

    def __init__(self, settings: Any):
        self.settings = settings
        self._process: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self._catalog_lock = asyncio.Lock()
        self._id = 0
        self._schemas: dict[str, dict] | None = None
        self._invalid = False

    async def __aenter__(self) -> "StdioClient":
        env = {key: os.environ[key] for key in self.settings.env if key in os.environ}
        try:
            self._process = await asyncio.create_subprocess_exec(
                *self.settings.argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=env,
                limit=_MAX_MESSAGE + 1,
            )
            result = await self._request(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "sentry", "version": "0.4"},
                },
            )
            if not isinstance(result, dict) or result.get("protocolVersion") != PROTOCOL_VERSION:
                raise RuntimeError("unsupported upstream protocol version")
            await self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            return self
        except BaseException:
            await self._close()
            raise

    async def __aexit__(self, *exc: object) -> None:
        await self._close()

    async def _close(self) -> None:
        process, self._process = self._process, None
        self._invalid = True
        if process is None:
            return
        if process.stdin:
            process.stdin.close()
        if process.returncode is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(process.wait(), 1)
            except TimeoutError:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.wait()
        else:
            await process.wait()

    async def _send(self, message: dict) -> None:
        if self._process is None or self._process.stdin is None:
            raise RuntimeError("upstream is closed")
        try:
            encoded = (
                json.dumps(message, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode(
                    "utf-8"
                )
                + b"\n"
            )
            if len(encoded) > _MAX_MESSAGE:
                raise RuntimeError("upstream request too large")
            self._process.stdin.write(encoded)
            await self._process.stdin.drain()
        except (OSError, ValueError, TypeError) as exc:
            raise RuntimeError("cannot send upstream request") from exc

    async def _request(self, method: str, params: dict) -> Any:
        async with self._lock:
            if self._invalid or self._process is None or self._process.stdout is None:
                raise RuntimeError("upstream is closed")
            self._id += 1
            request_id = self._id
            try:
                async with asyncio.timeout(self.settings.timeout):
                    await self._send(
                        {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
                    )
                    while True:
                        try:
                            line = await self._process.stdout.readline()
                        except (ValueError, asyncio.LimitOverrunError) as exc:
                            raise RuntimeError("upstream response too large") from exc
                        if not line:
                            raise RuntimeError("upstream disconnected")
                        if len(line) > _MAX_MESSAGE or not line.endswith(b"\n"):
                            raise RuntimeError("invalid upstream response size")
                        try:
                            message = json.loads(line)
                        except (ValueError, UnicodeDecodeError) as exc:
                            raise RuntimeError("malformed upstream response") from exc
                        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
                            raise RuntimeError("malformed upstream response")
                        if "id" not in message and isinstance(message.get("method"), str):
                            if message["method"] == "notifications/tools/list_changed":
                                raise RuntimeError("upstream tool catalog changed")
                            continue
                        if type(message.get("id")) is not int or message["id"] != request_id:
                            raise RuntimeError("unexpected upstream response")
                        if ("result" in message) == ("error" in message):
                            raise RuntimeError("malformed upstream response")
                        if "error" in message:
                            raise RuntimeError("upstream protocol error")
                        return message["result"]
            except BaseException:
                await self._close()
                raise

    async def resource_page(self, cursor):
        return await self._request("resources/list", {"cursor": cursor} if cursor is not None else {})

    async def resource_read(self, uri):
        return await self._request("resources/read", {"uri": uri})

    async def discover(self) -> dict[str, dict]:
        async with self._catalog_lock:
            return await self._discover()

    async def _discover(self) -> dict[str, dict]:
        schemas: dict[str, dict] = {}
        seen: set[str] = set()
        cursor: str | None = None
        catalog_bytes = 0
        try:
            for _ in range(_MAX_PAGES):
                page = await self._request(
                    "tools/list", {"cursor": cursor} if cursor is not None else {}
                )
                if not isinstance(page, dict) or not isinstance(page.get("tools"), list):
                    raise RuntimeError("malformed tool page")
                for tool in page["tools"]:
                    if (
                        not isinstance(tool, dict)
                        or not isinstance(tool.get("name"), str)
                        or not tool["name"]
                        or not isinstance(tool.get("inputSchema"), dict)
                    ):
                        raise RuntimeError("malformed tool definition")
                    catalog_bytes += len(json.dumps(tool, ensure_ascii=False).encode("utf-8"))
                    if catalog_bytes > _MAX_MESSAGE:
                        raise RuntimeError("upstream tool catalog too large")
                    name = tool["name"]
                    if name in schemas or len(schemas) >= _MAX_TOOLS:
                        raise RuntimeError("duplicate or too many upstream tools")
                    schemas[name] = tool["inputSchema"]
                cursor = page.get("nextCursor")
                if cursor is None:
                    break
                if not isinstance(cursor, str) or not cursor or cursor in seen:
                    raise RuntimeError("invalid upstream cursor")
                seen.add(cursor)
            else:
                raise RuntimeError("too many upstream tool pages")
            if self._schemas is not None and schemas != self._schemas:
                raise RuntimeError("upstream tool schemas changed")
            # JSON round-trip prevents callers from modifying our snapshot.
            self._schemas = json.loads(json.dumps(schemas))
            return json.loads(json.dumps(schemas))
        except BaseException:
            self._schemas = None
            await self._close()
            raise

    async def call(self, name: str, arguments: dict) -> str:
        async with self._catalog_lock:
            return await self._call(name, arguments)

    async def _call(self, name: str, arguments: dict) -> str:
        if self._schemas is None or name not in self._schemas:
            raise RuntimeError("upstream tool is not discovered")
        await self._discover()
        result = await self._request("tools/call", {"name": name, "arguments": arguments})
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("content"), list)
            or not isinstance(result.get("isError", False), bool)
        ):
            raise RuntimeError("malformed upstream tool result")
        if result.get("isError", False):
            raise RuntimeError("upstream tool failed")
        texts = []
        for item in result["content"]:
            if (
                not isinstance(item, dict)
                or item.get("type") != "text"
                or not isinstance(item.get("text"), str)
            ):
                raise RuntimeError("unsupported upstream tool content")
            texts.append(item["text"])
        text = "\n".join(texts)
        if len(text.encode("utf-8")) > _MAX_MESSAGE:
            raise RuntimeError("upstream tool result too large")
        return text
