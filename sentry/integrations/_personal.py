"""Shared authorization and approval handling for personal integrations."""
from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Callable, Protocol

from sentry.approvals import ApprovalRequest, ApprovalStore


class AccountProvider(Protocol):
    def authorized(self, owner: str, account: str, operation: str) -> bool: ...


@dataclass(frozen=True)
class Authority:
    """Values come from trusted application context, never message content."""
    owner: str
    profile: str
    account: str
    policy_revision: str
    writes_enabled: bool = False

    def __post_init__(self):
        if any(not isinstance(v, str) or not v.strip() for v in
               (self.owner, self.profile, self.account, self.policy_revision)):
            raise ValueError("authority fields must be nonempty strings")
        if type(self.writes_enabled) is not bool:
            raise ValueError("writes_enabled must be a boolean")


class PersonalIntegration:
    def __init__(self, authority: Authority, provider: AccountProvider,
                 approvals: ApprovalStore, authorize: Callable[[Authority, str], bool]):
        self.authority, self.provider = authority, provider
        self.approvals, self.authorize = approvals, authorize

    @staticmethod
    def _call(fn, *args):
        try:
            return fn(*args)
        except Exception:
            # Provider diagnostics may include credentials or message bodies.
            raise RuntimeError("personal provider unavailable") from None

    def _check(self, operation: str, *, write: bool = False):
        a = self.authority
        if (write and not a.writes_enabled) or self.authorize(a, operation) is not True:
            raise PermissionError("operation denied")
        if self._call(self.provider.authorized, a.owner, a.account, operation) is not True:
            raise PermissionError("account unavailable or unauthorized")

    def _request(self, tool: str, arguments: dict, target: str, revision: str,
                 expires_at: float) -> ApprovalRequest:
        a = self.authority
        return ApprovalRequest(a.owner, a.profile, tool, copy.deepcopy(arguments), target,
                               revision, a.policy_revision, "", expires_at)

    def approve(self, request: ApprovalRequest, approver):
        self._check(request.tool, write=True)
        self._validate_request(request)
        return self.approvals.request(request, approver)

    def _validate_request(self, request):
        raise NotImplementedError

    def _submit(self, request, token, operation, invoke):
        self._check(operation, write=True)
        self._validate_request(request)
        # Snapshot the exact arguments before consuming the approval and invoking provider.
        reviewed = copy.deepcopy(request)
        if not self.approvals.consume(token, reviewed):
            raise PermissionError("approval invalid or expired")
        self._check(operation, write=True)
        return self._call(invoke, reviewed.arguments, reviewed.target_revision)

