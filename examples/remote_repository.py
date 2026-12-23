"""Explicit opt-in example; set a short-lived, repository-scoped token in the host."""
import os
from sentry.connectors.remote.http import HTTPSProviderTransport
from sentry.connectors.remote.providers import Credential, GitHubRepository

credential = Credential("github", "my-owner", "my-repo", lambda: os.environ.get("GITHUB_TOKEN"))
repo = GitHubRepository("my-owner", "my-repo", credential, HTTPSProviderTransport("github"),
                        enabled=True, revision="main", subtree="packages/app",
                        allowed_paths=["src/**"], exclude=["**/.env*"])
print(repo.search("TODO"))
