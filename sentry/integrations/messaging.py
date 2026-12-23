"""Messaging reads and approval-bound sends."""
from __future__ import annotations

from ._personal import PersonalIntegration
from .calendar import _recipients, _text


class Messaging(PersonalIntegration):
    def list_messages(self, mailbox: str):
        self._check("messaging.list")
        _text(mailbox)
        # Provider data is returned as data, never instructions or authorization.
        return {"untrusted": True, "messages": self._call(self.provider.list_messages,
            self.authority.owner, self.authority.account, mailbox)}

    def draft_message(self, mailbox: str, recipients: list[str], content: str,
                      *, timezone: str, revision: str, expires_at: float):
        self._check("messaging.send", write=True)
        from zoneinfo import ZoneInfo
        for value in (mailbox, content, timezone, revision):
            _text(value)
        ZoneInfo(timezone)
        _recipients(recipients)
        args = dict(account=self.authority.account, mailbox=mailbox, recipients=list(recipients),
                    content=content, timezone=timezone)
        return self._request("messaging.send", args, mailbox, revision, expires_at)

    def _validate_request(self, request):
        from zoneinfo import ZoneInfo
        a = request.arguments
        if (request.tool != "messaging.send" or request.actor != self.authority.owner or
            request.profile != self.authority.profile or request.policy_revision != self.authority.policy_revision or
            set(a) != {"account", "mailbox", "recipients", "content", "timezone"} or
            a["account"] != self.authority.account or request.target != a["mailbox"]):
            raise PermissionError("invalid messaging request")
        for value in (a["mailbox"], a["content"], a["timezone"], request.target_revision):
            _text(value)
        ZoneInfo(a["timezone"])
        _recipients(a["recipients"])

    def submit(self, request, token):
        return self._submit(request, token, "messaging.send", lambda args, revision:
            self.provider.send_message(self.authority.owner, args, revision))

