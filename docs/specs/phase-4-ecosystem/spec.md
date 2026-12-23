# Phase 4 — Ecosystem and automation

Proposed v0.6 · Planning · Integration branch `phase/4-ecosystem`

Extend the same runtime contracts to remote repositories, frameworks, MCP resources and recurring assistant workflows.

## Entry criteria

Use [Phase 1](../phase-1-runtime/spec.md) contracts for every integration. Remote identity and resources require [Phase 2](../phase-2-mcp/spec.md). Background actions and writes require [Phase 3](../phase-3-teams/spec.md).

## Parallel work and merge order

Each row owns one worktree, feature branch and PR against the integration branch. Paths are proposed ownership boundaries. Each owner supplies matching tests and examples. Dependencies block merge, while development can use agreed fixtures.

| ID | Branch | Owned scope | Merge after |
|---|---|---|---|
| E1 | `feat/p4-remote-repos` | connectors/remote and snapshots | R4, M3 |
| E2 | `feat/p4-frameworks` | framework adapters and parity tests | R1, R3 |
| E3 | `feat/p4-resources` | mcp/resources | M2, M3 |
| E4 | `feat/p4-personal-tools` | integrations/calendar and messaging | T1, T4 |
| E5 | `feat/p4-schedules` | automation scheduler and job store | T1, T3, T4 |
| E6 | `feat/p4-api` | api routes and webhook intake | M3, T3, T4 |

## Feature specifications

### E1.1 Git snapshots and monorepos

Read immutable Git revisions and named subtrees. Include resolved commit in results.

**Rules** — Resolve moving branches once per run. Apply path restrictions to metadata, search, links and submodules.

**Acceptance** — Advance branch during search. Results remain pinned and sibling packages stay hidden.

### E1.2 GitHub, GitLab and remote workspaces

Implement repository contracts for both providers and a trusted remote workspace adapter.

**Rules** — Scope credentials by owner and repository. Bound pagination and retries. Keep remote writes disabled until provider-specific approval tests pass.

**Acceptance** — Run shared connector suite for each backend including revoked credentials, rate limits, pagination and cross-repository denial.

### E2.1 LangGraph and Claude Agent SDK

Replace graph parity stub with a real multi-step graph. Verify Claude SDK interception before execution.

**Rules** — Track pre-execution enforcement separately from post-execution observation. Avoid executing provider-managed tools twice.

**Acceptance** — For each enforced path prove blocked tool has zero side effects and allowed tool runs once. Verify cancellation and finalization.

### E2.2 CrewAI, AutoGen and OpenAI Agents SDK

Provide optional adapters, minimal examples and a compatibility record for each framework.

**Rules** — Keep each dependency optional. Document supported version, native bypasses and lifecycle limitations.

**Acceptance** — Run registration, allowed call, denial, error, budget and trace parity tests independently for each supported adapter.

### E3.1 MCP resource discovery

List and read authorized resources across upstreams with bounded pagination.

**Rules** — Validate URI scheme, authority and scope on every read. Prevent cross-upstream collisions. Do not fetch arbitrary URLs from content.

**Acceptance** — Hidden URIs fail on direct reads. Test revoked access, duplicate names, oversized content and cursor loops.

### E4.1 Calendar and messaging

Connect an owner account, list events, draft changes and messages, then submit approved actions.

**Rules** — Bind approvals to exact recipients, content, account, timezone and target. Treat incoming messages as untrusted.

**Acceptance** — Use provider fakes. Changing recipient or meeting time invalidates approval. Revoked account cannot read or send.

### E5.1 Scheduled tasks

Persist owner, profile, timezone, schedule, next run and job status. Provide pause, resume, cancel and history.

**Rules** — Reauthorize on each run. Deduplicate by job and scheduled instant. Define DST and missed-run behavior. Leave writes pending without valid approval.

**Acceptance** — Simulate restart, competing workers, repeated local hour and missed schedule. One logical run per due instant. No automatic retry after uncertain writes.

### E6.1 REST API

Expose authenticated run submission, scoped status, cancellation and sanitized history.

**Rules** — Use per-owner rate limits, bounded bodies and idempotency keys. Reject reuse with different payloads. No arbitrary command or plugin loading.

**Acceptance** — Duplicate submission returns same run. Cross-owner lookup and cancellation fail without leaking metadata.

### E6.2 Webhooks

Verify inbound events, map trusted sources to allowed workflows and enqueue durable jobs.

**Rules** — Validate signature and freshness before dispatch. Deduplicate event IDs. Payloads cannot choose arbitrary profiles or destinations.

**Acceptance** — Invalid, stale and replayed events trigger no duplicate work. Acknowledge only after durable acceptance.

## Phase rules

- Each provider ships behind explicit configuration with an independent disable path. Split provider work into separate PRs when independently releasable.
- Use fixture-backed CI. Record live verification separately and label unverified integrations experimental.
- Publish supported operations and known coverage gaps per provider. Keep prompts, credentials and message bodies out of diagnostics.
- Follow [shared execution and review rules](../runtime-integrations.md#execution-rules). Only the orchestrator edits shared exports, packaging, CLI routing, CI and cross-feature fixtures.

## Release checklist

- [ ] Run scheduled read-only repository summary through one framework and deliver to a fake messaging destination after approval.
- [ ] Verify provider outage isolation, duplicate webhook handling, resource scoping and revoked credentials.
- [ ] Verify core wheel without optional integrations and exercise each enabled provider’s rollback path.
- [ ] Independent review complete, required CI green on merged phase head, clean-wheel smoke test passed and rollback verified before promotion to main.
