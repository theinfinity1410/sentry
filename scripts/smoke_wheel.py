"""Exercise the installed CLI before and after enabling the MCP extra."""
import os
from pathlib import Path
import subprocess
import tempfile
import venv


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    wheel, = (root / "dist").glob("sentry_labs-*.whl")
    with tempfile.TemporaryDirectory() as tmp:
        env = Path(tmp) / "env"
        venv.create(env, with_pip=True)
        python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

        def run(*args: str) -> None:
            subprocess.run([python, "-I", *args], cwd=tmp, check=True)

        run("-m", "pip", "install", str(wheel))
        run("-m", "pip", "check")
        run("-m", "sentry", "run", "--db", "demo.duckdb")
        run("-c", "from sentry.runtime.contracts import RunContext, Repository, Result")
        # Discover adapters from the checkout, import them only from the wheel.
        # A missing module or an eager SDK import must fail the core-only job.
        adapters = sorted(
            f"sentry.adapters.{path.stem}"
            for path in (root / "sentry" / "adapters").glob("*.py")
            if path.stem != "__init__"
        )
        run("-c", "import importlib\n"
            f"for name in {adapters!r}: importlib.import_module(name)")
        # Feature PRs land independently. Check every Phase 3 module present
        # in this checkout against the isolated installation.
        for module in (
            "sentry.assistants.profiles", "sentry.assistants.conversations",
            "sentry.assistants.memory", "sentry.runtime.teams",
            "sentry.approvals", "sentry.cli.approval", "sentry.connectors.git",
        ):
            source = root.joinpath(*module.split("."))
            if source.with_suffix(".py").is_file() or (source / "__init__.py").is_file():
                run("-c", f"import {module}")
        demo = root / "examples" / "phase1.py"
        if demo.exists() and (root / "sentry/runtime/dispatcher.py").exists():
            run(str(demo))
        cli = python.with_name("sentry-labs.exe" if os.name == "nt" else "sentry-labs")
        config = Path(tmp) / "gateway.yaml"
        config.write_text("version: 1\nprofiles: {demo: {max_calls: 1}}\n", encoding="utf-8")
        subprocess.run([cli, "config", "check", "--config", config], cwd=tmp, check=True)
        missing = subprocess.run(
            [cli, "mcp", "serve", "--config", config, "--profile", "demo", "--db", "missing.db"],
            cwd=tmp, capture_output=True, text=True, input="", timeout=30,
        )
        assert missing.returncode == 2 and "sentry-labs[mcp]" in missing.stderr
        assert not missing.stdout and not (Path(tmp) / "missing.db").exists()
        run("-m", "pip", "install", f"{wheel}[mcp]")
        run("-m", "pip", "check")
        run(str(root / "examples" / "mcp" / "demo.py"))
        run("-m", "sentry", "run", "--db", "python-only.duckdb")


if __name__ == "__main__":
    main()
