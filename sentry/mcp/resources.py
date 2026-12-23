"""Explicitly scoped, bounded MCP resource access."""
import base64
import json
from urllib.parse import urlsplit

MAX_BYTES = 1024 * 1024
MAX_RESOURCES = 4096
MAX_PAGES = 256


def validate_uri(uri):
    if not isinstance(uri, str) or not uri or not uri.isascii() or any(ord(c) <= 32 or ord(c) == 127 for c in uri) or "\\" in uri:
        raise ValueError("invalid resource URI")
    parts = urlsplit(uri)
    if not parts.scheme or not parts.netloc or not parts.hostname or parts.username is not None or parts.password is not None or parts.fragment or "%" in parts.netloc:
        raise ValueError("invalid resource URI")
    try:
        if parts.port == 0:
            raise ValueError("invalid resource URI")
    except ValueError:
        raise ValueError("invalid resource URI") from None
    return uri


def public_uri(upstream, uri):
    token = base64.urlsafe_b64encode(uri.encode()).decode().rstrip("=")
    return f"sentry-resource://gateway/{upstream}/{token}"


class Resources:
    def __init__(self, client, upstream, allowed):
        self.client, self.upstream = client, upstream
        self.allowed = frozenset(validate_uri(uri) for uri in allowed)

    async def list(self):
        found, cursors, cursor, size = {}, set(), None, 0
        for _ in range(MAX_PAGES):
            page = await self.client.resource_page(cursor)
            if not isinstance(page, dict) or not isinstance(page.get("resources"), list):
                raise RuntimeError("invalid resource catalog")
            size += len(json.dumps(page, ensure_ascii=False).encode())
            if size > MAX_BYTES:
                raise RuntimeError("resource catalog too large")
            for item in page["resources"]:
                if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]:
                    raise RuntimeError("invalid resource catalog")
                try:
                    uri = validate_uri(item.get("uri"))
                except ValueError:
                    raise RuntimeError("invalid resource catalog") from None
                if uri in found or len(found) >= MAX_RESOURCES:
                    raise RuntimeError("duplicate or too many resources")
                found[uri] = item
            cursor = page.get("nextCursor")
            if cursor is None:
                return {uri: item for uri, item in found.items() if uri in self.allowed}
            if not isinstance(cursor, str) or not cursor or cursor in cursors:
                raise RuntimeError("invalid resource cursor")
            cursors.add(cursor)
        raise RuntimeError("too many resource pages")

    async def read(self, uri):
        validate_uri(uri)
        if uri not in self.allowed or uri not in await self.list():
            raise RuntimeError("resource unavailable")
        result = await self.client.resource_read(uri)
        if not isinstance(result, dict) or not isinstance(result.get("contents"), list) or not result["contents"]:
            raise RuntimeError("invalid resource content")
        texts = []
        for item in result["contents"]:
            if not isinstance(item, dict) or item.get("uri") != uri or not isinstance(item.get("text"), str) or "blob" in item:
                raise RuntimeError("unsupported resource content")
            texts.append(item["text"])
        text = "\n".join(texts)
        if len(json.dumps(text, ensure_ascii=True).encode()) > 60000:
            raise RuntimeError("resource content too large")
        return text

