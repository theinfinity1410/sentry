"""Run after the independent repository, messaging and scheduler PRs land."""
from importlib.util import find_spec

import pytest


@pytest.mark.parametrize("approved", [False, True])
def test_phase4_workflow(tmp_path, approved):
    pytest.importorskip("langgraph.graph")
    for package in ("sentry.automation", "sentry.connectors.remote", "sentry.integrations"):
        if find_spec(package) is None:
            pytest.skip(f"waiting for {package}")
    from examples.phase4 import demo

    reviewed = []

    def review(request):
        reviewed.append(request.arguments)
        return approved

    deliveries = demo(tmp_path, review)
    assert len(reviewed) == 1
    assert reviewed[0]["recipients"] == ["team@example.invalid"]
    assert "Open items: 1 at " in reviewed[0]["content"]
    assert deliveries == (reviewed if approved else [])
