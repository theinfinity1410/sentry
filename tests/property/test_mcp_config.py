"""Offline configuration and destination boundaries."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from sentry.runtime.config import RuntimeConfig, validate_destination


@given(st.from_regex(r"[a-z]{1,12}", fullmatch=True))
def test_mcp_host_allowlist_has_no_suffix_or_prefix_matches(label):
    validate_destination("https://gateway.test/mcp", ["gateway.test"])
    for host in [label + ".gateway.test", "gateway.test." + label, "gateway.test@" + label]:
        with pytest.raises(ValueError):
            validate_destination("https://" + host + "/mcp", ["gateway.test"])


@pytest.mark.parametrize(
    "url",
    [
        "http://gateway.test",
        "https://alice:secret@gateway.test",
        "https://gateway.test:99999",
        "https://gateway.test?token=secret",
        "https://gateway.test#fragment",
        "https://gateway.test\\@evil.test",
        "https://gateway.test\n",
        "file://gateway.test",
    ],
)
def test_mcp_rejects_unsafe_destinations(url):
    with pytest.raises(ValueError):
        validate_destination(url, ["gateway.test"])


def test_mcp_secret_and_profile_references(tmp_path):
    base = dict(
        source=tmp_path / "config.yaml",
        version=1,
        profiles={"dev": {"max_calls": 1, "allow": ["mcp.one.echo"]}},
    )
    http = dict(
        origins=["https://host.test"],
        issuer="issuer",
        audience="aud",
        scopes=["tools"],
        key_env="SIGNING_KEY",
        principals={"alice": ["dev"]},
    )
    stdio = dict(transport="stdio", argv=["fixture"], read_only=["echo"])
    RuntimeConfig(**base, http=http, upstreams={"one": stdio})
    with pytest.raises(ValueError, match="unknown MCP"):
        RuntimeConfig(**base)
    with pytest.raises(ValueError, match="principal"):
        RuntimeConfig(
            **base, http=dict(http, principals={"alice": ["unknown"]}), upstreams={"one": stdio}
        )
    for bad in (dict(argv=[]), dict(env=["signing_key"]), dict(read_only=["echo", "echo"])):
        with pytest.raises(ValueError):
            RuntimeConfig(**base, http=http, upstreams={"one": {**stdio, **bad}})
