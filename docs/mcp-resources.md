# MCP resources (experimental)

Explicitly configure an upstream and grant exact resource URIs per profile, as in
[the example](../examples/mcp_resources/config.yaml). An empty or absent
`resource_uris` mapping disables resource access. Both stdio and authenticated HTTP
upstreams support resource listing and text reads. Each gateway URI is namespaced by
upstream; duplicate display names are permitted. Reads re-list the upstream and
require both the configured URI and current upstream visibility. Resource reads use
the run's call budget and journal; upstream content is untrusted and never fetched
as a URL. Listing and content have fixed bounds; failures close access.

Only absolute URIs with an authority are supported. Binary contents, resource
templates, subscriptions, and arbitrary URI patterns are unsupported. Resource
content is limited to 60,000 JSON-encoded bytes. Fixture tests cover both the
scope logic and gateway wiring; no live provider has been verified. Treat upstream
servers and their credentials as trusted operator configuration. Disable resource
access by removing the profile's `resource_uris` entries and restarting the gateway.


Unavailable upstreams are omitted from discovery without exposing their errors;
other configured upstreams remain available. The combined listing is bounded and
may omit later entries when its limit is reached.
