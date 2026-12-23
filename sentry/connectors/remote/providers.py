"""Read-only GitHub and GitLab adapters with explicit credential and transport scope.

Transport is trusted host code: request(method, path, query, token) returns
(status, headers, bytes). Paths are relative to the provider API origin.
"""
from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass
from urllib.parse import quote
from sentry.connectors._common import MAX_BYTES, MAX_ENTRIES, MAX_MATCHES, Rules, normalize

MAX_PAGES = 10
MAX_RESPONSE = 2 * 1024 * 1024
MAX_ATTEMPTS = 2
_ID = re.compile(r"^[A-Za-z0-9_.-]+$")
_SHA = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")

@dataclass(frozen=True)
class Credential:
    """Credential callback is called on every request, allowing revocation."""
    owner: str
    repository: str
    token: object

class ProviderRepository:
    provider = None

    def __init__(self, owner, repository, credential, transport, *, enabled=False,
                 revision="HEAD", subtree=".", allowed_paths=None, exclude=()):
        if enabled is not True:
            raise PermissionError("provider disabled")
        if not all(isinstance(s, str) and _ID.fullmatch(s) and s not in (".", "..") for s in (owner, repository)):
            raise ValueError("invalid repository identity")
        if not isinstance(credential, Credential) or (credential.owner, credential.repository) != (owner, repository) or not callable(credential.token):
            raise PermissionError("credential scope mismatch")
        if not isinstance(revision, str) or not revision or len(revision) > 255 or "\x00" in revision:
            raise ValueError("invalid revision")
        if getattr(transport, "provider", self.provider) != self.provider:
            raise ValueError("transport provider mismatch")
        self.owner, self.repository = owner, repository
        self.credential, self.transport = credential, transport
        self.rules, self.subtree = Rules(allowed_paths, exclude), normalize(subtree)
        self.commit = self._resolve(revision)
        if not isinstance(self.commit, str) or not _SHA.fullmatch(self.commit):
            raise ValueError("invalid provider revision")

    def _request(self, path, query=None):
        for attempt in range(MAX_ATTEMPTS):
            try:
                token = self.credential.token()
            except Exception:
                raise PermissionError("credential unavailable") from None
            if not isinstance(token, str) or not token:
                raise PermissionError("credential unavailable")
            try:
                status, headers, body = self.transport.request("GET", path, query or {}, token)
            except Exception:
                raise ConnectionError("provider request failed") from None
            if status == 403 and str(headers.get("X-RateLimit-Remaining", headers.get("x-ratelimit-remaining", ""))) == "0":
                if attempt + 1 < MAX_ATTEMPTS:
                    continue
                raise ConnectionError("provider rate limited")
            if status in (401, 403):
                raise PermissionError("provider access denied")
            if status in (429, 500, 502, 503, 504) and attempt + 1 < MAX_ATTEMPTS:
                continue
            if status == 404:
                raise FileNotFoundError("provider object unavailable")
            if status != 200:
                raise ConnectionError("provider request failed")
            if not isinstance(body, bytes) or len(body) > MAX_RESPONSE:
                raise ValueError("invalid or oversized provider response")
            return headers, body
        raise ConnectionError("provider request failed")

    def _json(self, path, query=None):
        headers, data = self._request(path, query)
        try:
            return headers, json.loads(data)
        except (ValueError, UnicodeError):
            raise ValueError("invalid provider response") from None

    def _visible(self, path):
        try:
            path = normalize(path)
            prefix = "" if self.subtree == "." else self.subtree + "/"
            if not path.startswith(prefix):
                return None
            name = normalize(path[len(prefix):])
            return name if self.rules.permitted(name) else None
        except (TypeError, ValueError):
            return None

    def list(self, path="."):
        path = normalize(path)
        if not self.rules.target_allowed(path, "list"):
            raise PermissionError("path denied")
        names, truncated = self._list_files()
        names = sorted(n for n in names if path == "." or n == path or n.startswith(path + "/"))
        return {"entries": names[:MAX_ENTRIES], "truncated": truncated or len(names) > MAX_ENTRIES, "commit": self.commit}

    def read(self, path):
        path = normalize(path)
        if path == "." or not self.rules.permitted(path):
            raise PermissionError("path denied")
        # The tree determines type: links and submodules cannot be read as files.
        names, truncated = self._list_files()
        if path not in names:
            if truncated:
                raise ValueError("incomplete provider tree")
            raise FileNotFoundError("provider object unavailable")
        raw = self._read_file(path)
        return {"content": raw[:MAX_BYTES].decode("utf-8", errors="ignore"), "truncated": len(raw) > MAX_BYTES, "commit": self.commit}

    def search(self, query, path="."):
        if not isinstance(query, str) or not query or len(query.encode()) > MAX_BYTES:
            raise ValueError("invalid query")
        listing = self.list(path)
        found, truncated = [], listing["truncated"]
        for name in listing["entries"]:
            raw = self._read_file(name)
            truncated |= len(raw) > MAX_BYTES
            for line_no, line in enumerate(raw[:MAX_BYTES].decode("utf-8", errors="ignore").splitlines(), 1):
                if query in line:
                    if len(found) >= MAX_MATCHES:
                        return {"matches": found, "truncated": True, "commit": self.commit}
                    found.append({"path": name, "line": line_no, "snippet": line[:1024]})
        return {"matches": found, "truncated": truncated, "commit": self.commit}

    def _full(self, path):
        return path if self.subtree == "." else self.subtree + "/" + path

