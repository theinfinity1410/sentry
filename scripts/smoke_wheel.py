"""Smoke-test the built distribution with only its base dependencies."""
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
        demo = root / "examples" / "phase1.py"
        if demo.exists() and (root / "sentry/runtime/dispatcher.py").exists():
            run(str(demo))


if __name__ == "__main__":
    main()
