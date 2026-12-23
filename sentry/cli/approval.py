"""Interactive approver for explicitly reviewed actions."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
import sys
import time
import unicodedata

from sentry.approvals import ApprovalRequest


def _safe(value: str, *, multiline: bool = False) -> str:
    """Make control and formatting characters visible at the terminal."""
    return "".join(
        char if (char == "\n" and multiline) or not unicodedata.category(char).startswith("C")
        else f"\\u{ord(char):04x}" if ord(char) <= 0xffff else f"\\U{ord(char):08x}"
        for char in value
    )


def _timed_input(deadline: float) -> str | None:
    """Read a line without leaving an active reader after expiry."""
    print("Approve? [y/N] ", end="", flush=True)
    if os.name == "nt":
        import msvcrt
        chars: list[str] = []
        while time.time() < deadline:
            if not msvcrt.kbhit():
                time.sleep(min(0.02, max(0, deadline - time.time())))
                continue
            char = msvcrt.getwch()
            if char in ("\r", "\n"):
                print()
                return "".join(chars)
            if char == "\x03":
                return None
            if char in ("\x00", "\xe0"):
                msvcrt.getwch()
            elif char == "\b":
                if chars:
                    chars.pop()
            else:
                chars.append(char)
        return None
    import select
    remaining = max(0, deadline - time.time())
    if not select.select([sys.stdin], [], [], remaining)[0]:
        return None
    return sys.stdin.readline()


def prompt_approval(request: ApprovalRequest) -> bool:
    """Show the request and accept only an explicit yes before its expiry."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return False
    if request.expires_at <= time.time():
        return False
    try:
        expiry = datetime.fromtimestamp(request.expires_at, timezone.utc).isoformat()
        arguments = json.dumps(request.arguments, ensure_ascii=True, sort_keys=True)
        print(f"Action: {_safe(request.tool)}\nActor: {_safe(request.actor)}"
              f"\nProfile: {_safe(request.profile)}\nTarget: {_safe(request.target)}"
              f"\nTarget revision: {_safe(request.target_revision)}"
              f"\nPolicy revision: {_safe(request.policy_revision)}\nArguments: {_safe(arguments)}"
              f"\nExpires: {expiry}\nDiff:\n{_safe(request.diff, multiline=True)}", flush=True)
        answer = _timed_input(request.expires_at)
    except (ValueError, TypeError, OverflowError, OSError, EOFError):
        return False
    return answer is not None and time.time() < request.expires_at and answer.strip().lower() in {"y", "yes"}