class GitHubRepository(ProviderRepository):
    provider = "github"
    @property
    def _base(self):
        return "/repos/" + self.owner + "/" + self.repository

    def _resolve(self, revision):
        _, obj = self._json(self._base + "/commits/" + quote(revision, safe=""))
        return obj["sha"]

    def _list_files(self):
        _, obj = self._json(self._base + "/git/trees/" + self.commit, {"recursive": "1"})
        tree = obj.get("tree")
        if not isinstance(tree, list):
            raise ValueError("invalid provider tree")
        names = []
        for item in tree[:MAX_ENTRIES]:
            if item.get("type") == "blob" and item.get("mode") in ("100644", "100755"):
                name = self._visible(item.get("path"))
                if name is not None:
                    names.append(name)
        return names, bool(obj.get("truncated")) or len(tree) > MAX_ENTRIES

    def _read_file(self, path):
        _, obj = self._json(self._base + "/contents/" + quote(self._full(path), safe="/"), {"ref": self.commit})
        if obj.get("type") != "file" or obj.get("encoding") != "base64":
            raise ValueError("unsupported provider file")
        try:
            return base64.b64decode(obj["content"].replace("\n", ""), validate=True)
        except (ValueError, TypeError, KeyError):
            raise ValueError("invalid provider file") from None

class GitLabRepository(ProviderRepository):
    provider = "gitlab"
    @property
    def _base(self):
        return "/projects/" + quote(self.owner + "/" + self.repository, safe="") + "/repository"

    def _resolve(self, revision):
        _, obj = self._json(self._base + "/commits/" + quote(revision, safe=""))
        return obj["id"]

    def _list_files(self):
        names, seen, page, count = [], set(), "1", 0
        for _ in range(MAX_PAGES):
            if page in seen:
                raise ValueError("provider pagination loop")
            seen.add(page)
            headers, entries = self._json(self._base + "/tree", {"ref": self.commit, "recursive": "true", "per_page": "100", "page": page})
            if not isinstance(entries, list) or len(entries) > 100:
                raise ValueError("invalid provider tree")
            for item in entries:
                count += 1
                if item.get("type") == "blob" and item.get("mode") in ("100644", "100755"):
                    name = self._visible(item.get("path"))
                    if name is not None:
                        names.append(name)
            page = str(headers.get("x-next-page", headers.get("X-Next-Page", "")))
            if not page:
                return names, False
            if not page.isascii() or not page.isdigit() or len(page) > 8:
                raise ValueError("invalid provider cursor")
        return names, True

    def _read_file(self, path):
        _, raw = self._request(self._base + "/files/" + quote(self._full(path), safe="") + "/raw", {"ref": self.commit})
        return raw
