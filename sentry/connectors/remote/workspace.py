"""Explicitly trusted remote workspaces exposing immutable Git object stores."""
from .snapshot import GitSnapshot

class RemoteWorkspace(GitSnapshot):
    """Read a pre-provisioned trusted Git workspace; no network or writes occur.

    The host is responsible for provisioning and authorizing the workspace.
    """
    def __init__(self, root, *, enabled=False, revision="HEAD", subtree=".", allowed_paths=None, exclude=()):
        if enabled is not True:
            raise PermissionError("remote workspace disabled")
        super().__init__(root, revision, subtree, allowed_paths, exclude)
