"""In-memory implementation useful for trusted custom factories and tests."""
from __future__ import annotations

import time
from ._common import MAX_BYTES, MAX_ENTRIES, MAX_MATCHES, Rules, deadline, normalize


class MemoryRepository:
    def __init__(self, files, allowed_paths=None, exclude=()):
        self.rules = Rules(allowed_paths, exclude)
        self.files = {normalize(path): content for path, content in files.items()}
        if not all(isinstance(content, str) for content in self.files.values()):
            raise TypeError("file contents must be strings")

    def read(self, path):
        path = normalize(path)
        if not self.rules.permitted(path):
            raise PermissionError("path denied")
        data = self.files[path].encode("utf-8")
        return {"content": data[:MAX_BYTES].decode("utf-8", errors="ignore"), "truncated": len(data) > MAX_BYTES}

    def _files(self, path, end, state):
        path = normalize(path)
        if not self.rules.target_allowed(path, "list"):
            raise PermissionError("path denied")
        prefix = "" if path == "." else path + "/"
        for index, name in enumerate(self.files):
            if index >= MAX_ENTRIES or time.monotonic() >= end:
                state[0] = True
                return
            if (name == path or name.startswith(prefix)) and self.rules.permitted(name):
                yield name

    def list(self, path="."):
        end = deadline()
        entries = []
        truncated = False
        state = [False]
        for name in self._files(path, end, state):
            if len(entries) >= MAX_ENTRIES or time.monotonic() >= end:
                truncated = True
                break
            entries.append(name)
        return {"entries": sorted(entries), "truncated": truncated or state[0]}

    def search(self, query, path="."):
        if not isinstance(query, str) or not query or len(query.encode("utf-8")) > MAX_BYTES:
            raise ValueError("invalid query")
        end = deadline()
        results = []
        truncated = False
        state = [False]
        for index, name in enumerate(self._files(path, end, state)):
            if index >= MAX_ENTRIES or time.monotonic() >= end:
                truncated = True
                break
            result = self.read(name)
            truncated |= result["truncated"]
            for line_number, line in enumerate(result["content"].splitlines(), 1):
                if time.monotonic() >= end or len(results) >= MAX_MATCHES:
                    return {"matches": results, "truncated": True}
                if query in line:
                    results.append({"path": name, "line": line_number, "snippet": line[:1024]})
        return {"matches": results, "truncated": truncated or state[0]}
