import pytest

from sentry.mcp.resources import Resources, public_uri, validate_uri


class Client:
    def __init__(self):
        self.pages = {None: {"resources": [{"uri": "file://host/a", "name": "same"}, {"uri": "file://host/hidden", "name": "same"}]}}
        self.reads = []
        self.content = "hello"

    async def resource_page(self, cursor):
        return self.pages[cursor]

    async def resource_read(self, uri):
        self.reads.append(uri)
        return {"contents": [{"uri": uri, "text": self.content}]}


@pytest.mark.asyncio
async def test_scope_revocation_and_namespaces():
    client = Client()
    manager = Resources(client, "one", ["file://host/a"])
    assert list(await manager.list()) == ["file://host/a"]
    assert await manager.read("file://host/a") == "hello"
    assert public_uri("one", "file://host/a") != public_uri("two", "file://host/a")
    with pytest.raises(RuntimeError):
        await manager.read("file://host/hidden")
    client.pages[None] = {"resources": []}
    with pytest.raises(RuntimeError):
        await manager.read("file://host/a")
    assert client.reads == ["file://host/a"]


@pytest.mark.asyncio
async def test_cursor_loop_duplicates_and_large_content():
    client = Client()
    manager = Resources(client, "one", ["file://host/a"])
    client.pages = {None: {"resources": [], "nextCursor": "x"}, "x": {"resources": [], "nextCursor": "x"}}
    with pytest.raises(RuntimeError):
        await manager.list()
    client.pages = {None: {"resources": [{"uri": "file://host/a", "name": "x"}] * 2}}
    with pytest.raises(RuntimeError):
        await manager.list()
    client.pages = {None: {"resources": [{"uri": "file://host/a", "name": "x"}]}}
    client.content = "x" * 70000
    with pytest.raises(RuntimeError):
        await manager.read("file://host/a")


@pytest.mark.parametrize("uri", ["/relative", "file:///path", "https://user@host/a", "https://host/a#fragment", "https://host/a b", "https://host:bad/a"])
def test_invalid_uri(uri):
    with pytest.raises(ValueError):
        validate_uri(uri)

@pytest.mark.asyncio
async def test_gateway_resource_wiring(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from mcp import types
    import sentry.mcp.client as client_module
    from sentry.mcp.server import gateway
    from sentry.runtime.config import ProfileSettings, RuntimeConfig
    from tests.unit.test_mcp_server import Journal

    upstream = Client()
    async def enter(self):
        return upstream
    async def exit(self, *args):
        pass
    monkeypatch.setattr(client_module.StdioClient, "__aenter__", enter)
    monkeypatch.setattr(client_module.StdioClient, "__aexit__", exit)
    settings = SimpleNamespace(transport="stdio", read_only=[], timeout=1)
    profile = ProfileSettings(allow=[], resource_uris={"one": ["file://host/a"]}, max_calls=1)
    config = RuntimeConfig.model_construct(version=1, source=tmp_path, repositories={}, profiles={"reader": profile}, upstreams={"one": settings})
    # model_dump_json needs serializable settings.
    from sentry.runtime.config import StdioSettings
    config.upstreams["one"] = StdioSettings(transport="stdio", argv=["fixture"])
    journal = Journal()
    async with gateway(config, "reader", journal, "session") as server:
        listed = (await server.request_handlers[types.ListResourcesRequest](types.ListResourcesRequest())).root.resources
        assert len(listed) == 1
        request = types.ReadResourceRequest(params=types.ReadResourceRequestParams(uri=listed[0].uri))
        result = (await server.request_handlers[types.ReadResourceRequest](request)).root
        assert result.contents[0].text == "hello"
        with pytest.raises(ValueError):
            await server.request_handlers[types.ReadResourceRequest](request)
        hidden = types.ReadResourceRequest(params=types.ReadResourceRequestParams(uri=public_uri("one", "file://host/hidden")))
        with pytest.raises(ValueError):
            await server.request_handlers[types.ReadResourceRequest](hidden)
    assert len(upstream.reads) == 1
    assert journal.decisions[0][0] == "resource.one.read"

def test_config_rejects_unknown_upstream_and_invalid_scope(tmp_path):
    from sentry.runtime.config import RuntimeConfig
    base = {"version": 1, "source": tmp_path, "profiles": {"reader": {"allow": [], "max_calls": 1, "resource_uris": {"missing": ["file://host/a"]}}}}
    with pytest.raises(ValueError):
        RuntimeConfig.model_validate(base)
    base["upstreams"] = {"missing": {"transport": "stdio", "argv": ["fixture"]}}
    base["profiles"]["reader"]["resource_uris"]["missing"] = ["file:///hidden"]
    with pytest.raises(ValueError):
        RuntimeConfig.model_validate(base)
