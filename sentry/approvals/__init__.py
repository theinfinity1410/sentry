"""Single-use approvals bound to the complete reviewed request."""

from __future__ import annotations

from dataclasses import dataclass
import copy
import json
import queue
import math
import secrets
import threading
import time
from typing import Callable


@dataclass(frozen=True)
class ApprovalRequest:
    actor: str
    profile: str
    tool: str
    arguments: dict
    target: str
    target_revision: str
    policy_revision: str
    diff: str
    expires_at: float


def _validate_json(value: object) -> None:
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float and math.isfinite(value):
        return
    if type(value) is list:
        for item in value:
            _validate_json(item)
        return
    if type(value) is dict and all(type(key) is str for key in value):
        for item in value.values():
            _validate_json(item)
        return
    raise ValueError("arguments must contain only JSON values with string keys")


def _binding(request: ApprovalRequest) -> str:
    if not isinstance(request, ApprovalRequest):
        raise ValueError("expected an ApprovalRequest")
    for value in (request.actor, request.profile, request.tool, request.target,
                  request.target_revision, request.policy_revision, request.diff):
        if not isinstance(value, str):
            raise ValueError("request fields must be strings")
    if any(not value.strip() for value in (request.actor, request.profile, request.tool,
                                           request.target, request.target_revision,
                                           request.policy_revision)):
        raise ValueError("identity, tool, target and revisions must not be blank")
    if not isinstance(request.arguments, dict):
        raise ValueError("arguments must be a dictionary")
    if (isinstance(request.expires_at, bool) or
            not isinstance(request.expires_at, (int, float)) or
            not math.isfinite(request.expires_at)):
        raise ValueError("expires_at must be a finite Unix timestamp")
    _validate_json(request.arguments)
    return json.dumps([request.actor, request.profile, request.tool, request.arguments,
                       request.target, request.target_revision, request.policy_revision,
                       request.diff, request.expires_at], sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


class ApprovalStore:
    """Process-local approval decisions. Tokens do not survive a restart."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tokens: dict[str, tuple[str, float]] = {}

    def request(self, request: ApprovalRequest,
                approver: Callable[[ApprovalRequest], bool] | None) -> str | None:
        try:
            binding = _binding(request)
            if approver is None or time.time() >= request.expires_at:
                return None
            reviewed = copy.deepcopy(request)
            decisions: queue.Queue[bool] = queue.Queue(maxsize=1)

            def decide() -> None:
                try:
                    decisions.put(approver(reviewed) is True and _binding(reviewed) == binding)
                except Exception:
                    decisions.put(False)

            threading.Thread(target=decide, daemon=True).start()
            try:
                if not decisions.get(timeout=max(0, request.expires_at - time.time())):
                    return None
            except queue.Empty:
                return None
            # The callback may have mutated the nested arguments or taken too long.
            if time.time() >= request.expires_at or _binding(request) != binding:
                return None
        except Exception:
            return None
        with self._lock:
            if time.time() >= request.expires_at:
                return None
            token = secrets.token_urlsafe(32)
            while token in self._tokens:
                token = secrets.token_urlsafe(32)
            self._tokens[token] = (binding, request.expires_at)
            return token

    def consume(self, token: str, request: ApprovalRequest) -> bool:
        try:
            binding = _binding(request)
            if not isinstance(token, str):
                return False
        except (TypeError, ValueError, OverflowError):
            return False
        with self._lock:
            entry = self._tokens.pop(token, None)
            return bool(entry and time.time() < entry[1] and entry[0] == binding)

