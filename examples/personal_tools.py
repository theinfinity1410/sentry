"""Run with a provider implementing the documented personal integration protocol."""
import time
from sentry.approvals import ApprovalStore
from sentry.integrations._personal import Authority
from sentry.integrations.messaging import Messaging


def draft_for_review(provider, policy_check):
    authority = Authority("owner", "assistant", "account-id", "policy-v1", writes_enabled=True)
    messaging = Messaging(authority, provider, ApprovalStore(), policy_check)
    draft = messaging.draft_message("inbox", ["recipient@example.com"], "Hello!",
                                    timezone="UTC", revision="mailbox-v1",
                                    expires_at=time.time() + 300)
    # A trusted human callback must inspect the request. Only then call submit.
    return messaging, draft
