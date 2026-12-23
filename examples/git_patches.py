"""Illustrative T5 flow; requires the T4 sentry.approvals package.

The host must obtain identity and current grants from trusted application state.
"""
import time
from sentry.approvals import ApprovalStore
from sentry.connectors.git import GitPatches


def update(root, approver, current_grants):
    patches = GitPatches(root, allowed_paths=["notes.txt"])
    preview = patches.preview({"notes.txt": "Reviewed content\n"})
    request = patches.approval_request(preview, actor="operator", profile="editor",
                                       policy_revision="policy-1", expires_at=time.time() + 300)
    store = ApprovalStore()
    token = store.request(request, approver)
    if token is None:
        return None
    return patches.apply(preview, request, token, store, authorize=current_grants, actor="operator", profile="editor",
                         policy_revision="policy-1")
