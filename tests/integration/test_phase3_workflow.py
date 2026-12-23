"""Exercise the workflow after its independent prerequisites land."""
import pytest


@pytest.mark.asyncio
async def test_phase3_workflow(tmp_path):
    for module in ("sentry.assistants.session", "sentry.assistants.memory",
                   "sentry.runtime.teams", "sentry.approvals"):
        pytest.importorskip(module, exc_type=ModuleNotFoundError)
    from examples.phase3 import demo

    await demo(tmp_path)
