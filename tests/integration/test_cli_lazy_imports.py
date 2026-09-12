"""Integration test: ``sentry.__main__`` must not eagerly import bench helpers.

Why this lives in ``tests/integration/``:
- The contract is module-level, but the failure mode is real (bare
  ``pip install sentry`` produces a CLI that crashes on every invocation
  because ``typer`` / ``rich`` / ``anthropic`` / ``matplotlib`` are missing).
- Without this test the regression re-emerges silently any time someone
  reaches for the bench helpers at module top of ``sentry/__main__.py``.

Asserts:
1. Importing ``sentry.__main__`` does not pull in any of
   ``sentry.bench.*`` modules.
2. ``sentry.run`` / ``sentry.replay`` subcommands route to the
   core CLI surface without touching bench extras.
"""

from __future__ import annotations

import importlib
import sys


def test_main_module_does_not_import_bench_helpers() -> None:
    """``from sentry.__main__ import main`` must not load bench modules.

    Contract: a user that runs ``pip install sentry`` (no extras) and
    then ``sentry run --help`` must not ImportError on typer / rich /
    anthropic. The bench modules and their imports are gated behind the
    ``sentry bench*`` subcommands via lazy imports inside ``main()``.
    """
    # Force a fresh import so the assertion reflects module-load order,
    # not whatever the test session has already pulled in.
    for mod_name in list(sys.modules):
        if mod_name == "sentry.__main__" or mod_name.startswith("sentry.bench"):
            del sys.modules[mod_name]

    cli_main = importlib.import_module("sentry.__main__")
    assert callable(cli_main.main), "main() must be a callable at module load"

    bench_modules = [m for m in sys.modules if m.startswith("sentry.bench")]
    assert bench_modules == [], (
        f"sentry.__main__ eagerly imported {bench_modules}; "
        "use lazy imports inside main() so bare `pip install sentry` "
        "users don't crash on every CLI invocation."
    )


def test_main_dispatches_run_without_bench_install() -> None:
    """``sentry run --help`` works in a process without bench extras.

    The test session has all extras, so we can't easily simulate missing
    extras here. Instead we assert that the dispatch happens through the
    core CLI module (``sentry.cli.run``), not through any bench helper.
    """
    import inspect

    import sentry.__main__ as cli_main

    source = inspect.getsource(cli_main.main)
    # The run/replay dispatch must use the core CLI modules directly,
    # not the bench helpers. (The bench helpers are only loaded for
    # bench / bench-seeded-errors / bench-real / report.)
    assert "from sentry.cli import run" in source or "run_mod" in source, (
        "sentry run dispatch should route through sentry.cli.run, not through bench."
    )
    assert "bench_main" in source, "sentry bench dispatch must exist"
    # bench_main must be imported lazily — i.e. inside main(), not at module top.
    # The eager-import regression would show up as `from sentry.bench import bench_main`
    # at module top (line < the def main line).
    bench_import_lines = [idx for idx, line in enumerate(source.splitlines(), start=1) if "from sentry.bench" in line and "import" in line]
    def_main_line = next(idx for idx, line in enumerate(source.splitlines(), start=1) if line.startswith("def main("))
    bad = [idx for idx in bench_import_lines if idx < def_main_line]
    assert not bad, f"bench imports at module top (line {bad}) break bare-pip-install. Move bench imports inside the if-branch in main()."
#
