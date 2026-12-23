"""Register one guarded tool for an installed optional framework.

Run with: python -m examples.framework_tools openai|autogen|crewai
The application passes the returned tool to its framework and calls finish in
its own run's finally block. Native tools registered elsewhere bypass this bridge.
"""
import sys
from sentry.adapters.framework_tools import FrameworkToolBridge
from sentry.adapters.noop_hooks import NoOpHooks


def echo(text: str) -> str:
    """Return text unchanged."""
    return text


def main(framework):
    bridge = FrameworkToolBridge("example", NoOpHooks())
    try:
        if framework == "autogen":
            registered = bridge.autogen("echo", echo, description="Echo text")
        elif framework == "openai":
            registered = bridge.openai("echo", echo)
        elif framework == "crewai":
            registered = bridge.crewai("echo", echo)
        else:
            raise ValueError("choose openai, autogen, or crewai")
        print(registered.name)
    finally:
        bridge.finish()


if __name__ == "__main__":
    main(sys.argv[1])
