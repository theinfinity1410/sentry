# MCP gateway

Install with `python -m pip install "sentry-labs[mcp]"`. Run `python examples/mcp/demo.py` from this repository for an offline two-profile check using real subprocesses, two upstreams, trace inspection and structural replay. No provider account is needed.

Only gateway calls go through Sentry. Native host tools, shell commands and the upstream process itself remain outside enforcement. Keep the explicit config, gateway executable, working directory and upstream programs under operator control. Use absolute executable and script paths. Never trust a checkout to supply a command, plugin or config. Give each independent stdio writer a separate database.

## Configure a local gateway

Save this as `/ops/gateway.yaml`. The repository path resolves relative to the config. Create `notes/today.txt` and `src/app.py` in the checkout for the verification steps.

```yaml
version: 1
repositories:
  app:
    kind: local
    root: ../checkout
    exclude: [".git/**", "**/.env*", "**/*.pem"]
profiles:
  assistant:
    allow: [repo.app.read]
    read_paths: {app: ["notes/**"]}
    max_calls: 5
  developer:
    allow: [repo.app.read, repo.app.search]
    max_calls: 20
```

Run `sentry-labs config check --config /ops/gateway.yaml` offline. To add the example upstream, copy the [fixture](../../examples/mcp/echo.py) to a trusted directory, append the block below and grant `mcp.fixture.echo` to the developer. Both the grant and explicit read-only classification are required. Writes are disabled. Use only simple names containing letters, digits, underscores and hyphens.

```yaml
upstreams:
  fixture:
    transport: stdio
    argv: [/ops/venv/bin/python, -I, /ops/echo.py, /ops/calls.bin]
    env: []
    timeout: 5
    read_only: [echo]
```

Only listed environment variables reach a stdio upstream. Tool input schemas must describe objects without references. Upstream text is untrusted. A changed catalog or broken pipe requires a new session. Calls are never retried automatically.

## Host compatibility

The Python MCP SDK client and gateway use `mcp==1.26.0` and protocol `2025-11-25`. The versions below came from local CLI version checks. All five integrations remain experimental. No live agent session completed the enforcement checks, so no baseline host support or host HTTP compatibility is claimed.

| Host | Installed version | Transport to try | Discovery, allowed read, denial and trace |
|---|---|---|---|
| Claude Code | 2.1.326 | stdio | Unverified |
| Codex CLI | 0.169.0 | stdio | Unverified |
| Cursor | 3.34.14 | stdio | Unverified |
| Gemini CLI | 0.27.3 | stdio | Unverified |
| OpenCode | 1.19.6 | stdio | Unverified |

Replace example paths with absolute local paths. Start only one instance per database. For each host, run the verification below after setup, then remove its entry to disable the gateway.

### Claude Code

```sh
claude mcp add --scope local --transport stdio governed -- /ops/venv/bin/sentry-labs mcp serve --config /ops/gateway.yaml --profile assistant --db /ops/claude.duckdb --session-id host-check
claude mcp get governed
```

Check discovery with `/mcp`, then verify using `claude.duckdb`. Remove with `claude mcp remove --scope local governed`.

### Codex

```sh
codex mcp add governed -- /ops/venv/bin/sentry-labs mcp serve --config /ops/gateway.yaml --profile assistant --db /ops/codex.duckdb --session-id host-check
codex mcp get governed
```

Check discovery with `/mcp`, then verify using `codex.duckdb`. Remove with `codex mcp remove governed`.

### Cursor

Add this server in [Cursor MCP settings](https://cursor.com/docs/context/mcp). Merge the entry into existing settings.

```json
{"mcpServers":{"governed":{"command":"/ops/venv/bin/sentry-labs","args":["mcp","serve","--config","/ops/gateway.yaml","--profile","assistant","--db","/ops/cursor.duckdb","--session-id","host-check"]}}}
```

Inspect the enabled tool list in settings and verify using `cursor.duckdb`. Remove `mcpServers.governed` and reload Cursor.

### Gemini CLI

```sh
gemini mcp add --scope user --transport stdio governed /ops/venv/bin/sentry-labs mcp serve -- --config /ops/gateway.yaml --profile assistant --db /ops/gemini.duckdb --session-id host-check
gemini mcp list
```

Check discovery with `/mcp`, then verify using `gemini.duckdb`. Remove with `gemini mcp remove --scope user governed`.

### OpenCode

Merge into the [OpenCode configuration](https://opencode.ai/docs/mcp-servers/).

```json
{"mcp":{"governed":{"type":"local","command":["/ops/venv/bin/sentry-labs","mcp","serve","--config","/ops/gateway.yaml","--profile","assistant","--db","/ops/opencode.duckdb","--session-id","host-check"],"enabled":true}}}
```

Run `opencode mcp list`, inspect available tools and verify using `opencode.duckdb`. Remove `mcp.governed` and restart.

### Verify each host

1. Check that only `repo.app.read` is visible on this server. Explicitly select this server for both calls. Native reads invalidate the check.
2. Read `notes/today.txt` successfully, then request `src/app.py` with the same tool. Expect `denied` and `scope_denied`.
3. Stop the host process. Replace HOST with its database name and inspect the run.

```sh
sentry-labs session inspect --db /ops/HOST.duckdb --profile assistant --session-id host-check
```

Match the two returned call IDs with the trace. If any step is unavailable, keep that integration experimental. After removal, verify the gateway disappears and `python examples/phase1.py` still works.

## Authenticated Streamable HTTP

Only `--transport http` enables the listener. Use `sentry-labs mcp serve --config /ops/gateway.yaml --profile assistant --db /ops/http.duckdb --transport http`. Append this block to the local config first.

```yaml
http:
  host: 127.0.0.1
  port: 8765
  origins: [https://agent.example]
  issuer: https://issuer.example
  audience: sentry
  key_env: SENTRY_HMAC_KEY
  scopes: [tools]
  principals: {alice: [assistant]}
  max_sessions: 16
  session_ttl: 900
```

Use an independent strong HS256 signing key of at least 32 random bytes. Requests to `/mcp` require a bearer JWT with matching issuer, audience, expiry, subject and space-separated scope. The server checks the launch profile for that subject on each request. Keep the listener on loopback. Terminate remote TLS at a trusted proxy, preserve the Origin header and disable credential logging. Never put keys or tokens in YAML.

For a remote upstream, add this entry under `upstreams` and grant `mcp.remote.lookup` to the desired profile. Set its separate bearer token in the gateway environment. The exact destination host must be listed. Remote URLs require HTTPS. Redirects, URL credentials and query strings are unsupported.

```yaml
  remote:
    transport: http
    url: https://tools.example/mcp
    allowed_hosts: [tools.example]
    token_env: LOOKUP_TOKEN
    read_only: [lookup]
    timeout: 5
```
