"""Unified ``sentry`` CLI — dispatches to subcommands.

Usage:
    python -m sentry run [--db PATH] [--text TASK]
    python -m sentry replay TRACE_ID [--db PATH] [--mode strict|tolerant] [--execute]
    python -m sentry bench [--all] [--seeds N] [--out PATH]
    python -m sentry bench-seeded-errors [--strategies 0,10,50,100] [--trials N]
    python -m sentry bench-real [--model M] [--tasks-per-domain N] [--out PATH]
                                  [--dry-plan] [--max-paid-calls N] [--cache-dir DIR]
                                  [--resume] [--overwrite] [--no-fail-fast]
    python -m sentry report [--in PATH] [--out PATH]
"""

from __future__ import annotations

import sys

from sentry.cli import metrics as metrics_mod
from sentry.cli import replay as replay_mod
from sentry.cli import run as run_mod


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        print(
            "usage: sentry {config,mcp,session,run,replay,metrics,bench,bench-seeded-errors,bench-real,report} ...",
            file=sys.stderr,
        )
        return 1
    cmd, *rest = argv
    if cmd in {"config", "mcp", "session"}:
        from sentry.cli import mcp

        return mcp.main(argv)
    if cmd == "run":
        return run_mod.main(rest)
    if cmd == "replay":
        return replay_mod.main(rest)
    if cmd == "metrics":
        return metrics_mod.main(rest)
    if cmd == "bench":
        from sentry.bench import bench_main

        return bench_main(rest)
    if cmd == "bench-seeded-errors":
        from sentry.bench import seeded_main

        return seeded_main(rest)
    if cmd == "bench-real":
        from sentry.bench import real_llm_main

        return real_llm_main(rest)
    if cmd == "report":
        from sentry.bench import report_main

        return report_main(rest)
    print(f"unknown subcommand: {cmd!r}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
#
