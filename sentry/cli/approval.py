"""Interactive approver for explicitly reviewed actions."""

from __future__ import annotations

from datetime import datetime, timezone
import queue
import sys
import threading
import time

from sentry.approvals import ApprovalRequest


def prompt_approval(request: ApprovalRequest) -> bool:
    """Show the request and accept only an explicit yes before its expiry."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return False
    remaining = request.expires_at - time.time()
    if remaining <= 0:
        return False
    try:
        expiry = datetime.fromtimestamp(request.expires_at, timezone.utc).isoformat()
        print(f"Action: {request.tool}\nActor: {request.actor}\nProfile: {request.profile}"
              f"\nTarget: {request.target}\nTarget revision: {request.target_revision}"
              f"\nPolicy revision: {request.policy_revision}\nArguments: {request.arguments!r}"
              f"\nExpires: {expiry}\nDiff:\n{request.diff}", flush=True)
    except (ValueError, OverflowError, OSError):
        return False
    answers: queue.Queue[str] = queue.Queue(maxsize=1)

    def read_answer() -> None:
        try:
            answers.put(input("Approve? [y/N] "))
        except (EOFError, OSError):
            answers.put("")

    threading.Thread(target=read_answer, daemon=True).start()
    try:
        answer = answers.get(timeout=max(0, request.expires_at - time.time()))
    except queue.Empty:
        return False
    return time.time() < request.expires_at and answer.strip().lower() in {"y", "yes"}
