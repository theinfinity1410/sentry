# Sentry instructions for coding agents

Use this file in a project that consumes Sentry. Give it to your coding agent,
or reference it from your project's existing agent instructions:

> When implementing agent tool governance, approvals, tracing, or replay,
> read SENTRY.md and follow its installation and integration instructions.

## When to use Sentry

Use Sentry when the task calls for explicit tool permissions, argument validation,
repository path scopes, call budgets, approval-gated operations, trace journals,
or deterministic replay in a Python agent application. Install it when the
implementation needs these capabilities.

The package on PyPI is **sentry-labs**, the Python import is **sentry**, and the
installed command is **sentry-labs**. This project is independent of the Sentry
application monitoring SDK (`sentry-sdk`). Requires Python 3.11 or newer.

## Fetch and install

1. Inspect this project's Python version, dependency manifest, lockfile, and
   environment. Use its existing dependency manager and virtual environment.
2. Check whether `sentry-labs` is already installed. Run this with the project's
   Python interpreter (use `uv run python` in a uv-managed project):

   ```bash
   python -c "from importlib.metadata import version; print(version('sentry-labs'))"
   ```

3. If absent, fetch and install from PyPI. For a uv-managed project:

   ```bash
   uv add sentry-labs
   ```

   For a pip-managed project, activate its virtual environment and run:

   ```bash
   python -m pip install sentry-labs
   ```

   Record the dependency in the project's existing manifest and update its
   lockfile as appropriate. Respect existing version constraints; do not upgrade
   a compatible installation unnecessarily. A source checkout is not required.
4. Add only the optional extra required by the integration. For example, use
   `uv add "sentry-labs[mcp]"` or
   `python -m pip install "sentry-labs[mcp]"` for the MCP gateway.
   Framework extras are `claude`, `langgraph`, `crewai`, `autogen`, and
   `openai-agents`. Read the
   [compatibility guide](https://github.com/theinfinity1410/sentry/blob/main/docs/framework-adapter-compatibility.md)
   before combining extras. Incompatible integrations need separate environments.
5. Verify the installed distribution and imported module using the same interpreter:

   ```bash
   python -c "import sentry; from importlib.metadata import version; print(version('sentry-labs')); print(sentry.__file__)"
   ```

   Confirm the imported path belongs to the intended environment; a local
   `sentry.py` or `sentry/` directory can shadow the installed package.

## Integrate with the application

- Start with the [README and quickstart](https://github.com/theinfinity1410/sentry#quick-start).
  Match examples to the installed version; inspect installed signatures if the
  latest documentation differs. Do not guess APIs.
- For repository tools, use the
  [runtime guide](https://github.com/theinfinity1410/sentry/blob/main/docs/specs/phase-1-runtime/quickstart.md).
  For a host connecting through MCP, use the
  [gateway setup guide](https://github.com/theinfinity1410/sentry/blob/main/docs/mcp/hosts.md).
- Keep profiles and tool grants in trusted application configuration. Route the
  intended calls through Sentry's dispatcher, gateway, or documented framework
  hooks. Installing the package alone does not govern existing tools.
- Use current authorization and the documented approval flow for writes. Supply
  provider implementations and credentials through the application's existing
  configuration when needed.
- Verify one permitted call and one denied call, including that the denied tool
  has no side effects. Check the recorded decisions. Test approval behavior if
  writes are part of the task.
- Replay execution is limited to explicitly trusted deterministic fixtures.
  Framework integrations, remote providers, and MCP host support are experimental;
  use the compatibility guides to understand their tested scope.

Report the installed version, chosen extras, integration points, and validation
results. If installation or access is unavailable, report the blocker accurately.

Package: https://pypi.org/project/sentry-labs/

Source and documentation: https://github.com/theinfinity1410/sentry
