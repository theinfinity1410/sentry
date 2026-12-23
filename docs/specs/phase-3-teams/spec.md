# Phase 3 — Personal assistants, teams and approvals

Proposed v0.5 · Planning · Integration branch `phase/3-teams`

Resume a private assistant conversation, delegate bounded tasks and approve a reviewed code change.

## Entry criteria

Build on [Phase 1](../phase-1-runtime/spec.md). Freeze owner identity, delegation envelope, approval request and patch digest formats. Phase 2 is needed only for MCP exposure.

## Parallel work and merge order

Each row owns one worktree, feature branch and PR against the integration branch. Paths are proposed ownership boundaries. Each owner supplies matching tests and examples. Dependencies block merge, while development can use agreed fixtures.

| ID | Branch | Owned scope | Merge after |
|---|---|---|---|
| T1 | `feat/p3-assistants` | assistants/profiles and conversations | Contract freeze |
| T2 | `feat/p3-memory` | assistants/memory | T1 |
| T3 | `feat/p3-delegation` | runtime/teams and scheduling | Contract freeze |
| T4 | `feat/p3-approvals` | approvals and CLI prompt module | Contract freeze |
| T5 | `feat/p3-patches` | connectors/git and guarded patch tools | T4 |

## Feature specifications

### T1.1 Assistant profiles

Bind instructions, agent, tools and memory settings to owner-scoped profiles.

**Rules** — Resolve identity from trusted application context. Instructions and conversation text cannot expand grants.

**Acceptance** — Two owners can use the same profile name without reading each other’s sessions.

### T1.2 Conversation resume

Persist ordered turns in a separate opt-in conversation store. Resume by owner, profile and session.

**Rules** — Recheck current policy on resume. Never replay prior tool actions. Bound restored context.

**Acceptance** — Restart after an interrupted turn. Resume once with narrower permissions and prove no action is repeated.

### T2.1 Long-term memory

Support opt-in save, retrieve, inspect, delete and retention settings per owner and assistant.

**Rules** — Keep memory separate from traces. Enforce expiry during reads and purge derived indexes. Never treat recalled text as authorization.

**Acceptance** — Disabled memory writes nothing. Deleted or expired entries cannot be recovered through search or resume. Test with a controlled clock.

### T3.1 Sequential delegation

Run ordered tasks with explicit dependencies, typed handoff results and child traces.

**Rules** — Intersect all ancestor grants and resource scopes. Bound depth and reject cycles. Children inherit earliest deadline.

**Acceptance** — A less restricted child cannot read a path denied to its parent. Verify lineage and dependent task skipping on failure.

### T3.2 Parallel execution

Provide bounded fan-out, concurrency limits, cancellation propagation and explicit fail-fast or collect-results modes.

**Rules** — Reserve budgets against every ancestor atomically. Never reset root limits on retry. Preserve completed siblings and report partial outcomes.

**Acceptance** — Race siblings for final call. Cancel parent mid-run. Confirm no new work starts, dispatched calls stay charged and all traces close.

### T4.1 Human approval

Offer trusted programmatic callback and CLI prompt showing action, target, diff and expiry.

**Rules** — Default deny on missing approver, timeout or noninteractive input. Bind single-use decision to actor, profile, tool, effective arguments, target revision and policy revision.

**Acceptance** — Test rejected, expired, replayed and concurrently consumed approvals. Changed arguments or authority require fresh approval.

### T5.1 Git inspection and writes

Generate a bounded diff against an identified checkout revision. Apply only reviewed hunks to authorized paths.

**Rules** — Recheck worktree contents, links, permissions and approval at commit time. Protect unrelated edits. Reject unsupported binary changes and arbitrary shell execution.

**Acceptance** — Test dirty checkout, changed file after preview, path escape and valid approved patch. Verify unrelated files remain unchanged.

### T5.2 Write recovery

Record approval reference, safe change summary and terminal outcome. Provide reconciliation instructions for interrupted writes.

**Rules** — Use a repository lock and preflight all targets. Mark uncertain outcomes explicitly. Never silently retry writes.

**Acceptance** — Interrupt a multi-file operation. Verify affected paths are reported safely and resume cannot duplicate the write.

## Phase rules

- Memory and writes default off. Approval can satisfy a required confirmation only within existing policy grants.
- Expose writes through MCP only after the same approval and identity tests pass through that transport.
- Keep sessions, memory and trace retention independently configurable.
- Follow [shared execution and review rules](../runtime-integrations.md#execution-rules). Only the orchestrator edits shared exports, packaging, CLI routing, CI and cross-feature fixtures.

## Release checklist

- [ ] Resume assistant, delegate search and review concurrently, approve one patch and inspect the full trace tree.
- [ ] Demonstrate cross-owner isolation, shared budget exhaustion and stale approval rejection.
- [ ] Disable writes, memory and delegation independently while preserving read-only operation.
- [ ] Independent review complete, required CI green on merged phase head, clean-wheel smoke test passed and rollback verified before promotion to main.
