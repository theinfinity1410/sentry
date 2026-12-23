# Sentry runtime integrations

Shared engineering contracts · 2026-12-23 · Proposed

## Phase specifications

The linked specs define scope, merge dependencies and acceptance criteria. Each phase is a release target. These specs replace the original A–H sequence.

1. [Universal runtime and codebases](phase-1-runtime/spec.md)
2. [MCP and coding agents](phase-2-mcp/spec.md)
3. [Personal assistants, teams and approvals](phase-3-teams/spec.md)
4. [Ecosystem and automation](phase-4-ecosystem/spec.md)

## Execution rules

- Orchestrator freezes contracts, fixtures and shared file ownership on the phase branch before parallel work. Start each feature branch in an isolated worktree from that baseline. Use the IDs in each spec to identify dependencies.
- Each feature PR targets its phase branch. Include acceptance test evidence, compatibility impact, limitations and rollback instructions. Coordinate changes to shared contracts before editing. Rebase dependent work on merged prerequisites and rerun tests.
- An independent reviewer checks behavior, authority boundaries, error paths and tests. Only the orchestrator merges after findings are resolved and required checks pass. Resolve conflicts on the feature branch and review the resulting diff again.
- Run unit, integration, property, security regression and package smoke tests on the combined phase head. Verify the phase checklist and open a separate promotion PR to main. Main publishes automatically. Never merge feature branches directly to main.
- Phase 2 and 3 can develop concurrently after Phase 1 contracts stabilize. Reconcile both against current main before promotion. Track experimental integrations separately from verified support.

## Shipping decision

Ship one local workflow first. A developer and a personal assistant use different permissions against the same checkout. Either can run through Python or an MCP host. Sentry records which profile requested each operation and why it ran or failed. Add delegation after independent runs work.

Assume one trusted operator, one local runtime process and one writer per database. Operator controls configuration, plugin code and upstream commands. Repository contents, model output and upstream results are untrusted. Never auto-load configuration or executable plugins from the target checkout. In-process Python is trusted code with OS privileges. Sentry governs calls routed through its dispatcher. It cannot sandbox native host tools, arbitrary Python or upstream processes.

## Phase 2 end-to-end demo

1. Install the wheel with the optional MCP extra. Load an explicit config outside a temporary repository. No model key or network required.
2. Developer searches source. Assistant reads an allowed notes file, then attempts the same source search and a direct source read. Deny both before filesystem access. Both profiles deny writes.
3. Repeat through an MCP test client. List only permitted tools. A direct call to a hidden tool still fails. Forward one allowed call to a fixture upstream and prove a denied call never arrives.
4. Restart. Inspect both runs by profile and session, including the denial reason. Structural replay makes zero external calls. A seeded secret appears nowhere in persisted events, metadata, logs or exports.

### Proposed config

Resolve paths relative to the explicit config. Validate with strict, versioned Pydantic models. Reject unknown keys, duplicate YAML keys, duplicate tool IDs, missing references and unsupported versions before starting subprocesses. Register Python factories explicitly in application code.

```yaml
version: 1
repositories:
  app:
    kind: local
    root: ../checkout
    exclude: [".git/**", "**/.env*", "**/*.pem"]
upstreams:
  fixture:
    transport: stdio
    argv: ["python", "-m", "example_fixture"]
profiles:
  developer:
    allow: [repo.app.search, repo.app.read, mcp.fixture.echo]
    max_calls: 20
  assistant:
    allow: [repo.app.read]
    read_paths:
      app: ["notes/**"]
    max_calls: 5
```

For Phase 1 omit upstreams and the echo grant. The Phase 2 example fixture ships with integration tests. Empty allowlist denies all. Repository exclusions always win. Missing path restrictions allow all non-excluded paths for granted operations. Profiles define authority separately from model or framework selection. Bind one profile per stdio process from trusted launch arguments. Ignore identity claims inside tool arguments.

## Contracts to freeze before parallel work

| Contract | Decision |
|---|---|
| Run context | Runtime assigns trace ID per run. Persist root and optional parent trace IDs, profile, session, task ID, policy revision, status and timestamps. Session groups runs without granting access or sharing memory. |
| Tool | Stable qualified ID, input schema, effect (read or write), async invoke. Wrap existing synchronous callables. Reject naming collisions. Bind an immutable tool catalog per run. |
| Repository | Python protocol for bounded list, read and search at a logical root. Register custom factories by name. Optional diff and patch capabilities come separately. Return normalized relative paths and revision where available. |
| Dispatcher | One async invocation path for new integrations. Share decision and accounting logic with existing synchronous adapters. Keep existing run and register_tool signatures. Never nest event loops or count a call twice. |
| Result | Call ID, status, bounded content, stable reason code and retryability. Distinguish denial, invalid input, timeout, cancellation, upstream failure and unknown write outcome. Map to each transport at its boundary. |
| Storage | Add run metadata and call decision tables keyed by trace ID and call ID alongside existing events. Preserve old event payloads. Use legacy reader fallback when tables or rows are absent. Persist safe summaries by default. |

### Execution invariants

1. Resolve profile and tool from trusted context. Validate schema and resource scope. Fail closed on validator failure. Apply egress rules before recording arguments. Existing rewrite marker retains sensitive values. Deny unsafe rewrites until actual replacement and revalidation work.
2. Freeze effective arguments. Validate again after any rewrite. Execute exactly those arguments. Persist only sanitized summaries, never raw inputs, exception strings, task text or outputs by default for new integrations. Apply the same protection to model events and exports. Structural replay must identify unavailable payloads explicitly.
3. Reject writes until approval support ships. Then bind single-use approval to profile, tool, target revision, effective argument digest, policy revision and expiry. Recheck before execution. Reject stale or missing approval. No unattended fallback.
4. Reserve one call atomically against per-tool, run and root limits before invocation. Count dispatched attempts including failures. Track rejected attempts separately. Isolate unrelated roots. Timeouts and cancellations retain consumed calls. Token and cost reporting require real usage data. Unknown usage stays unknown. Hard cost ceilings require a reliable upper bound or denial.
5. Record sanitized decision before dispatch. Storage failure prevents execution. Record terminal outcome once and close run on every exit path. On restart mark unfinished work interrupted. Never automatically retry an uncertain write. Keep execute replay restricted to explicitly deterministic fixtures.

## Release controls

Current main pushes publish PyPI post-releases. Keep partial features private and disabled until their gates pass. Run new tests in the existing unit, integration and property suites. Add Windows connector CI and clean-wheel smoke tests. No paid provider calls in ordinary CI. On regression disable new entry points and retain additive metadata. Never roll back to an unsafe dispatch path.

Protocol references for implementation and compatibility testing are the [MCP transport specification](https://modelcontextprotocol.io/specification/latest/basic/transports) and [tools specification](https://modelcontextprotocol.io/specification/latest/server/tools). Pin tested protocol and SDK versions in the implementation PR.
