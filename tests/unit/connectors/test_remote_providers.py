import base64
import json
from urllib.parse import unquote
import pytest
from sentry.connectors.remote.providers import Credential, GitHubRepository, GitLabRepository, MAX_PAGES

SHA = "a" * 40
NEW = "b" * 40

class Fake:
    def __init__(self, provider):
        self.provider = provider
        self.calls = []
        self.commit = SHA
        self.revoked = False
        self.failures = []
        self.loop = False
    def request(self, method, path, query, token):
        self.calls.append((method, path, dict(query), token))
        if self.revoked:
            return 401, {}, b""
        if self.failures:
            return self.failures.pop(0), {}, b""
        if "/commits/" in path:
            return 200, {}, json.dumps({"sha": self.commit, "id": self.commit}).encode()
        assert query.get("ref", SHA) == SHA or "/git/trees/" in path
        entries = [{"path": "pkg/notes/a", "type": "blob", "mode": "100644"},
                   {"path": "pkg/secret", "type": "blob", "mode": "100644"},
                   {"path": "other/file", "type": "blob", "mode": "100644"},
                   {"path": "pkg/notes/link", "type": "blob", "mode": "120000"},
                   {"path": "pkg/notes/sub", "type": "commit", "mode": "160000"}]
        if "/git/trees/" in path:
            return 200, {}, json.dumps({"tree": entries, "truncated": False}).encode()
        if path.endswith("/tree"):
            page = query["page"]
            if page == "1":
                return 200, {"X-Next-Page": "2"}, json.dumps(entries[:2]).encode()
            return 200, {"X-Next-Page": "2" if self.loop else ""}, json.dumps(entries[2:]).encode()
        if self.provider == "github":
            assert unquote(path).endswith("pkg/notes/a")
            return 200, {}, json.dumps({"type": "file", "encoding": "base64", "content": base64.b64encode(b"needle old").decode()}).encode()
        assert "pkg/notes/a" in unquote(path)
        return 200, {}, b"needle old"

@pytest.fixture(params=[(GitHubRepository, "github"), (GitLabRepository, "gitlab")])
def fixture(request):
    cls, provider = request.param
    fake = Fake(provider)
    cred = Credential(fake.provider, "alice", "app", lambda: "scoped-token")
    repo = cls("alice", "app", cred, fake, enabled=True, revision="main", subtree="pkg", allowed_paths=["notes/**"])
    return repo, fake, cls, cred

def test_contract_pin_and_scope(fixture):
    repo, fake, cls, cred = fixture
    fake.commit = NEW
    assert repo.list() == {"entries": ["notes/a"], "truncated": False, "commit": SHA}
    assert repo.search("needle")["matches"] == [{"path": "notes/a", "line": 1, "snippet": "needle old"}]
    assert repo.read("notes/a")["commit"] == SHA
    with pytest.raises(PermissionError):
        repo.read("secret")
    with pytest.raises((ValueError, PermissionError)):
        repo.read("../other/file")
    with pytest.raises(FileNotFoundError):
        repo.read("notes/link")
    before = len(fake.calls)
    with pytest.raises(PermissionError):
        cls("alice", "other", cred, fake, enabled=True)
    assert len(fake.calls) == before
    assert all(call[0] == "GET" for call in fake.calls)

def test_revocation_and_bounded_retry(fixture):
    repo, fake, _, _ = fixture
    fake.failures = [429, 429, 429]
    before = len(fake.calls)
    with pytest.raises(ConnectionError):
        repo.list()
    assert len(fake.calls) - before == 2
    fake.failures.clear()
    fake.revoked = True
    with pytest.raises(PermissionError):
        repo.read("notes/a")

def test_gitlab_cursor_loop():
    fake = Fake("gitlab")
    repo = GitLabRepository("alice", "app", Credential(fake.provider, "alice", "app", lambda: "t"), fake, enabled=True)
    fake.loop = True
    with pytest.raises(ValueError, match="loop"):
        repo.list()

def test_explicit_disable_and_callback_revocation():
    fake = Fake("github")
    token = ["t"]
    credential = Credential(fake.provider, "alice", "app", lambda: token[0])
    with pytest.raises(PermissionError):
        GitHubRepository("alice", "app", credential, fake)
    repo = GitHubRepository("alice", "app", credential, fake, enabled=True)
    token[0] = None
    before = len(fake.calls)
    with pytest.raises(PermissionError):
        repo.list()
    assert len(fake.calls) == before

def test_pagination_bound():
    class Pages(Fake):
        def request(self, method, path, query, token):
            if path.endswith('/tree'):
                self.calls.append((method, path, query, token))
                return 200, {'X-Next-Page': str(int(query['page']) + 1)}, b'[]'
            return super().request(method, path, query, token)
    fake = Pages('gitlab')
    repo = GitLabRepository('alice', 'app', Credential(fake.provider, 'alice', 'app', lambda: 't'), fake, enabled=True)
    assert repo.list()['truncated']
    assert len(fake.calls) == MAX_PAGES + 1

def test_rate_limit_recovers(fixture):
    repo, fake, _, _ = fixture
    original = fake.request
    calls = []
    def request(*args):
        calls.append(True)
        if len(calls) == 1:
            return 429, {}, b''
        return original(*args)
    fake.request = request
    assert repo.list()['entries'] == ['notes/a']
    assert len(calls) >= 2

def test_reject_provider_transport_mismatch():
    fake = Fake('gitlab')
    with pytest.raises(ValueError, match='transport provider'):
        GitHubRepository('alice', 'app', Credential('github', 'alice', 'app', lambda: 't'), fake, enabled=True)
    assert not fake.calls


def test_credential_cannot_cross_providers():
    fake = Fake("gitlab")
    cred = Credential("github", "alice", "app", lambda: pytest.fail("token requested"))
    with pytest.raises(PermissionError):
        GitLabRepository("alice", "app", cred, fake, enabled=True)
    assert not fake.calls
