import asyncio

import pytest

pytest.importorskip("mcp")
from examples.mcp.demo import demo


def test_two_stdio_profiles_and_structural_replay(tmp_path):
    asyncio.run(demo(tmp_path))
