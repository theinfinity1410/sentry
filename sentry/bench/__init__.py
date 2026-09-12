"""Benchmark harness + report generator.

Phase 5 deliverable. ``sentry bench --all`` reproduces every README
number from ``results.parquet``; ``sentry report`` turns that parquet
into the headline table.
"""

from sentry.bench.harness import BenchAggregate, BenchRow
from sentry.bench.harness import main as bench_main
from sentry.bench.real_llm import main as real_llm_main
from sentry.bench.report import main as report_main
from sentry.bench.seeded_errors import main as seeded_main
from sentry.bench.tasks import BenchTask, holdout_tasks, load_tasks, stats

__all__ = [
    "BenchAggregate",
    "BenchRow",
    "BenchTask",
    "bench_main",
    "holdout_tasks",
    "load_tasks",
    "real_llm_main",
    "report_main",
    "seeded_main",
    "stats",
]
#
