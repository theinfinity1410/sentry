"""Profile-bound MCP gateway. The launch arguments, never tool input, set authority."""

from __future__ import annotations

import asyncio
import copy
import json
import re
from contextlib import AsyncExitStack, asynccontextmanager
from hashlib import sha256
from uuid import uuid4

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.shared.message import SessionMessage

from sentry.connectors.registry import RepositoryRegistry
from sentry.mcp import PROTOCOL_VERSION, SDK_VERSION
from sentry.runtime.contracts import RunContext, Tool
from sentry.runtime.dispatcher import Dispatcher


def _safe_schema(value):
    """Sanitize schema annotations without changing validation literals."""
    if not isinstance(value, (dict, bool)):
        raise ValueError("invalid upstream schema")
    if isinstance(value, bool):
        return value
    result = {}
    mappings = {"properties", "patternProperties", "$defs", "definitions", "dependentSchemas"}
    single = {
        "additionalProperties",
        "unevaluatedProperties",
        "propertyNames",
        "items",
        "contains",
        "unevaluatedItems",
        "not",
        "if",
        "then",
        "else",
        "additionalItems",
    }
    arrays = {"allOf", "anyOf", "oneOf", "prefixItems"}
    for key, item in value.items():
        if key in ("$ref", "$dynamicRef", "$recursiveRef"):
            raise ValueError("upstream schema references are unsupported")
        if key in (
            "description",
            "title",
            "examples",
            "example",
            "$comment",
            "default",
        ) or key.startswith("x-"):
            continue
        if key in mappings and isinstance(item, dict):
            result[key] = {name: _safe_schema(schema) for name, schema in item.items()}
        elif key in single and isinstance(item, (dict, bool)):
            result[key] = _safe_schema(item)
        elif key in (arrays | {"items"}) and isinstance(item, list):
            result[key] = [_safe_schema(schema) for schema in item]
        elif key == "dependencies" and isinstance(item, dict):
            result[key] = {
                name: _safe_schema(schema) if isinstance(schema, (dict, bool)) else copy.deepcopy(schema)
                for name, schema in item.items()
            }
        else:
            result[key] = copy.deepcopy(item)
    return result


class _VersionStream:
    """Offer our sole supported version for valid initialization requests."""

    def __init__(self, stream):
        self._stream = stream

    async def __aenter__(self):
        await self._stream.__aenter__()
        return self

    async def __aexit__(self, *args):
        return await self._stream.__aexit__(*args)

    def __aiter__(self):
        return self

    async def __anext__(self):
        message = await self._stream.__anext__()
        if isinstance(message, SessionMessage):
            request = message.message.root
            if isinstance(request, types.JSONRPCRequest) and request.method == "initialize":
                try:
                    types.InitializeRequest.model_validate(request.model_dump(by_alias=True))
                except Exception:
                    return message
                request = request.model_copy(deep=True)
                request.params["protocolVersion"] = PROTOCOL_VERSION
                return SessionMessage(types.JSONRPCMessage(request), message.metadata)
        return message


class _GatewayServer(Server):
    async def run(
        self, read_stream, write_stream, initialization_options, raise_exceptions=False, stateless=False
    ):
        return await super().run(
            _VersionStream(read_stream),
            write_stream,
            initialization_options,
            raise_exceptions,
            stateless,
        )


