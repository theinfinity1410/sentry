"""Calendar reads and approval-bound event changes."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from ._personal import PersonalIntegration


class Calendar(PersonalIntegration):
    def list_events(self, calendar: str, start: str, end: str, timezone: str):
        self._check("calendar.list")
        _period(start, end, timezone)
        _text(calendar)
        return self._call(self.provider.list_events, self.authority.owner, self.authority.account,
                                         calendar, start, end, timezone)

    def draft_change(self, calendar: str, event: str, revision: str, *, title: str,
                     start: str, end: str, timezone: str, recipients: list[str],
                     expires_at: float):
        self._check("calendar.change", write=True)
        for v in (calendar, event, revision, title):
            _text(v)
        _period(start, end, timezone)
        _recipients(recipients)
        args = dict(account=self.authority.account, calendar=calendar, event=event,
                    title=title, start=start, end=end, timezone=timezone,
                    recipients=list(recipients))
        return self._request("calendar.change", args, event, revision, expires_at)

    def _validate_request(self, request):
        a = request.arguments
        if (request.tool != "calendar.change" or request.actor != self.authority.owner or
            request.profile != self.authority.profile or request.policy_revision != self.authority.policy_revision or
            set(a) != {"account", "calendar", "event", "title", "start", "end", "timezone", "recipients"} or
            a["account"] != self.authority.account or request.target != a["event"]):
            raise PermissionError("invalid calendar request")
        for value in (a["calendar"], a["event"], a["title"], request.target_revision):
            _text(value)
        _period(a["start"], a["end"], a["timezone"])
        _recipients(a["recipients"])

    def submit(self, request, token):
        return self._submit(request, token, "calendar.change", lambda args, revision:
            self.provider.change_event(self.authority.owner, args, revision))


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("expected a nonempty string")


def _recipients(value):
    if not isinstance(value, list) or not value:
        raise ValueError("recipients must be a nonempty list")
    for recipient in value:
        _text(recipient)


def _period(start, end, timezone):
    for value in (start, end, timezone):
        _text(value)
    zone = ZoneInfo(timezone)
    first, last = datetime.fromisoformat(start), datetime.fromisoformat(end)
    if first.tzinfo is None or last.tzinfo is None:
        raise ValueError("event times must include UTC offsets")
    if first.utcoffset() != first.astimezone(zone).utcoffset() or last.utcoffset() != last.astimezone(zone).utcoffset():
        raise ValueError("event offsets must match timezone")
    if first.timestamp() >= last.timestamp():
        raise ValueError("event end must follow start")

