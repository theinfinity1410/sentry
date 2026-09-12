"""Command-line entry point for Sentry.

Subcommands land as they are built:
  - `sentry run <task>`        (plan 01.5 — rawloop smoke)
  - `sentry replay <trace_id>` (plan 01.4 — strict + tolerant)
  - `sentry bench [--all]`     (plan 5)
  - `sentry report`            (plan 5)

Typer is pulled in via the optional [bench] extra — Phase 1 CLI uses
``python -m sentry run`` so the core install does not depend on typer.
"""
#
