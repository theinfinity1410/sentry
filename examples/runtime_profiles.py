"""Minimal explicit config/profile and custom-agent registry example.

Run from the repository root with ``python -m examples.runtime_profiles``.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from sentry.runtime.config import load_config
from sentry.runtime.registry import AgentRegistry


async def main() -> None:
    config = load_config(Path(__file__).with_name("runtime_profiles.yaml"))
    registry = AgentRegistry()

    def make_agent():
        async def agent(invoke, task: str) -> str:
            return await invoke("repo.app.read", {"path": task})
        return agent

    registry.register("notes_reader", make_agent)

    async def invoke(tool_id: str, arguments: dict[str, str]) -> str:
        profile = config.profiles["assistant"]
        if tool_id not in profile.allow:
            raise PermissionError(f"{tool_id} is not granted")
        return f"{tool_id}: {arguments['path']} (connector would read this path)"

    print("dev profile grants:", config.profiles["developer"].allow)
    print("assistant result:", await registry.run("notes_reader", invoke, "notes/today.md"))


if __name__ == "__main__":
    asyncio.run(main())
