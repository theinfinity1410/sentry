"""Guarded, explicitly approved updates to existing Git working-tree files.

Requires the phase-3 T4 ``sentry.approvals`` package. The repository lock
coordinates this connector's writers; it cannot exclude arbitrary OS writers.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import stat
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

from ._common import MAX_BYTES, normalize
from .local import LocalRepository

MAX_PATCH_BYTES = 256 * 1024
MAX_FILES = 32


@dataclass(frozen=True)
class PatchPreview:
    revision: str
    diff: str
    changes: tuple[tuple[str, str, str], ...]  # path, original, replacement


class GitPatches:
    """Local opt-in patch workflow; authority is supplied by trusted host code.

    Only UTF-8, existing regular files are supported. No shell, additions,
    deletions, renames, mode changes, symlinks or binary files are accepted.
    """

    def __init__(self, root, allowed_paths, exclude=()):
        if allowed_paths is None:
            raise ValueError("explicit path grants required")
        self.repo = LocalRepository(root, allowed_paths, exclude)
        self.root = self.repo.root
        top = self._git("rev-parse", "--show-toplevel").strip()
        if Path(top).resolve() != self.root:
            raise ValueError("root must be the checkout root")
        git_dir = self._git("rev-parse", "--absolute-git-dir").strip()
        self.state = Path(git_dir) / "sentry-patches"

    def _git(self, *args):
        result = subprocess.run(["git", "-C", str(self.root), *args],
                                capture_output=True, check=True, text=True,
                                encoding="utf-8", errors="strict")
        return result.stdout

    def _revision(self):
        return self._git("rev-parse", "--verify", "HEAD").strip()

    def _read(self, path):
        path = normalize(path)
        if path == "." or not self.repo.rules.permitted(path):
            raise PermissionError("path denied")
        target = self.repo._path(path)
        info = target.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise PermissionError("only unlinked regular files are supported")
        if not info.st_mode & 0o200 or info.st_mode & 0o7000 or (os.name == "posix" and info.st_uid != os.geteuid()):
            raise PermissionError("file is not writable by the current owner")
        data = self.repo._read_bytes(path)
        if len(data) > MAX_BYTES or b"\0" in data:
            raise ValueError("binary or oversized file")
        return data.decode("utf-8")

    @staticmethod
    def _diff(changes):
        result = "".join("".join(difflib.unified_diff(
            old.splitlines(keepends=True), new.splitlines(keepends=True),
            fromfile="a/" + path, tofile="b/" + path))
            for path, old, new in changes)
        if not result or len(result.encode("utf-8")) > MAX_PATCH_BYTES:
            raise ValueError("empty or oversized diff")
        return result

    def preview(self, replacements: Mapping[str, str]) -> PatchPreview:
        if not replacements or len(replacements) > MAX_FILES:
            raise ValueError("invalid number of files")
        revision = self._revision()
        changes = []
        for raw, new in sorted(replacements.items()):
            path = normalize(raw)
            if path != raw or any(ord(c) < 32 or ord(c) == 127 for c in path) or path.startswith(".git/") or path == ".git":
                raise ValueError("invalid patch path")
            if not isinstance(new, str) or "\0" in new or len(new.encode("utf-8")) > MAX_BYTES:
                raise ValueError("invalid replacement")
            old = self._read(path)
            # Missing final newlines make a unified diff ambiguous without markers.
            if (old and not old.endswith("\n")) or (new and not new.endswith("\n")):
                raise ValueError("files must end in a newline")
            if old != new:
                changes.append((path, old, new))
        changes = tuple(changes)
        if self._revision() != revision:
            raise ValueError("checkout revision changed")
        return PatchPreview(revision, self._diff(changes), changes)

    def approval_request(self, preview, *, actor, profile, policy_revision, expires_at):
        from sentry.approvals import ApprovalRequest
        self._validate_preview(preview)
        return ApprovalRequest(actor=actor, profile=profile, tool="git.apply_patch",
            arguments={"patch_digest": hashlib.sha256(preview.diff.encode("utf-8")).hexdigest()},
            target=str(self.root), target_revision=preview.revision,
            policy_revision=policy_revision, diff=preview.diff, expires_at=expires_at)

    def _validate_preview(self, preview):
        if not isinstance(preview, PatchPreview) or self._diff(preview.changes) != preview.diff:
            raise ValueError("invalid preview")
        paths = [p for p, _, _ in preview.changes]
        if len(paths) > MAX_FILES or len(paths) != len(set(paths)):
            raise ValueError("invalid preview paths")
        for path, old, new in preview.changes:
            if (not isinstance(old, str) or not isinstance(new, str) or
                any("\0" in value or len(value.encode("utf-8")) > MAX_BYTES or
                    (value and not value.endswith("\n")) for value in (old, new))):
                raise ValueError("invalid patch content")
            if normalize(path) != path or any(ord(c) < 32 or ord(c) == 127 for c in path) or path == ".git" or path.startswith(".git/"):
                raise ValueError("invalid preview path")

    @staticmethod
    def _supported():
        return os.name == "posix" and all(hasattr(os, name) for name in ("O_NOFOLLOW", "O_DIRECTORY"))

    def _replace(self, path, old, new):
        # Pin the path from the checkout root and never follow links. The lock
        # coordinates trusted writers; arbitrary external writers are outside
        # the single-operator runtime contract.
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        directory = os.open(self.root, flags)
        temp = ".sentry-" + uuid.uuid4().hex
        try:
            *parents, name = path.split("/")
            for part in parents:
                child = os.open(part, flags, dir_fd=directory)
                os.close(directory)
                directory = child
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, "rb") as source:
                info = os.fstat(source.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                    info.st_uid != os.geteuid() or not info.st_mode & 0o200 or info.st_mode & 0o7000 or source.read(MAX_BYTES + 1) != old.encode("utf-8")):
                    raise PermissionError("target changed")
                out = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                              stat.S_IMODE(info.st_mode), dir_fd=directory)
                try:
                    os.fchmod(out, stat.S_IMODE(info.st_mode))
                    with os.fdopen(out, "wb") as dest:
                        dest.write(new.encode("utf-8"))
                        dest.flush()
                        os.fsync(dest.fileno())
                    current = os.stat(name, dir_fd=directory, follow_symlinks=False)
                    if (current.st_dev, current.st_ino, current.st_mtime_ns, current.st_size) != (
                            info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size):
                        raise PermissionError("target changed")
                    os.replace(temp, name, src_dir_fd=directory, dst_dir_fd=directory)
                    os.fsync(directory)
                finally:
                    try:
                        os.unlink(temp, dir_fd=directory)
                    except FileNotFoundError:
                        pass
        finally:
            os.close(directory)

    def apply(self, preview, request, token, store, *, authorize: Callable[[str], bool],
              actor: str, profile: str, policy_revision: str):
        """Consume approval once and write; return the durable operation record.

        ``authorize`` must query current trusted grants, independently of approval.
        On interrupted/failed writes, inspect the record and compare each affected
        file to the reviewed diff before manually reconciling; never retry blindly.
        """
        if not self._supported():
            raise NotImplementedError("safe patch writes are unavailable on this platform")
        self._validate_preview(preview)
        expected = self.approval_request(preview, actor=actor, profile=profile,
                                         policy_revision=policy_revision, expires_at=request.expires_at)
        if request != expected or type(token) is not str or not token or not callable(authorize):
            raise PermissionError("approval context mismatch")
        self.state.mkdir(parents=True, exist_ok=True)
        if self.state.is_symlink() or self.state.resolve() != self.state:
            raise PermissionError("invalid recovery directory")
        lock = self.state / "write.lock"
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        operation = uuid.uuid4().hex
        record = {"operation": operation, "approval_reference": hashlib.sha256(token.encode()).hexdigest(),
                  "paths": [p for p, _, _ in preview.changes], "revision": preview.revision,
                  "patch_digest": expected.arguments["patch_digest"], "outcome": "pending",
                  "reconciliation": "Compare every listed path with the reviewed diff and current checkout; resolve manually. Do not retry automatically."}
        record_path = self.state / (operation + ".json")
        def save():
            temporary = record_path.with_suffix(".tmp")
            with temporary.open("x", encoding="utf-8") as f:
                json.dump(record, f, ensure_ascii=True)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temporary, record_path)
            directory = os.open(self.state, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)) if os.name == "posix" else None
            if directory is not None:
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        try:
            os.close(fd)
            # Interrupted writes require explicit manual reconciliation, even
            # if an operator has removed a stale lock.
            for previous in self.state.glob("*.json"):
                if previous == record_path:
                    continue
                try:
                    outcome = json.loads(previous.read_text(encoding="utf-8"))["outcome"]
                except (OSError, ValueError, KeyError):
                    raise RuntimeError("unreadable recovery record")
                if outcome in ("pending", "uncertain"):
                    raise RuntimeError("unreconciled patch operation")
            save()
            if self._revision() != preview.revision:
                raise ValueError("checkout revision changed")
            for path, old, _ in preview.changes:
                if authorize(path) is not True or self._read(path) != old:
                    raise PermissionError("grant or working tree changed")
            if time.time() >= request.expires_at or store.consume(token, expected) is not True:
                raise PermissionError("approval invalid or expired")
            # Persist intent before the first write. An interruption stays uncertain.
            record["outcome"] = "uncertain"
            save()
            for path, old, new in preview.changes:
                if (time.time() >= request.expires_at or self._revision() != preview.revision or
                    authorize(path) is not True or self._read(path) != old):
                    raise PermissionError("grant or working tree changed")
                self._replace(path, old, new)
            record["outcome"] = "applied"
            save()
            return record
        except BaseException:
            if record["outcome"] == "pending":
                record["outcome"] = "rejected"
                save()
            raise
        finally:
            lock.unlink(missing_ok=True)
