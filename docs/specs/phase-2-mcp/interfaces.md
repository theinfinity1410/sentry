# Phase 2 interfaces

The gateway uses `mcp==1.26.0` with protocol `2025-11-25`. See the [operator guide](../../mcp/hosts.md) for configuration, host limitations and rollback.

## Discovery and dispatch

- Both `StdioClient` and `HttpClient` are async context managers. `discover()` maps short names to input schemas. `call(name, arguments)` returns bounded untrusted text. Discovery repeats before invocation to detect schema drift.
- `gateway(config, profile, journal, session_id)` binds one runtime root to a trusted profile. The tool catalog combines `repo.<repository>.<operation>` with explicitly classified and granted `mcp.<upstream>.<name>` tools.
- The SDK handles JSON-RPC errors. Tool responses contain JSON text with `call_id`, `status` and `reason`. Only successful calls include `content`. Other outcomes set `isError`. Trace summaries omit payloads. Structural replay reports omitted calls without executing tools.

## Session ownership

A stdio launch owns its journal and one session. The HTTP listener owns one journal for multiple principal-bound sessions. Use the initialization response header `X-Sentry-Session-Id` for trace inspection and the separate `Mcp-Session-Id` header for subsequent protocol requests. HTTP access requires an explicit launch flag and independently configured authentication. Never share a journal across independent gateway processes.

## Verification

Run `python -m pytest tests/unit tests/integration tests/property -k mcp` with the dev and MCP extras. The [offline demo](../../../examples/mcp/demo.py) drives the installed gateway via the SDK. The wheel smoke test also checks the base installation and missing-extra diagnostic.
