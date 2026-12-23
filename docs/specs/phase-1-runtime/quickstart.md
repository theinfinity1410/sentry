# Run two Python agents locally

From the combined Phase 1 checkout, install with `python -m pip install -e .`
and run `python examples/phase1.py`. No credentials or network access are
needed after installation. The example creates a temporary checkout, config
and DuckDB file. It prints the recorded decisions, then removes the directory.

The developer searches source. The assistant reads notes, is denied both a
source read and a source search, then reads a second repository backed by
memory. Both share a session label. Each receives its own trace and budget.

## Trust boundary

Use one trusted operator and one writer per database. Supply the configuration
path and profile from the host. Keep config outside the target checkout.
Register factories in trusted Python code. In-process agents and connectors
have full OS privileges. Only calls through the supplied invoke function are
governed. Never run untrusted Python plugins or let model output select the
profile, session label or factory. Use opaque, non-sensitive identifiers.

## Rollback

Stop launching the opt-in runtime and close its writer. Keep additive tables
and use the existing event reader for historical traces. Preserve enforcement
and replay safety fixes. Avoid restoring versions that execute unsafe rewrites.
