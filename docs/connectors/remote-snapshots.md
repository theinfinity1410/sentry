# Experimental Git snapshots

`GitSnapshot` reads a commit from a local Git object store. Create one instance per run: it resolves the revision once and returns that commit in every result. `subtree` makes paths relative to one package; `allowed_paths` and `exclude` use the repository path rules. Symlinks and submodules are omitted. `RemoteWorkspace` requires `enabled=True` and assumes the host has already provisioned and authorized a trusted workspace. It does not fetch, authenticate, or write.

```python
from sentry.connectors.remote.workspace import RemoteWorkspace
repo = RemoteWorkspace('/trusted/workspace', enabled=True, revision='main',
                       subtree='packages/app', allowed_paths=['src/**'])
print(repo.search('TODO'))
```

These adapters are experimental and fixture-tested only; no live verification has been performed. GitHub and GitLab provider connectors, credential revocation, bounded provider pagination and retries, and provider approval tests are not implemented. Do not use this workspace adapter as a substitute for remote authorization. Git tree enumeration currently loads the complete tree and is not suitable for untrusted large repositories. Disable by not constructing or registering the adapter. Roll back by reverting its commit.
