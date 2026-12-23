"""Immutable, restricted Git tree snapshots. Git links are never followed."""
from __future__ import annotations
import subprocess
import threading
from pathlib import Path
from sentry.connectors._common import MAX_BYTES, MAX_ENTRIES, MAX_MATCHES, Rules, normalize

class GitSnapshot:
    def __init__(self, root, revision="HEAD", subtree=".", allowed_paths=None, exclude=()):
        self.root = Path(root).resolve(strict=True)
        self.subtree = normalize(subtree)
        self.rules = Rules(allowed_paths, exclude)
        if not isinstance(revision, str) or not revision or revision.startswith("-") or "\x00" in revision:
            raise ValueError("invalid revision")
        self.commit = self._git("rev-parse", "--verify", revision + "^{commit}").decode().strip()
        if len(self.commit) not in (40, 64) or any(c not in "0123456789abcdef" for c in self.commit):
            raise ValueError("invalid commit")
        self._tree = None

    def _git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, check=True, timeout=10).stdout

    def _entries(self):
        if self._tree is None:
            # Cap both enumeration time and bytes, including names outside grants.
            args = ["git", "-C", str(self.root), "ls-tree", "-r", "-z", "--full-tree", self.commit]
            if self.subtree != ".":
                args += ["--", self.subtree]
            proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            result = []
            thread = threading.Thread(target=lambda: result.append(proc.stdout.read(2 * 1024 * 1024 + 1)), daemon=True)
            thread.start()
            thread.join(10)
            if thread.is_alive():
                proc.kill()
                thread.join()
                proc.wait()
                raise TimeoutError("Git tree enumeration timed out")
            raw = result[0]
            if len(raw) > 2 * 1024 * 1024:
                proc.kill()
                proc.wait()
                raise ValueError("Git tree exceeds enumeration limit")
            if proc.wait(timeout=10):
                raise ValueError("Git tree unavailable")
            entries = {}
            prefix = "" if self.subtree == "." else self.subtree + "/"
            for record in raw.split(b"\0"):
                if not record:
                    continue
                info, name = record.split(b"\t", 1)
                mode, kind, oid = info.decode("ascii").split()
                try:
                    name = name.decode("utf-8")
                    if not name.startswith(prefix):
                        continue
                    name = normalize(name[len(prefix):])
                except (UnicodeError, ValueError):
                    continue
                if mode in ("100644", "100755") and kind == "blob" and self.rules.permitted(name):
                    entries[name] = oid
            self._tree = entries
        return self._tree

    def read(self, path):
        path = normalize(path)
        if not self.rules.permitted(path):
            raise PermissionError("path denied")
        oid = self._entries().get(path)
        if oid is None:
            raise FileNotFoundError(path)
        size = int(self._git("cat-file", "-s", oid))
        if size > MAX_BYTES:
            proc = subprocess.Popen(["git", "-C", str(self.root), "cat-file", "blob", oid], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            try:
                data = proc.stdout.read(MAX_BYTES)
            finally:
                proc.kill()
                proc.communicate()
        else:
            data = self._git("cat-file", "blob", oid)
        return {"content": data.decode("utf-8", errors="ignore"), "truncated": size > MAX_BYTES, "commit": self.commit}

    def list(self, path="."):
        path = normalize(path)
        if not self.rules.target_allowed(path, "list"):
            raise PermissionError("path denied")
        entries = sorted(n for n in self._entries() if path == "." or n == path or n.startswith(path + "/"))
        return {"entries": entries[:MAX_ENTRIES], "truncated": len(entries) > MAX_ENTRIES, "commit": self.commit}

    def search(self, query, path="."):
        if not isinstance(query, str) or not query or len(query.encode()) > MAX_BYTES:
            raise ValueError("invalid query")
        listing = self.list(path)
        found, truncated = [], listing["truncated"]
        for name in listing["entries"]:
            result = self.read(name)
            truncated |= result["truncated"]
            for number, line in enumerate(result["content"].splitlines(), 1):
                if query in line:
                    if len(found) == MAX_MATCHES:
                        return {"matches": found, "truncated": True, "commit": self.commit}
                    found.append({"path": name, "line": number, "snippet": line[:1024]})
        return {"matches": found, "truncated": truncated, "commit": self.commit}

