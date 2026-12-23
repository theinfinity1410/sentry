"""Local repository connector. Links and Windows reparse points are never followed."""
from __future__ import annotations

import os
import stat
import time
from pathlib import Path
from ._common import MAX_BYTES, MAX_ENTRIES, MAX_MATCHES, Rules, deadline, normalize, matches


class LocalRepository:
    def __init__(self, root, allowed_paths=None, exclude=()):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("repository root must be a directory")
        self.rules = Rules(allowed_paths, exclude)

    def _path(self, path):
        path = normalize(path)
        current = self.root
        for part in (() if path == "." else path.split("/")):
            current = current / part
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
                raise PermissionError("links are forbidden")
        if not current.resolve().is_relative_to(self.root):
            raise PermissionError("path outside repository")
        return current

    def read(self, path):
        path = normalize(path)
        if not self.rules.permitted(path):
            raise PermissionError("path denied")
        target = self._path(path)
        with target.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        return {"content": data[:MAX_BYTES].decode("utf-8", errors="replace"), "truncated": len(data) > MAX_BYTES}

    def _walk(self, path, end, state):
        path = normalize(path)
        if not self.rules.target_allowed(path, "list"):
            raise PermissionError("path denied")
        start = self._path(path)
        pending = [(path, start)]
        while pending:
            if time.monotonic() >= end or state[0] >= MAX_ENTRIES:
                state[1] = True
                return
            name, target = pending.pop()
            state[0] += 1
            try:
                target = self._path(name)
                if target.is_file():
                    if self.rules.permitted(name):
                        yield name
                elif target.is_dir():
                    with os.scandir(target) as entries:
                        for entry in entries:
                            if time.monotonic() >= end or state[0] + len(pending) >= MAX_ENTRIES:
                                state[1] = True
                                break
                            child = entry.name if name == "." else name + "/" + entry.name
                            if not entry.is_symlink() and not any((matches(child, p) or matches(child + "/", p)) for p in self.rules.exclude):
                                pending.append((child, Path(entry.path)))
            except (OSError, PermissionError):
                continue

    def list(self, path="."):
        state = [0, False]
        entries = sorted(self._walk(path, deadline(), state))
        return {"entries": entries, "truncated": state[1]}

    def search(self, query, path="."):
        if not isinstance(query, str) or not query or len(query.encode("utf-8")) > MAX_BYTES:
            raise ValueError("invalid query")
        state = [0, False]
        end = deadline()
        results = []
        for name in self._walk(path, end, state):
            try:
                result = self.read(name)
            except (OSError, PermissionError):
                continue
            state[1] |= result["truncated"]
            for number, line in enumerate(result["content"].splitlines(), 1):
                if time.monotonic() >= end or len(results) >= MAX_MATCHES:
                    return {"matches": results, "truncated": True}
                if query in line:
                    results.append({"path": name, "line": number, "snippet": line[:1024]})
        return {"matches": results, "truncated": state[1]}

