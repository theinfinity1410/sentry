from types import SimpleNamespace

import pytest

from sentry.connectors.local import LocalRepository
from sentry.connectors.memory import MemoryRepository
from sentry.connectors.registry import RepositoryRegistry


@pytest.fixture(params=["local", "memory"])
def repository(request, tmp_path):
    files = {"notes/a.txt": "needle here\n", "src/a.py": "needle secret", ".env": "needle password", "notes/big.txt": "x" * 70000}
    if request.param == "memory":
        return MemoryRepository(files, ["notes/**"], ["**/.env*", "**/*.pem"])
    for name, content in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
    return LocalRepository(tmp_path, ["notes/**"], ["**/.env*", "**/*.pem"])


def test_contract(repository):
    assert repository.read("notes/a.txt")["content"] == "needle here\n"
    assert repository.read("notes/big.txt")["truncated"]
    assert set(repository.list()["entries"]) == {"notes/a.txt", "notes/big.txt"}
    results = repository.search("needle")
    assert results["matches"] == [{"path": "notes/a.txt", "line": 1, "snippet": "needle here"}]
    assert results["truncated"]
    for path in ("src/a.py", ".env", "../a", "/a", "C:/a", "notes/../a", "notes\\a"):
        with pytest.raises((PermissionError, ValueError)):
            repository.read(path)


def test_local_roots_and_links(tmp_path):
    root = tmp_path / "root"
    other = tmp_path / "other"
    root.mkdir()
    other.mkdir()
    (root / "a").write_text("first")
    (other / "a").write_text("second")
    assert LocalRepository(root).read("a")["content"] == "first"
    assert LocalRepository(other).read("a")["content"] == "second"
    try:
        (root / "link").symlink_to(other, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation unavailable")
    with pytest.raises(PermissionError):
        LocalRepository(root).read("link/a")
    assert "link/a" not in LocalRepository(root).list()["entries"]


def test_registry_factory_and_authorization():
    settings = SimpleNamespace(kind="fake", root=None, exclude=["**/.env*"])
    config = SimpleNamespace(repositories={"app": settings})
    profile = SimpleNamespace(read_paths={"app": ["notes/**"]})
    registry = RepositoryRegistry()
    registry.register("fake", lambda settings, allowed: MemoryRepository({"notes/a": "ok", ".env": "secret"}, allowed, settings.exclude))
    tools = {tool.id: tool for tool in registry.tools(config, profile)}
    assert set(tools) == {"repo.app.list", "repo.app.read", "repo.app.search"}
    assert tools["repo.app.read"].authorize({"path": "notes/a"})
    assert not tools["repo.app.read"].authorize({"path": ".env"})
    assert tools["repo.app.read"].invoke(path="notes/a")["content"] == "ok"
    with pytest.raises(ValueError):
        registry.register("fake", lambda *_: None)


def test_unsupported_operation_is_not_exposed():
    registry = RepositoryRegistry()
    registry.register("limited", lambda *_: SimpleNamespace(read=lambda path: {}))
    config = SimpleNamespace(repositories={"x": SimpleNamespace(kind="limited", exclude=[])})
    assert [t.id for t in registry.tools(config, SimpleNamespace(read_paths={}))] == ["repo.x.read"]



def test_ambiguous_windows_paths_and_root_exclusions(tmp_path):
    (tmp_path / ".env").write_text("private")
    (tmp_path / ".visible").write_text("public")
    repo = LocalRepository(tmp_path, exclude=["**/.env*"])
    assert repo.list()["entries"] == [".visible"]
    assert repo.search("private")["matches"] == []
    for name in (".env", ".env.", "notes:stream", ".. /file", "dir/C:/file"):
        with pytest.raises((ValueError, PermissionError)):
            repo.read(name)


def test_missing_kind_prevents_all_factories():
    seen = []
    registry = RepositoryRegistry()
    registry.register("known", lambda *_: seen.append(True))
    config = SimpleNamespace(repositories={
        name: SimpleNamespace(kind=name, exclude=[]) for name in ("known", "missing")
    })
    with pytest.raises(ValueError, match="unregistered"):
        registry.tools(config, SimpleNamespace(read_paths={}))
    assert not seen


def test_windows_directory_junction_is_not_followed(tmp_path):
    winapi = pytest.importorskip("_winapi")
    root, outside = tmp_path / "repo", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "private.txt").write_text("secret")
    winapi.CreateJunction(str(outside), str(root / "junction"))
    repo = LocalRepository(root)
    with pytest.raises(PermissionError):
        repo.read("junction/private.txt")
    assert repo.list()["entries"] == []
    assert repo.search("secret")["matches"] == []
