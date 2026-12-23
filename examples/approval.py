"""Example: request and consume an approval for a reviewed patch."""
import hashlib
import time

from sentry.approvals import ApprovalRequest, ApprovalStore
from sentry.cli.approval import prompt_approval

patch = "--- a/example.txt\n+++ b/example.txt\n@@ -1 +1 @@\n-old\n+new\n"
request = ApprovalRequest(
    actor="alice", profile="developer", tool="apply_patch",
    arguments={"patch_digest": hashlib.sha256(patch.encode("utf-8")).hexdigest()},
    target="example.txt", target_revision="revision-1", policy_revision="policy-1",
    diff=patch, expires_at=time.time() + 60,
)
# The caller must independently check its current trusted policy grant.
store = ApprovalStore()
token = store.request(request, prompt_approval)
if token and store.consume(token, request):
    print("Approved for one use")
else:
    print("Denied")
