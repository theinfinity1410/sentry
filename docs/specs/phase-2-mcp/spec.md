# Phase 2 — MCP and coding agents

Proposed v0.4 · Planning · Integration branch `phase/2-mcp`

Expose governed tools to Claude Code, Codex, Cursor, Gemini CLI and OpenCode through one MCP gateway.

## Entry criteria

[Phase 1](../phase-1-runtime/spec.md) dispatcher, scope checks and storage pass contract tests. Freeze tool name mapping, protocol versions and error mapping.

## Parallel work and merge order

Each row owns one worktree, feature branch and PR against the integration branch. Paths are proposed ownership boundaries. Each owner supplies matching tests and examples. Dependencies block merge, while development can use agreed fixtures.

| ID | Branch | Owned scope | Merge after |
|---|---|---|---|
| M1 | `feat/p2-client` | mcp/client and subprocess lifecycle | Contract freeze |
| M2 | `feat/p2-gateway` | mcp/server and proxy routing | M1 |
| M3 | `feat/p2-http` | mcp/http and authentication | M2 |
| M4 | `feat/p2-hosts` | cli integration modules, host examples and smoke tests | M2 |

## Feature specifications

### M1.1 Upstream client

Connect multiple configured stdio servers. Discover paginated tools, namespace by upstream and retain schema snapshots.

**Rules** — Launch trusted argv without shell expansion. Allowlist environment variables. Reject duplicate names and invalidate changed schemas before reuse.

**Acceptance** — Two upstreams expose the same short name without collision. Malformed pages, cursor loops and changed schemas fail safely.

### M1.2 Process lifecycle

Propagate deadlines and cancellation. Bound response size and clean up subprocesses.

**Rules** — Reserve stdout for protocol messages. Never blindly retry a dispatched request.

**Acceptance** — Kill fixture mid-call, cancel a slow call and close gateway. Verify terminal statuses and no remaining child processes.

### M2.1 Server and proxy

Expose repository and upstream tools through one stdio server. Route every call through the runtime dispatcher.

**Rules** — Bind profile at trusted launch. Filter discovery and enforce again on direct calls. Reject unknown effects unless explicitly classified as read-only by operator.

**Acceptance** — Hidden calls never reach upstream. Allowed echo executes once. Spoofed identity fields cannot change authority.

### M2.2 Protocol and tracing

Map protocol errors, tool errors and policy denials separately. Associate each request with one internal call ID.

**Rules** — Treat upstream descriptions and results as untrusted. Return bounded content. Persist safe summaries only.

**Acceptance** — Exercise invalid arguments, denial and timeout through a real test client. Verify structural replay makes no upstream calls.

### M3.1 Streamable HTTP

Support authenticated remote upstreams and an explicitly enabled HTTP server transport.

**Rules** — Default to stdio. Enforce destination allowlists, TLS for remote endpoints, origin checks and bounded sessions. Reject unsafe redirects.

**Acceptance** — Test local HTTP fixtures for rejected origins, blocked destinations, cancellation, expired sessions and disconnects.

### M3.2 Identity and credentials

Map authenticated principals to permitted profiles. Resolve credentials per upstream from secret references.

**Rules** — Validate issuer, audience, expiry and scopes. Never forward inbound bearer tokens downstream. Fail closed when authentication is unavailable.

**Acceptance** — Expired and wrong-audience tokens fail. Two principals cannot reuse each other’s sessions. No token appears in traces or fixture logs.

### M4.1 Operator CLI

Provide config check, MCP serve with explicit config and profile, and scoped session inspection.

**Rules** — Validation runs offline. Keep diagnostics off protocol stdout. Return nonzero exit codes for invalid configuration.

**Acceptance** — Exercise installed CLI with and without MCP extra. Missing dependency gives actionable install guidance.

### M4.2 Host compatibility

Provide separate setup, verification and removal instructions for Claude Code, Codex, Cursor, Gemini CLI and OpenCode.

**Rules** — Record tested host and SDK versions, supported transports and enforcement coverage. Mark unverified hosts experimental. Native host tools remain outside gateway control.

**Acceptance** — For each claimed host verify discovery, allowed read, blocked operation and matching trace. Record unavailable hosts explicitly.

## Phase rules

- Pin tested SDK and protocol versions in implementation. Advertise only implemented capabilities.
- Use separate databases per independent stdio process or a single writer service. Never assume multiple independent writers can share a local database.
- Keep remote transport disabled until authentication tests pass.
- Follow [shared execution and review rules](../runtime-integrations.md#execution-rules). Only the orchestrator edits shared exports, packaging, CLI routing, CI and cross-feature fixtures.

## Release checklist

- [ ] Repeat Phase 1 demo over stdio with allowed and denied upstream requests.
- [ ] Verify authenticated HTTP isolation and credential redaction.
- [ ] Record five-host compatibility matrix and verify Claude Code and Codex before claiming baseline support.
- [ ] Disable gateway and confirm Python-only workflow still works.
- [ ] Independent review complete, required CI green on merged phase head, clean-wheel smoke test passed and rollback verified before promotion to main.