@asynccontextmanager
async def gateway(config, profile, journal, session_id):
    """Create one run and immutable catalog for an authenticated launch session."""
    grants = config.profiles[profile]
    revision = sha256(config.model_dump_json().encode()).hexdigest()
    trace_id = uuid4()
    context = RunContext(trace_id, trace_id, profile, session_id, str(uuid4()), revision)
    journal.start_run(context)
    dispatcher = None
    status = "failed"
    try:
        async with AsyncExitStack() as stack:
            from sentry.mcp.resources import MAX_BYTES, MAX_RESOURCES, Resources, public_uri

            tools = RepositoryRegistry().tools(config, grants)
            resource_managers = {}
            resource_tools = []
            for upstream, settings in getattr(config, "upstreams", {}).items():
                classified = set(settings.read_only)
                requested = {name for name in classified if f"mcp.{upstream}.{name}" in grants.allow}
                resource_scope = getattr(grants, "resource_uris", {}).get(upstream, [])
                if not requested and not resource_scope:
                    continue
                if getattr(settings, "transport", "stdio") == "http":
                    from sentry.mcp.http import HttpClient

                    client = HttpClient(settings)
                else:
                    from sentry.mcp.client import StdioClient

                    client = StdioClient(settings)
                try:
                    client = await stack.enter_async_context(client)
                except Exception:
                    # An unavailable provider must not hide other providers.
                    continue
                if resource_scope:
                    manager = Resources(client, upstream, resource_scope)
                    resource_managers[upstream] = manager
                    resource_tools.append(Tool(
                        f"resource.{upstream}.read",
                        {"type": "object", "properties": {"uri": {"type": "string"}}, "required": ["uri"], "additionalProperties": False},
                        manager.read, authorize=lambda args, manager=manager: args["uri"] in manager.allowed,
                    ))
                try:
                    discovered = await client.discover() if requested else {}
                except Exception:
                    resource_managers.pop(upstream, None)
                    resource_tools = [tool for tool in resource_tools if tool.id != f"resource.{upstream}.read"]
                    continue
                for name, schema in discovered.items():
                    if name not in requested:
                        continue
                    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
                        raise ValueError("invalid upstream tool name")

                    def bind_call(bound_client, bound_name, timeout):
                        async def invoke(**arguments):
                            return await asyncio.wait_for(
                                bound_client.call(bound_name, arguments), timeout
                            )

                        return invoke

                    if not isinstance(schema, dict) or schema.get("type") != "object":
                        raise ValueError("invalid upstream input schema")
                    tools.append(
                        Tool(
                            f"mcp.{upstream}.{name}",
                            _safe_schema(schema),
                            bind_call(client, name, settings.timeout),
                        )
                    )
            effective_grants = grants.model_copy(update={"allow": [*grants.allow, *(tool.id for tool in resource_tools)]})
            dispatcher = Dispatcher(context, effective_grants, [*tools, *resource_tools], journal)
            server = _GatewayServer("sentry", version=SDK_VERSION)

            @server.list_tools()
            async def list_tools():
                return [
                    types.Tool(
                        name=tool.id,
                        description="Governed read-only tool",
                        inputSchema=dict(tool.schema),
                    )
                    for tool in tools
                    if tool.id in grants.allow and tool.effect == "read"
                ]

            @server.list_resources()
            async def list_resources():
                resources = []
                total = 0
                for upstream, manager in resource_managers.items():
                    try:
                        catalog = await manager.list()
                        candidates = [types.Resource(uri=public_uri(upstream, uri), name=item["name"])
                                      for uri, item in catalog.items()]
                    except Exception:
                        # Do not expose provider errors or suppress healthy providers.
                        continue
                    for resource in candidates:
                        size = len(resource.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8"))
                        if len(resources) >= MAX_RESOURCES or total + size > MAX_BYTES:
                            return resources
                        resources.append(resource)
                        total += size
                return resources

            @server.read_resource()
            async def read_resource(uri):
                requested_uri = str(uri)
                for upstream, manager in resource_managers.items():
                    for original in manager.allowed:
                        if public_uri(upstream, original) == requested_uri:
                            result = await dispatcher.invoke(f"resource.{upstream}.read", {"uri": original})
                            if result.status == "ok" and isinstance(result.content, str):
                                from mcp.server.lowlevel.helper_types import ReadResourceContents
                                return [ReadResourceContents(content=result.content, mime_type="text/plain")]
                            raise ValueError("resource unavailable")
                raise ValueError("resource unavailable")

            async def call_tool(request: types.CallToolRequest):
                result = await dispatcher.invoke(request.params.name, request.params.arguments or {})
                payload = {
                    "status": result.status,
                    "reason": result.reason,
                    "call_id": str(result.call_id),
                }
                if result.status == "ok":
                    payload["content"] = result.content
                text = json.dumps(payload, ensure_ascii=True, allow_nan=False)
                return types.ServerResult(
                    types.CallToolResult(
                        content=[types.TextContent(type="text", text=text)],
                        isError=result.status != "ok",
                    )
                )

            # The SDK decorator logs unknown names verbatim. Direct requests
            # still need a sanitized dispatcher decision, even for hidden tools.
            server.request_handlers[types.CallToolRequest] = call_tool

            yield server
            status = "completed"
    except asyncio.CancelledError:
        status = "cancelled"
        raise
    finally:
        if dispatcher is not None:
            dispatcher.close()
        journal.finish_run(trace_id, status)


async def serve_stdio(config, profile, journal, session_id):
    """Serve MCP over stdio; stdout is reserved for protocol frames."""
    async with gateway(config, profile, journal, session_id) as server:
        async with stdio_server() as (read_stream, write_stream):
            await server.run(read_stream, write_stream, server.create_initialization_options())
