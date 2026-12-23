"""Shared path rules and bounds for repository implementations."""
from __future__ import annotations

import re
import time
from pathlib import PurePosixPath, PureWindowsPath

MAX_BYTES = 64 * 1024
MAX_ENTRIES = 1000
MAX_MATCHES = 100
MAX_SECONDS = 1.0


def normalize(path: str) -> str:
    if not isinstance(path, str) or not path or "\x00" in path or "\\" in path:
        raise ValueError("invalid repository path")
    if PureWindowsPath(path).drive or path.startswith("/"):
        raise ValueError("absolute paths are forbidden")
    parts = path.split("/")
    if any(":" in part or (part != "." and part.endswith((" ", "."))) for part in parts):
        raise ValueError("ambiguous Windows path")
    if ".." in parts:
        raise ValueError("path traversal is forbidden")
    return str(PurePosixPath(path))


def matches(path: str, pattern: str) -> bool:
    # **/ also matches zero directories, including root-level secrets.
    pattern = pattern.replace("\\", "/")
    regex = ""
    i = 0
    while i < len(pattern):
        if pattern[i:i+3] == "**/":
            regex += "(?:.*/)?"
            i += 3
        elif pattern[i:i+2] == "**":
            regex += ".*"
            i += 2
        elif pattern[i] == "*":
            regex += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            regex += "[^/]"
            i += 1
        else:
            regex += re.escape(pattern[i])
            i += 1
    return re.fullmatch(regex, path) is not None


class Rules:
    def __init__(self, allowed_paths, exclude):
        self.allowed_paths = None if allowed_paths is None else tuple(allowed_paths)
        self.exclude = tuple(exclude or ())

    def permitted(self, path):
        path = normalize(path)
        parts = path.split("/")
        ancestors = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]
        if any(matches(p, pattern) or matches(p + "/", pattern) for p in ancestors for pattern in self.exclude):
            return False
        return self.allowed_paths is None or any(matches(path, pattern) for pattern in self.allowed_paths)

    def target_allowed(self, path, operation):
        path = normalize(path)
        if operation == "read":
            return self.permitted(path)
        # Enumerations may start at an ancestor; every emitted file is checked.
        return not any(matches(path, p) or matches(path + "/", p) for p in self.exclude)


def deadline():
    return time.monotonic() + MAX_SECONDS
