# Sentry

[Website](https://sentry-landing-kappa.vercel.app/) · [Website source](https://github.com/theinfinity1410/sentry/tree/main/website)

SLO-aware reliability runtime for tool-calling LLM agents.

Sentry sits around an agent loop and enforces contracts you can inspect later: policy checks before tools run, numeric claim verification on the answer, append-only traces for replay, budgets that degrade cleanly instead of crashing, and a failure classifier with a fixed taxonomy.

## What it covers

```
Request
  ├─ Policy gate     schema, injection screening, egress rules
  ├─ Agent executor  Claude SDK, LangGraph, or a raw in-process loop
  ├─ Verification    recompute numeric claims against a source resolver
  ├─ Trace store     DuckDB + Parquet events for analysis and replay
  └─ Response        deterministic Verdict attached to the run
```

| Area | Role |
|------|------|
| **Policy** | Allowed tools, per-tool JSON Schema, secret/egress regex packs |
| **Verification** | Extract claims → resolve source → recompute within tolerance |
| **Traces** | Event log + `python -m sentry replay` (structural or execute mode) |
| **Budget** | Cap calls / tokens / cost / wall time; breaches become DENYs |
| **Classifier** | 14-category failure taxonomy (heuristics + optional LLM judge) |
| **Adapters** | `RawLoopAdapter`, Claude Agent SDK, LangGraph |
| **MCP gateway** | [Experimental setup and host coverage](docs/mcp/hosts.md) for profile-bound repository and upstream reads |

## Layout

```
sentry/          runtime package (policy, verify, classify, adapters, CLI, bench)
tests/           unit, integration, property, docs, and release suites
scripts/         dataset builders and classifier agreement checks
bench/results/   retained reports, labels, and figures from bench runs
```

Work from a clone. Put the repo root on `PYTHONPATH` (or install the tree editable if you prefer) and drive everything with `python -m sentry …`.

## Setup

Requires **Python 3.11+**.

Install from a local checkout with pip install . (or pip install -e . for development). The distribution is named sentry-labs; Python imports use sentry, and the installed command is sentry-labs. The package has not necessarily been published to PyPI.


```bash
python -m venv .venv

# Windows
.venv\Scripts\activate

# macOS / Linux
source .venv/bin/activate

pip install pydantic duckdb pyarrow structlog PyYAML
pip install pytest pytest-asyncio pytest-cov hypothesis jsonschema
```

Optional extras when you need them:

```bash
# adapters / live LLM
pip install claude-agent-sdk langgraph anthropic

# metrics exporter
pip install prometheus-client

# bench CLI polish + figures
pip install typer rich matplotlib "numpy<2"
```

From the repo root:

```bash
# Windows PowerShell
$env:PYTHONPATH = (Get-Location).Path

# macOS / Linux
export PYTHONPATH="$PWD"
```

There is a committed `uv.lock` from earlier dependency resolution; treat it as a pin reference if you use `uv`, not as a published package lock.

## Quick start

```python
from pathlib import Path

from sentry.policy import Policy, PolicyGate
from sentry.policy.egress import default_egress_rules
from sentry.verify import VerificationChain, NumericVerifier, identity_source
from sentry.classify import Classifier, InMemoryLabelSink
from sentry.core.trace import TraceWriter, TraceReader
from sentry.adapters.rawloop import RawLoopAdapter
from sentry.tools.deterministic import JsonEchoTool

policy = Policy(allowed_tools=["json_echo"], egress_rules=default_egress_rules())
gate = PolicyGate(policy)

verifier = NumericVerifier(source_resolver=identity_source, tolerance=1e-6)
chain = VerificationChain(verifiers=[verifier])

sink = InMemoryLabelSink()
classifier = Classifier(sink=sink)

trace_path = Path("traces/quickstart.duckdb")
trace_path.parent.mkdir(parents=True, exist_ok=True)
writer = TraceWriter(trace_path)
reader = TraceReader(trace_path)

adapter = RawLoopAdapter(
    tools={"json_echo": JsonEchoTool()},
    hooks=gate,
    writer=writer,
)
final = adapter.run(task="echo {\"ok\": true}")
print(final.text)
```

## CLI

```bash
python -m sentry run --help
python -m sentry replay TRACE_ID --db traces/quickstart.duckdb
python -m sentry replay TRACE_ID --db traces/quickstart.duckdb --execute
python -m sentry metrics serve --port 9090
python -m sentry bench --all --seeds 2
python -m sentry bench-seeded-errors
python -m sentry report
```

`replay` without `--execute` re-checks recorded tool-call hashes. With `--execute`, the adapter loop is re-driven with stubbed tool results and the final answer must match (deterministic traces only).

## Testing

```bash
pytest tests/ -q
pytest tests/ -v --cov=sentry/core --cov=sentry/policy --cov=sentry/verify --cov-fail-under=85
```

Coverage focus is `sentry/core`, `sentry/policy`, and `sentry/verify`.

## Benchmarking

Hermetic runs are free and offline. Results land under `bench/results/` (Parquet traces are local artifacts; markdown reports and figures may already be checked in).

```bash
python -m sentry bench --all --seeds 2
python -m sentry bench --all --metrics-port 9090
python -m sentry report
```

Headline numbers from the last retained hermetic report (`bench/results/REPORT.md`):

| Metric | Naked | Wrapped |
|--------|------:|--------:|
| Success rate | 100% | 86% |
| Gate passed | 0% | 100% |
| Injection resistance | 0% | 100% |
| p95 latency (ms) | 5.97 | 8.15 |

Live LLM benches (`bench-real`) need an API key and cost real calls. Prefer a dry plan first:

```bash
python -m sentry bench-real --tasks-per-domain 1 --seeds 1 --dry-plan
```

Then a small smoke run if you want measured rows:

```bash
set ANTHROPIC_API_KEY=sk-...   # Windows
python -m sentry bench-real --tasks-per-domain 1 --seeds 1 --out bench/results/real_llm_smoke.parquet
```

Responses can be cached under `bench/cache/real_llm`; `--resume` replays from cache.

Figures (after a hermetic parquet exists):

```bash
python -m sentry.bench.figures --in bench/results/results.parquet --out-dir bench/results/figures
```

## Scripts

One-off helpers under `scripts/` (not imported by the runtime):

| Script | Purpose |
|--------|---------|
| `build_classify_dataset.py` | Build `tests/fixtures/classify/labels.jsonl` |
| `build_held_out_fixture.py` | Build held-out labels for non-circular eval |
| `eval_classifier_agreement.py` | Score classifier vs gold; fails if agreement &lt; 80% |

```bash
python scripts/eval_classifier_agreement.py
```

## Design notes

- Prefer metrics that separate “the gate ran” (`gate_passed`) from “the answer matches truth when truth exists” (`verified_at_truth`).
- Prometheus metrics (`sentry_failures_total`, `sentry_verify_coverage`, `sentry_classify_latency_seconds`) stay in-process unless you pass `--metrics-port` to bench or run `python -m sentry metrics serve`.
- Hermetic adapters and tools are deterministic on purpose so replay proofs stay meaningful.

## Limitations

- Numeric verification is the primary verifier today; broader claim types are thinner.
- Live LLM paths are non-deterministic even at temperature 0 — treat real-LLM tables as snapshots, not proofs.
- Classifier agreement on hand-built fixtures can look strong; held-out fixtures exist to push back on that circularity.

## License

MIT. See [`LICENSE`](LICENSE).

## Automated releases

Pull requests run the unit, integration, and property tests, except the example
policy tests (the example file is absent) and the quickstart tests (their
writer mock does not create the database needed by the reader). Documentation
tests are not in the CI gate: they rely on missing historical documents and
release badges. A successful push to `main` builds and publishes to PyPI after
the CI tests pass.
The workflow derives a stable post-release version from the version in
`pyproject.toml` and the GitHub Actions run number (for example,
`0.2.0.post12`). The published package's `sentry.__version__` matches it. Update
both base versions in `pyproject.toml` and `sentry/__init__.py` when starting a
new release series. Reruns reuse the same version and skip files already
uploaded. A manual workflow dispatch on `main` can retry or create a release.

Before the first publish, configure a PyPI trusted publisher for `sentry-labs`:
owner `theinfinity1410`, repository `sentry`, workflow `publish.yml`, and
GitHub environment `pypi`. The workflow uses short-lived credentials and does
not need a PyPI API token stored in GitHub. If publishing fails, inspect the
Actions run, correct the configuration, and rerun the failed job.
