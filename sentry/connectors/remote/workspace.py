"""Read a host-provisioned Git workspace under a revocable repository grant."""
from .snapshot import GitSnapshot


class RemoteWorkspace(GitSnapshot):
    """The host maps the authenticated owner and repository to a trusted root."""

    def __init__(self, root, *, enabled=False, owner=None, repository=None, authorize=None,
                 revision="HEAD", subtree=".", allowed_paths=None, exclude=()):
        if enabled is not True:
            raise PermissionError("remote workspace disabled")
        if not all(isinstance(v, str) and v.strip() for v in (owner, repository)):
            raise PermissionError("workspace identity required")
        self.owner, self.repository, self.authorize = owner, repository, authorize
        self._check_access()
        super().__init__(root, revision, subtree, allowed_paths, exclude)

    def _check_access(self):
        try:
            if self.authorize(self.owner, self.repository) is True:
                return
        except Exception:
            pass
        raise PermissionError("workspace access denied")

    def _entries(self):
        # Recheck even when the pinned tree is already cached. Search calls
        # read for each file, so a mid-search revocation also stops access.
        self._check_access()
        return super()._entries()
