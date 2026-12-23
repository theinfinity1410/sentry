# Phase 1 — Universal runtime and codebase connectivity

Proposed v0.3 · Planning · Integration branch `phase/1-runtime`

Run two Python agents against multiple repositories with independent permissions, budgets and inspectable traces.

## Entry criteria

Freeze run context, tool and result types, repository protocol and storage compatibility fixtures from the [shared contracts](../runtime-integrations.md#contracts-to-freeze-before-parallel-work). Capture baseline CI results.

## Parallel work and merge order

Each row owns one worktree, feature branch and PR against the integration branch. Paths are proposed ownership boundaries. Each owner supplies matching tests and examples. Dependencies block merge, while development can use agreed fixtures.

| ID | Branch | Owned scope | Merge after |
|---|---|---|---|
| R1 | `feat/p1-enforcement` | policy and existing adapters | Contract freeze |
| R2 | `feat/p1-profiles` | runtime/config and registry | Contract freeze |
| R3 | `feat/p1-dispatch` | runtime/dispatcher and core budget | R1, R2, R5 |
| R4 | `feat/p1-repositories` | connectors and connector fixtures | R3 |
| R5 | `feat/p1-sessions` | core trace storage and replay | Contract freeze |

## Feature specifications

### R1.1 Policy and rewrite correctness

Unify pre-call checks for raw loop, Claude and LangGraph parity adapter.

**Rules** — Validate original and rewritten arguments. Recheck scope and egress. Deny marker-only redaction and missing validators. Invoke exactly the approved values once.

**Acceptance** — A spy sees only safe replacement values. Invalid or denied calls produce zero invocations across all three adapters.

### R1.2 Sensitive data handling

Sanitize events before persistence, including model messages, errors and results.

**Rules** — Use safe summaries by default. Keep deterministic replay fixtures explicitly scoped.

**Acceptance** — Seed nested secrets in allowed and denied requests. Scan database records, exports, logs and exception output for leaks.

### R2.1 Configuration and profiles

Load explicit versioned YAML. Resolve relative roots from config location. Define named profiles, grants, path scopes and limits.

**Rules** — Reject unknown fields, duplicate keys, missing references and unsupported versions before side effects. Never auto-load checkout config.

**Acceptance** — Invalid config starts no plugin or child process. Two profiles sharing a repository retain distinct permissions.

### R2.2 Custom agent SDK

Register trusted Python factories by name. Bind an agent to a profile and expose a scoped tool invocation API.

**Rules** — Separate agent implementation from authority. Reject duplicate IDs. Preserve existing run and register_tool signatures.

**Acceptance** — Run a custom Python agent and existing raw loop without provider credentials. Unknown agent fails before tool access.

### R3.1 Tool dispatch

Route new tools through one async dispatcher with qualified IDs, immutable schemas, deadlines and stable result codes.

**Rules** — Wrap sync tools without nesting event loops. Reject writes in this phase. Record decisions before invocation and terminal status once.

**Acceptance** — Test sync and async tools, cancellation, timeouts, storage failure and exceptions. A failed decision write prevents execution.

### R3.2 Budget enforcement

Reserve attempts atomically against tool and trace limits. Track denials separately.

**Rules** — Sum all tool names for trace limits. Isolate roots. Retain charges after dispatch. Unknown cost cannot satisfy a hard cost ceiling.

**Acceptance** — With one call left, two concurrent tools produce one invocation. A separate run remains unaffected.

### R4.1 Local repositories

Expose bounded list, read and search under named roots. Return relative paths and truncation indicators.

**Rules** — Apply exclusions and profile scope to every result. Reject absolute paths, traversal, symlink and junction escapes. Limit bytes, entries, matches and time.

**Acceptance** — Test two roots, hidden files, root-level secrets, oversized files and link escapes on Linux and Windows. Search reveals no excluded filename or snippet.

### R4.2 Custom connectors

Publish a Python repository protocol and a trusted factory example backed by memory.

**Rules** — Enforce scope at dispatch and connector boundaries. Expose only declared operations.

**Acceptance** — Run the same read-only contract suite against local and fake repositories. Unsupported operations fail closed.

### R5.1 Session and trace storage

Persist session, profile, trace, root, parent, task identifier, policy revision, status and timestamps in additive metadata tables.

**Rules** — Session IDs grant no access. Use one writer per database. Mark unfinished runs interrupted on restart.

**Acceptance** — Reopen legacy and new databases. Verify independent histories and ordered decisions after restart.

### R5.2 Replay safety

Support structural replay of sanitized runs. Mark omitted payloads explicitly.

**Rules** — Execute only deterministic registered fixtures. Never reconstruct live side effects.

**Acceptance** — Replay a denied and interrupted run with zero external calls. Existing deterministic fixtures still pass.

## Phase rules

- One trusted local operator. In-process plugins have OS privileges. Document this boundary.
- Keep existing CLI demo and adapter entry points working. No MCP dependency in base install.
- Follow [shared execution and review rules](../runtime-integrations.md#execution-rules). Only the orchestrator edits shared exports, packaging, CLI routing, CI and cross-feature fixtures.

## Release checklist

- [ ] Run developer search and assistant notes read. Deny assistant source read and search before filesystem access.
- [ ] Publish runnable Python example with two repositories, separate profiles and custom connector.
- [ ] Verify old traces remain readable after disabling new runtime.
- [ ] Independent review complete, required CI green on merged phase head, clean-wheel smoke test passed and rollback verified before promotion to main.
