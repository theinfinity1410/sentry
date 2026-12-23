# Sentry

A Python runtime for governed, traceable tool-calling agents.

[Website](https://sentry-landing-kappa.vercel.app/) | [PyPI](https://pypi.org/project/sentry-labs/) | [Source](https://github.com/theinfinity1410/sentry)

Sentry puts explicit permissions, budgets, approvals, and traces around agent tool calls. Build repository assistants, resume conversations, delegate bounded tasks, and schedule workflows while keeping authority in trusted application code.

The distribution is **sentry-labs**, the Python import is **sentry**, and the command is **sentry-labs**. This project is independent of the Sentry application monitoring platform.

Using a coding agent? Give it [SENTRY.md](https://github.com/theinfinity1410/sentry/blob/main/SENTRY.md)
for instructions to install the package when needed and integrate it into your project.

## What it covers

- **Tool governance:** default-deny tool grants, JSON Schema validation, path scopes, egress rules, call budgets, and recorded decisions through the runtime dispatcher.
- **Traces and replay:** DuckDB event journals, Parquet export, structural checks, and execution replay for explicitly marked deterministic fixtures.
- **Verification and classification:** source-backed numeric checks, configurable coverage and tolerance, and a 14-category failure taxonomy with heuristics and an optional judge.
- **Assistants and teams:** explicit agent profiles, persisted conversations, opt-in scoped memory, bounded delegation, and approval-bound Git patches.
- **Repository access:** local and in-memory repositories, commit-pinned Git snapshots, and opt-in read-only GitHub and GitLab connectors.
- **MCP gateway:** profile-scoped repository and upstream tool reads over stdio or authenticated HTTP, plus exact-URI text resource grants.
- **Workflow building blocks:** durable daily schedules, REST and signed webhook intake, and calendar/messaging interfaces with approval-gated writes.
- **Framework integrations:** a deterministic LangGraph adapter, Claude Agent SDK hooks, and guarded tool bridges for CrewAI, AutoGen, and OpenAI Agents SDK.

Frameworks, MCP hosts, remote providers, and workflow integrations are experimental. See the linked guides below for tested paths and limitations.

## Setup

Requires **Python 3.11+**. Install in a virtual environment:

```bash
python -m pip install sentry-labs
```

Install optional integrations separately as needed:

```bash
python -m pip install "sentry-labs[mcp]"
# Or choose one framework extra in its own environment:
python -m pip install "sentry-labs[langgraph]"
# Other framework extras: claude, crewai, autogen, openai-agents
```

Use separate environments for incompatible extras. The MCP gateway pins its SDK;
CrewAI and OpenAI Agents SDK require different MCP versions, and CrewAI also
conflicts with the benchmark extra. See [framework compatibility](https://github.com/theinfinity1410/sentry/blob/main/docs/framework-adapter-compatibility.md).

For development, clone the repository and install the declared dependencies:

```bash
git clone https://github.com/theinfinity1410/sentry.git
cd sentry
python -m venv .venv
# macOS / Linux: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -e ".[dev,bench]"
```

## Quick start

This offline example gates an echo tool, records a trace, then runs verification
and classification explicitly. It needs no model credentials. A missing source
resolver leaves numeric claims unverified; replace it with a trusted data lookup
for your application.

```python
from pathlib import Path

from sentry.adapters.rawloop import RawLoopAdapter
from sentry.classify import Classifier, InMemoryLabelSink
from sentry.core.trace import TraceWriter
from sentry.policy import Policy, PolicyGate
from sentry.policy.egress import default_egress_rules
from sentry.tools.deterministic import JsonEchoTool
from sentry.verify import NumericVerifier, VerificationChain

policy = Policy(allowed_tools=["json_echo"], egress_rules=default_egress_rules())
gate = PolicyGate(policy)
verifier = NumericVerifier(source_resolver=lambda claim, trace: None)
chain = VerificationChain(verifiers=[verifier])
sink = InMemoryLabelSink()
classifier = Classifier(sink=sink)

trace_path = Path("traces/quickstart.duckdb")
trace_path.parent.mkdir(parents=True, exist_ok=True)
writer = TraceWriter(trace_path)
try:
    adapter = RawLoopAdapter(
        tools={"json_echo": JsonEchoTool()},
        trace_writer=writer,
        task_text="hello-sentry",
    )
    final = adapter.run(task_id="quickstart", hooks=gate)
    print(final.text)
    print("Trace:", final.trace.trace_id)
    checks = chain.run(final.trace, final.text)
    label = classifier.classify(final.trace, verification_incorrect=checks.incorrect)
    print("Verification passed:", checks.passed, "Category:", label.category)
finally:
    writer.close()
```

Verification passes when there are no extracted numeric claims; it does not
establish the truth of arbitrary prose. Verification and classification above
are post-run analysis, separate from the pre-call policy gate.

For governed repository workflows, try these offline examples from a checkout:

```bash
python -m examples.phase1
python -m examples.phase3
# Requires the langgraph extra in this environment:
python -m examples.phase4
```

The examples progress from scoped repository reads to conversations, delegation,
approved patches, and a scheduled repository digest delivered to a fake outbox.

## CLI

```bash
sentry-labs run --db traces/demo.duckdb --text hello-sentry
# Replace TRACE_ID with the ID printed by run:
sentry-labs replay TRACE_ID --db traces/demo.duckdb
sentry-labs metrics serve --port 9090

# After installing the mcp extra, from a checkout:
sentry-labs config check --config examples/runtime_profiles.yaml
sentry-labs mcp --help
sentry-labs session --help
```

`python -m sentry` exposes the same commands. The CLI run demo uses no-op hooks;
use the Python example above to exercise a policy gate. Structural replay checks
recorded argument hashes. `replay --execute` is restricted to traces explicitly
marked as trusted deterministic fixtures; ordinary runtime traces are redacted
and cannot reproduce arbitrary live model runs.

## Guides and examples

- [Runtime and trust boundary](https://github.com/theinfinity1410/sentry/blob/main/docs/specs/phase-1-runtime/quickstart.md)
- [MCP gateway setup and host coverage](https://github.com/theinfinity1410/sentry/blob/main/docs/mcp/hosts.md)
- [MCP resource grants](https://github.com/theinfinity1410/sentry/blob/main/docs/mcp-resources.md)
- [Conversations, memory, teams, and patches example](https://github.com/theinfinity1410/sentry/blob/main/examples/phase3.py)
- [Remote repositories and Git snapshots](https://github.com/theinfinity1410/sentry/blob/main/docs/connectors/remote-snapshots.md)
- [Calendar and messaging interfaces](https://github.com/theinfinity1410/sentry/blob/main/docs/personal-tools.md)
- [Daily scheduling and recovery](https://github.com/theinfinity1410/sentry/blob/main/docs/scheduled-tasks.md)
- [REST and webhook intake](https://github.com/theinfinity1410/sentry/blob/main/docs/api/README.md)
- [Framework adapter compatibility](https://github.com/theinfinity1410/sentry/blob/main/docs/framework-adapter-compatibility.md)

## Boundaries and limitations

Sentry governs calls routed through its dispatcher, gateway, or installed hooks.
In-process Python agents, native host tools, unwrapped framework tools, shell
commands, and provider processes retain their own permissions. It is not an OS
sandbox. Keep profiles, factories, credentials, and upstream configuration under
trusted operator control; model output and repository content cannot grant access.

Calendar and messaging integrations are provider interfaces, not bundled live
accounts. Writes default off and need current authorization plus an exact,
single-use approval. Applications supply providers and worker lifecycles. API
cancellation is cooperative and limited to the same process; scheduler claims
with uncertain effects are not automatically retried.

Framework tests exercise tool and hook paths without authenticated model runs.
MCP host sessions and remote repository providers have not been verified live.
Numeric verification depends on an independent source resolver; fixture and
benchmark results are not guarantees about production behavior.

## Testing

Install `.[dev,bench]` in a checkout, then run the current release CI gate:

```bash
python -m pytest tests/unit tests/integration tests/property -q \
  --deselect=tests/unit/policy/test_loader.py::test_load_policy_from_example \
  --ignore=tests/integration/test_policy_example.py
```

The policy example tests refer to a missing historical fixture. The corrected
README quickstart now runs in the release gate and can also be checked with
`python -m pytest tests/integration/test_readme_quickstart.py -q`.
Historical documentation and tag-based release tests are outside this CI gate.
Optional framework checks run in separate environments; wheel smoke checks cover
Linux and Windows in the runtime compatibility workflow.

## Benchmarking

Install the `bench` extra. Hermetic benchmarks run offline:

```bash
python -m sentry bench --all --seeds 2
python -m sentry report
```

Generated output goes under `bench/results/`. Retained historical reports are
[bench/REPORT.md](https://github.com/theinfinity1410/sentry/blob/main/bench/REPORT.md) and
[bench/eval_classifier.md](https://github.com/theinfinity1410/sentry/blob/main/bench/eval_classifier.md).
These fixture results do not measure the full set of runtime integrations.

Live benchmarks need provider credentials and incur API costs. Inspect a plan first:

```bash
python -m sentry bench-real --tasks-per-domain 1 --seeds 1 --dry-plan
```

## Releases

[CI and PyPI release](https://github.com/theinfinity1410/sentry/blob/main/.github/workflows/publish.yml)
runs the release test gate before building and publishing pushes to `main`
(website-only pushes are excluded). The workflow uses PyPI trusted publishing
through the `pypi` GitHub environment.

`README.md` is also the PyPI project description. A release publishes this text
and the project links declared in `pyproject.toml`. Versions derive from the base
version and Actions run number, for example `0.2.0.post12`; the installed
`sentry.__version__` matches. Reruns skip already uploaded files. When starting a
new release series, update both `pyproject.toml` and `sentry/__init__.py`.

## License

MIT. See [LICENSE](https://github.com/theinfinity1410/sentry/blob/main/LICENSE).
