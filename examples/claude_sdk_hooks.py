"""Claude Agent SDK native-hook setup (requires claude-agent-sdk and credentials)."""
import asyncio
from claude_agent_sdk import ClaudeAgentOptions, query
from sentry.adapters.claude_sdk_hooks import ClaudeSdkHookBridge
from sentry.adapters.noop_hooks import NoOpHooks


async def main():
    bridge = ClaudeSdkHookBridge("claude-example", NoOpHooks(), task_text="List files")
    answer = ""
    try:
        options = ClaudeAgentOptions(hooks=bridge.matchers(), setting_sources=[])
        async for message in query(prompt="List files", options=options):
            print(message)
            if getattr(message, "result", None):
                answer = message.result
    finally:
        bridge.finish(answer)


if __name__ == "__main__":
    asyncio.run(main())
