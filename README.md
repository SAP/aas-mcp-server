[![REUSE status](https://api.reuse.software/badge/github.com/SAP/aas-mcp-server)](https://api.reuse.software/info/github.com/SAP/aas-mcp-server)

# AAS MCP Server

## About this project
> OpenAPI-to-MCP bridge for Asset Administration Shell (AAS) APIs

An AAS MCP adapter that exposes configured Asset Administration Shell APIs as Model Context Protocol tools, enabling LLM agents to interact with any AAS-compliant backend.

[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)

## Requirements and Setup

### Prerequisites

1. **AAS OpenAPI Specifications** - the IDTA Part 2 API specs from the git tags of [admin-shell-io/aas-specs-api](https://github.com/admin-shell-io/aas-specs-api), bundled into one file per API (needs git, perl and Node.js for `npx`)
2. **AAS Backend Server** - [SAP BNAC AAS Server](https://www.sap.com/germany/products/business-network/asset-collaboration.html), [Eclipse BaSyx](https://github.com/eclipse-basyx), [FA³ST Service](https://github.com/FraunhoferIOSB/FAAAST-Service), etc.
3. **Python 3.12+** OR **Docker**

### Setup

1. **Get AAS Specifications**:
   ```bash
   TAG=v3.2.0
   SPEC=AssetAdministrationShellRepositoryServiceSpecification/V3.2_SSP-001.yaml

   # 1. Clone the tag (a throwaway copy, step 2 edits it)
   git clone -q --depth 1 --branch "$TAG" \
     https://github.com/admin-shell-io/aas-specs-api "aas-specs-api-$TAG"

   # 2. v3.1.x only (no-op for v3.2.0): use the shared schemas of the same tag
   #    instead of fetching them from SwaggerHub
   find "aas-specs-api-$TAG" -name '*.yaml' -exec perl -pi -e \
     's#https://api\.swaggerhub\.com/domains/Plattform_i40/(Part1-MetaModel-Schemas|Part2-API-Schemas)/V[0-9.]+#../$1/openapi.yaml#g' {} +

   # 3. Bundle into one self-contained file
   mkdir -p "specs/$TAG/$(dirname "$SPEC")"
   npx -y @redocly/cli@1.25.0 bundle "aas-specs-api-$TAG/$SPEC" -o "specs/$TAG/$SPEC"
   ```

   Repeat step 3 with `SPEC` set to the file of each other component, e.g.
   `SubmodelRepositoryServiceSpecification/V3.2_SSP-001.yaml`,
   `AssetAdministrationShellRegistryServiceSpecification/V3.2_SSP-001.yaml`,
   `SubmodelRegistryServiceSpecification/V3.2_SSP-001.yaml`,
   `ConceptDescriptionRepositoryServiceSpecification/V3.2_SSP-001.yaml` or
   `DiscoveryServiceSpecification/V3.2_SSP-001.yaml`.
   The file names carry the minor version only (`V3.2_SSP-001.yaml` for all
   v3.2.x tags), so the tag goes into the folder name. Available tags:
   `git ls-remote --tags https://github.com/admin-shell-io/aas-specs-api`.

2. **Create config.yaml** (copy from config.yaml.template):
   ```yaml
   components:
     aas-repo:
       official_spec: specs/v3.2.0/AssetAdministrationShellRepositoryServiceSpecification/V3.2_SSP-001.yaml
       curation:
         allowlist:
           - [get, "*"]  # All GET operations (wildcard)
           - [post, /shells]
   ```

3. **Run**:
   ```bash
   # Docker (recommended) — pulls the pre-built image from GitHub Container Registry
   docker run \
     -v $(pwd)/config.yaml:/app/config/config.yaml \
     -v $(pwd)/specs:/app/config/specs \
     -e AAS_COMPONENT=aas-repo \
     -e AAS_BASE_URL=http://your-backend:8080 \
     -i ghcr.io/sap/aas-mcp-server:latest

   # Or install locally
   pip install -e .
   aas-mcp-server --component aas-repo --base-url http://localhost:8080 --config config.yaml
   ```

   The image is published as multi-arch (`linux/amd64`, `linux/arm64`) at
   [`ghcr.io/sap/aas-mcp-server`](https://github.com/SAP/aas-mcp-server/pkgs/container/aas-mcp-server).
   Available tags: `latest`, `<major>.<minor>` (e.g. `0.1`), and `<version>` (e.g. `0.1.0`).
   No login is needed — the package is public.

## Configuration

### Basic (Official Spec Only)

```yaml
components:
  aas-repo:
    official_spec: specs/aas-repo-spec.yaml
```

### Filtered (Implementation-Specific)

Filter to only endpoints your backend supports:

```yaml
components:
  aas-repo:
    official_spec: specs/aas-repo-official.yaml
    implementation_spec: specs/aas-supported-endpoints.yaml
```

Result: Only endpoints in **both** specs are exposed (intersection).

### With Curation (Wildcards Supported)

Control which operations are exposed using wildcards:

```yaml
components:
  aas-repo:
    official_spec: specs/aas-repo-spec.yaml
    curation:
      allowlist:
        # Specific operations
        - [get, /shells]
        - [post, /shells]
        
        # Wildcards
        - [get, "*"]          # All GET operations on any path
        - ["*", /shells]      # All methods on /shells path
        - ["*", "*"]          # All methods on all paths (use with caution!)
        
      aliases:
        GetAllAssetAdministrationShells: list_shells
        PostAssetAdministrationShell: create_shell
```

See [config.yaml.template](config.yaml.template) for complete options.

## MCP Client Configuration

The same `aas-mcp-server` binary works with all MCP-compatible clients — the server
logic is identical, only the config format differs per client. Full examples for all
clients are available in [client_config_examples.txt](client_config_examples.txt).

### Claude Desktop

Edit `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS)
or `%APPDATA%\Claude\claude_desktop_config.json` (Windows).
See [claude_desktop_config.example.json](claude_desktop_config.example.json) for
the full four-component example.

```json
{
  "mcpServers": {
    "aas-repo": {
      "command": "aas-mcp-server",
      "args": [
        "--component", "aas-repo",
        "--base-url", "http://localhost:8080",
        "--config", "/path/to/your/config.yaml"
      ],
      "env": { "LOG_LEVEL": "INFO" }
    }
  }
}
```


### Claude CLI (Claude Code)

```bash
claude mcp add aas-repo \
  --env LOG_LEVEL=INFO \
  -- aas-mcp-server \
     --component aas-repo \
     --base-url http://localhost:8080 \
     --config /path/to/your/config.yaml
```

Scope options: `--scope local` (default, current project), `--scope user` (all projects),
`--scope project` (shared with team via `.mcp.json`).

### OpenCode

Add to `opencode.json` in your project root:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "aas-repo": {
      "type": "local",
      "command": [
        "aas-mcp-server",
        "--component", "aas-repo",
        "--base-url", "http://localhost:8080",
        "--config", "/path/to/your/config.yaml"
      ],
      "enabled": true,
      "environment": { "LOG_LEVEL": "INFO" }
    }
  }
}
```

See [client_config_examples.txt](client_config_examples.txt) for all four components,
authentication setup, and write-mode configuration for every client.

## Docker Usage

The pre-built image is published to GitHub Container Registry at
`ghcr.io/sap/aas-mcp-server` (multi-arch `linux/amd64` + `linux/arm64`, SBOM
and build-provenance attested). The examples below use `:latest`; pin to a
specific version (`:0.1.0`) or minor line (`:0.1`) for reproducible deployments.

### Basic (stdio — local use, no auth)

```bash
docker run \
  -v $(pwd)/config.yaml:/app/config/config.yaml \
  -v $(pwd)/specs:/app/config/specs \
  -e AAS_COMPONENT=aas-repo \
  -e AAS_BASE_URL=http://your-backend:8080 \
  -i ghcr.io/sap/aas-mcp-server:latest
```

### HTTP Transport with OAuth 2.1

For remote deployments where MCP clients connect over the network:

```bash
docker run \
  --network your-docker-network \
  -v $(pwd)/config.yaml:/app/config/config.yaml \
  -v $(pwd)/specs:/app/config/specs \
  -e AAS_COMPONENT=aas-repo \
  -e AAS_BASE_URL=http://your-backend:8080 \
  -e MCP_TRANSPORT=streamable-http \
  -e MCP_HOST=0.0.0.0 \
  -e MCP_PORT=8000 \
  -e OAUTH_ISSUER_URL=https://your-idp/realms/your-realm \
  -e OAUTH_CLIENT_ID=your-client-id \
  -e OAUTH_CLIENT_SECRET=your-client-secret \
  -e OAUTH_SERVER_BASE_URL=http://localhost:8000 \
  -p 8000:8000 \
  ghcr.io/sap/aas-mcp-server:latest
```

For Docker Compose and Kubernetes probes, see [Health Checks](#health-checks).

Register with an MCP client (example using Claude CLI):

```bash
claude mcp add aas-repo \
  --transport http \
  --scope user \
  --client-id your-oauth-client-id \
  http://localhost:8000/mcp
```

### Custom Config Path

```bash
docker run \
  -v $(pwd)/my-config.yaml:/custom/config.yaml \
  -v $(pwd)/specs:/custom/specs \
  -e CONFIG_PATH=/custom/config.yaml \
  -e AAS_COMPONENT=aas-repo \
  -e AAS_BASE_URL=http://your-backend:8080 \
  -i ghcr.io/sap/aas-mcp-server:latest
```

## Outbound AAS Request Headers

Set `AAS_HTTP_HEADERS` to a JSON object to add static headers to every request
that an MCP tool sends to the AAS backend. For example, configure tenant and
routing headers in Docker with shell-safe single quotes:

```bash
-e 'AAS_HTTP_HEADERS={"X-Tenant-ID":"tenant-a","X-Route":"internal"}'
```

Each header name and value must be a JSON string. The server rejects malformed
JSON, non-object values, and `Authorization` or `Accept` header names
(case-insensitively). `Authorization` remains controlled by the backend
authentication strategy, and `Accept` remains `application/json`.

Header values can be sensitive. Protect `AAS_HTTP_HEADERS` as configuration
secret material: do not commit values, avoid exposing them in command history,
and prefer your deployment platform's secret/config injection mechanism when
appropriate.

### Forward selected inbound HTTP headers

Set `AAS_FORWARD_HEADERS` to a JSON array of header names to pass an
operator-approved header from each HTTP MCP request to the AAS backend. For
example, an HTTP client can supply its own subscription key while the server
keeps a static fallback:

```bash
-e 'AAS_HTTP_HEADERS={"X-Subscription-Key":"deployment-default"}' \
-e 'AAS_FORWARD_HEADERS=["X-Subscription-Key"]'
```

Names match case-insensitively. A forwarded value overrides the matching
`AAS_HTTP_HEADERS` value for that request; when the client omits the header,
the static value remains in effect. The feature applies only to HTTP MCP
requests—stdio and other calls without an HTTP request context forward no
headers.

The allowlist rejects server-managed, credential, routing, hop-by-hop, and
proxy-identity headers, including `Authorization`, `Accept`, `Cookie`, `Host`,
`Content-Length`, `Forwarded`, `X-Forwarded-*`, and `X-Real-IP`. Never log or
commit user header values. Allowlist only headers appropriate for your access
model and protect the MCP HTTP endpoint with authentication.

### Claude Code HTTP client with a user subscription key

For a remote HTTP MCP server, keep the user-specific value in the local
client environment rather than source control. The `${AAS_SUBSCRIPTION_KEY}`
reference below is resolved by Claude Code when it connects; use single quotes
so the shell does not expand it while registering the server.

```bash
export AAS_SUBSCRIPTION_KEY='replace-with-your-user-specific-secret'

claude mcp add aas-repo \
  --transport http \
  --scope user \
  --header 'X-Subscription-Key: ${AAS_SUBSCRIPTION_KEY}' \
  http://localhost:8000/mcp
```

This is client-to-MCP input. The server forwards it to the backend only when
its operator has set `AAS_FORWARD_HEADERS=["X-Subscription-Key"]`; otherwise
it is omitted. Do not commit the secret or this export value.

## OAuth 2.1 Authorization

The server supports OAuth 2.1 + PKCE for HTTP transports. When enabled, the
server validates inbound Bearer tokens and forwards them to the AAS backend.

### Environment variables

| Variable | Required | Description |
|---|---|---|
| `OAUTH_ISSUER_URL` | Yes (to enable) | OIDC provider issuer URL. Auth is disabled when not set. |
| `OAUTH_CLIENT_ID` | Yes | Client ID of the application registered at the upstream IdP. |
| `OAUTH_CLIENT_SECRET` | Recommended | Client secret from the IdP app registration. |
| `OAUTH_SERVER_BASE_URL` | Required for Docker | Public URL of the MCP server as seen by clients. Required when `MCP_HOST=0.0.0.0`. |
| `OAUTH_AUDIENCE` | Recommended | Expected `aud` claim in tokens. |
| `OAUTH_REQUIRED_SCOPES` | Optional | Comma-separated scopes requested from the IdP during the PKCE flow, e.g. `aas:read,aas:write`. |
| `OAUTH_SESSION_STORE_URL` | Optional | External store for OAuth session state. Supports `redis://`, `rediss://`, `postgresql://`. Defaults to in-memory (state lost on restart). |
| `MCP_RATE_LIMIT_PER_MINUTE` | Optional | Max requests per client per minute. Default: 60. |
| `AUDIT_LOG_ENABLED` | Optional | Emit a structured JSON audit event per tool call (see [Audit Logging](#audit-logging)). Default: `false`. |
| `LOG_FORMAT` | Optional | `text` (default) or `json` (one JSON object per line). Both carry the trace context when there is one (see [Log correlation](#log-correlation)). |
| `AAS_VALIDATE_OUTPUT` | Optional | Validate tool outputs against generated OpenAPI schemas. Default: `true`; set to `false` to advertise a permissive output schema and avoid validation overhead for large nested AAS responses. |

### How it works

The server acts as an OAuth 2.1 Authorization Server via FastMCP's `OIDCProxy`. It exposes a standard PKCE flow that proxies to your upstream IdP. MCP clients (Claude CLI, OpenCode, etc.) register via Dynamic Client Registration and complete a browser-based PKCE flow automatically.

The validated Bearer token is forwarded to the AAS backend on every outbound request. For advanced backend auth scenarios (token exchange, client credentials, or no auth), see [docs/backend-auth.md](docs/backend-auth.md).

## Audit Logging

Set `AUDIT_LOG_ENABLED=true` to record every MCP tool call as one JSON object per line. Audit logging is off by default and adds nothing when unset.

Events are plain JSON lines, so any collector (Fluentd, Vector, Loki, CloudWatch, `docker logs`, ...) can ingest them. On HTTP transports they are written to **stdout**. On the `stdio` transport, stdout carries the MCP protocol, so they are written to **stderr** instead.

```json
{"event":"tool_call","timestamp":"2026-11-19T10:15:02.481+00:00","component":"aas-repo","tool":"PutAssetAdministrationShellById","operation":"PUT /shells/{aasIdentifier}","access":"write","resource_id":{"aasIdentifier":"aHR0cHM6Ly9leGFtcGxlLmNvbS9hYXMvMQ"},"subject":"user-123","source":"mcp-client-id","trace_id":"4bf92f3577b34da6a3ce929d0e0e4736","outcome":"success","duration_ms":41.7}
```

| Field | Description |
|-------|-------------|
| `event` | Always `tool_call`. |
| `timestamp` | UTC, ISO 8601 with milliseconds. |
| `component` | Component this server exposes (e.g. `aas-repo`). |
| `tool` | MCP tool name the client called. |
| `operation` | Backend operation as `METHOD /path/template`. Placeholders are not filled in. `null` for tools outside the curated surface. |
| `access` | `read`, or `write` for POST/PUT/PATCH/DELETE. |
| `resource_id` | Path identifiers of the call (e.g. `aasIdentifier`, `submodelIdentifier`), or `null`. |
| `subject` | `sub` claim of the caller's access token, or `null` without OAuth. |
| `source` | OAuth client id of the MCP client, or `null`. |
| `trace_id` | W3C trace id of the tool call's OpenTelemetry span (see [OpenTelemetry Tracing](#opentelemetry-tracing)), or `null` when there is no trace context. |
| `outcome` | `success`, `denied` (rate limited, tool not exposed, or backend 401/403), or `error`. |
| `duration_ms` | Time spent handling the call. |
| `status_code` | Backend HTTP status, present when the backend returned an error. |
| `reason` | `RateLimitError` or `NotFoundError`, present for denials that never reached the backend. |
| `error_type` | Exception class name for other errors. |

Events never contain request or response bodies, query values, token values or error messages.

## OpenTelemetry Tracing

The server can export distributed traces over OTLP to any OpenTelemetry-compatible backend (an OTel Collector, Jaeger, Tempo, Honeycomb, Datadog, Elastic, ...). Tracing is off by default and costs nothing when unset.

The Docker image already includes the tracing dependencies, so there you only set the standard `OTEL_*` variables:

```bash
docker run \
  -e OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318 \
  -e OTEL_SERVICE_NAME=aas-mcp-server-aas-repo \
  ...
```

For a pip install, add the optional extra first:

```bash
pip install 'aas-mcp-server[otel]'

export OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
export OTEL_SERVICE_NAME=aas-mcp-server-aas-repo   # optional, default: aas-mcp-server
```

Tracing turns on when `OTEL_EXPORTER_OTLP_ENDPOINT` or `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` is set. `OTEL_SDK_DISABLED=true` or `OTEL_TRACES_EXPORTER=none` keep it off. The exporter reads the other standard variables (`OTEL_EXPORTER_OTLP_HEADERS`, `..._TIMEOUT`, `..._COMPRESSION`, `OTEL_RESOURCE_ATTRIBUTES`, ...) as usual. The extra (and the Docker image) ships the OTLP/HTTP exporter; for `OTEL_EXPORTER_OTLP_PROTOCOL=grpc`, also install `opentelemetry-exporter-otlp-proto-grpc`.

Each tool call produces:

| Span | Kind | Source | Key attributes |
|------|------|--------|----------------|
| `tools/call <tool>` | SERVER | FastMCP | `mcp.method.name`, `gen_ai.tool.name`, session and auth attributes |
| `GET`, `PUT`, ... (child) | CLIENT | this server | `http.request.method`, `url.full` (without query), `server.address`, `server.port`, `http.response.status_code`, `error.type` |

The W3C `traceparent`/`tracestate` headers are injected into every request to the AAS backend, so a traced backend continues the same trace. A `traceparent` the MCP client sends in the request `_meta` becomes the parent of the tool span (FastMCP behaviour).

With [audit logging](#audit-logging) on, each audit event carries the same trace id in `trace_id`, so an audit line can be looked up in the tracing backend.

### Log correlation

Application log records carry the trace context too. Inside a traced tool call, each record gets the W3C `trace_id` and `span_id` of the active span (the tool span, or the backend request span while that request runs). The ids also come through when tracing is off but the MCP client sends a `traceparent`. With no trace context, the output is the same as before.

`LOG_FORMAT=text` (default) appends the ids to the line:

```text
2026-11-23 11:38:41,278 INFO aas_mcp_server.http_client: ... trace_id=4bf92f3577b34da6a3ce929d0e0e4736 span_id=00f067aa0ba902b7
```

`LOG_FORMAT=json` writes one JSON object per line for log collectors, with `trace_id`/`span_id` set to `null` outside a trace:

```json
{"timestamp":"2026-11-23T11:38:41.278+00:00","level":"INFO","logger":"aas_mcp_server.http_client","message":"...","trace_id":"4bf92f3577b34da6a3ce929d0e0e4736","span_id":"00f067aa0ba902b7"}
```

An exception adds an `exception` field with the traceback. Logs still go to stderr, so the `stdio` transport stays protocol-clean. A log line, its audit event and its trace can be joined on `trace_id`.

In JSON mode every log line is JSON, including FastMCP's own logs (which otherwise use their own Rich handler) and, on the HTTP transports, uvicorn's server and access logs. Records written inside a tool call, FastMCP's included, carry the call's `trace_id`/`span_id`. In text mode, FastMCP and uvicorn keep their usual output.

Spans go only to the OTLP endpoint and never to stdout, so the `stdio` transport stays protocol-clean. Spans carry no request or response bodies, query values, headers or exception messages.

## OpenTelemetry Metrics

The server can also export metrics over OTLP. Like tracing, metrics are off by default, cost nothing when unset, and use the same `otel` extra (already in the Docker image).

Metrics turn on when `OTEL_EXPORTER_OTLP_ENDPOINT` or `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` is set. The shared `OTEL_EXPORTER_OTLP_ENDPOINT` therefore enables both traces and metrics; set `OTEL_METRICS_EXPORTER=none` (or `OTEL_TRACES_EXPORTER=none`) to keep one of them off. `OTEL_SDK_DISABLED=true` turns both off. The export interval comes from `OTEL_METRIC_EXPORT_INTERVAL` (default 60 s), and `OTEL_EXPORTER_OTLP_METRICS_PROTOCOL` / `..._HEADERS` / `..._TIMEOUT` work as usual.

| Metric | Type | Unit | Attributes |
|--------|------|------|------------|
| `mcp.server.operation.duration` | Histogram | s | `mcp.method.name`, `gen_ai.tool.name` (tool calls to a registered tool), `error.type` (failures) |
| `http.client.request.duration` | Histogram | s | `http.request.method`, `server.address`, `server.port`, `http.response.status_code`, `error.type` |
| `aas_mcp.backend_token.cache.lookups` | Counter | `{lookup}` | `aas_mcp.backend_auth.strategy` (`token_exchange`, `client_credentials`), `aas_mcp.cache.result` (`hit`, `miss`) |
| `aas_mcp.rate_limit.rejections` | Counter | `{request}` | `mcp.method.name` |

The first two follow the OpenTelemetry semantic conventions for MCP and HTTP clients, with the bucket boundaries those conventions recommend. A histogram's count is the number of requests, so tool call throughput and error rate come from `mcp.server.operation.duration` (filter on `error.type`), and backend latency and error rate from `http.client.request.duration`.

`error.type` is the backend status code for HTTP errors (`"500"`), `RateLimitError` or `NotFoundError` for denials, and otherwise the root cause's exception class. Attributes never contain URLs, AAS identifiers, token subjects, client ids or error messages, so their cardinality stays low. `gen_ai.tool.name` is only set when the server has a tool with the requested name: a call to a made-up name is still counted (with `error.type=NotFoundError`, or `RateLimitError` if it was rejected first), but the name itself is left out, so clients cannot create new series. Like spans, metrics go only to the OTLP endpoint and never to stdout.

## Health Checks

With the `http`, `sse` and `streamable-http` transports the server answers two plain HTTP endpoints for Docker, Kubernetes and load balancers. The stdio transport has no port, so it has neither.

| Endpoint | Answers | Use as |
|----------|---------|--------|
| `GET /health` | `200 {"status":"ok"}` as soon as the server accepts connections. The port only opens once the spec is loaded and the tools are registered. | Liveness and startup probe |
| `GET /ready` | `200 {"status":"ok"}` when the AAS backend answers the readiness check, otherwise `503 {"status":"unavailable"}`. | Readiness probe, `depends_on: condition: service_healthy` |

Keep the two apart: `/health` does not depend on the backend, so a backend outage takes the server out of rotation via `/ready` without getting the container restarted.

The endpoints sit outside the MCP layer. A probe opens no MCP session and creates no audit events, metrics or traces, and the rate limit does not apply. They need no token when OAuth is enabled, since probes carry none, and they return only the status, nothing about the configuration or the backend.

**Backend check.** For `/ready` the server sends `GET <AAS_BASE_URL><AAS_READY_CHECK_PATH>` to the backend. By default that is `GET /description`, which every AAS API service defines (Part 2). The server is ready when the backend answers `200`, `401` or `403`. The check sends no Authorization header (only the static `AAS_HTTP_HEADERS`), so a backend that wants a token answers 401 or 403. Any other answer makes the server unready, as do a timeout and a connection error. Only the status counts: the check doesn't read the response body. A 404 usually means a wrong `AAS_BASE_URL`. The result is cached for 5 seconds, so frequent probes reach the backend at most once in that time. The server logs a warning when the backend stops being ready and an info line when it is back, not on every probe.

A backend that doesn't serve `/description`, such as SAP BNAC, needs `AAS_READY_CHECK_PATH` set to a path it does serve, e.g. `/shells?limit=1` for an AAS repository or `/submodels?limit=1` for a submodel repository.

| Variable | Default | Description |
|----------|---------|-------------|
| `AAS_READY_CHECK_PATH` | `/description` | Backend path for the readiness check, relative to `AAS_BASE_URL`. Must start with `/` and may include a query string. |
| `AAS_READY_CHECK_TIMEOUT` | `2` | Seconds the whole backend request of the readiness check may take, from connecting to the status line and headers. Keep it below the probe's own timeout. |

**Logs.** Probes don't show up in the logs: their uvicorn access log lines and the backend request of `/ready` are dropped. With `LOG_LEVEL=DEBUG` they are kept, to check that a probe reaches the server.

### Docker Compose

The image has no curl or wget. Use the `healthcheck` subcommand instead: it calls `/health` (or `/ready` with `--ready`) on `MCP_HOST`:`MCP_PORT` and exits `0` when the answer is `200`, otherwise `1`. A wildcard `MCP_HOST` such as `0.0.0.0` is checked on loopback, and `HTTP_PROXY` is ignored. `--host`, `--port` and `--timeout` (default 3 seconds) override the defaults.

```yaml
services:
  aas-repo-mcp:
    image: ghcr.io/sap/aas-mcp-server:latest
    environment:
      AAS_COMPONENT: aas-repo
      AAS_BASE_URL: http://aas-env:8081
      MCP_TRANSPORT: streamable-http
      MCP_HOST: 0.0.0.0
      MCP_PORT: 8000
    volumes:
      - ./config.yaml:/app/config/config.yaml:ro
      - ./specs:/app/config/specs:ro
    healthcheck:
      test: ["CMD", "aas-mcp-server", "healthcheck", "--ready"]
      interval: 10s
      timeout: 5s
      start_period: 30s
      retries: 3
```

With this, `docker compose up --wait` and `depends_on: { aas-repo-mcp: { condition: service_healthy } }` wait until the server is ready to use. Docker Compose only reports an unhealthy container and never restarts it, but Docker Swarm and tools such as autoheal do. There, use `healthcheck` without `--ready`, or a backend outage restarts the server.

The image itself defines no `HEALTHCHECK`, because its default transport is stdio.

### Kubernetes

The pod needs the same settings and files as the Compose service above. Here `config.yaml` comes from a ConfigMap and the specs from a volume; use whatever volume type holds your specs.

```yaml
containers:
  - name: aas-repo-mcp
    image: ghcr.io/sap/aas-mcp-server:latest
    env:
      - { name: AAS_COMPONENT, value: aas-repo }
      - { name: AAS_BASE_URL, value: "http://aas-env:8081" }
      - { name: MCP_TRANSPORT, value: streamable-http }
      - { name: MCP_HOST, value: 0.0.0.0 }
      - { name: MCP_PORT, value: "8000" }
    ports:
      - containerPort: 8000
    volumeMounts:
      - { name: config, mountPath: /app/config/config.yaml, subPath: config.yaml, readOnly: true }
      - { name: specs, mountPath: /app/config/specs, readOnly: true }
    startupProbe:
      httpGet: { path: /health, port: 8000 }
      periodSeconds: 2
      failureThreshold: 30
    livenessProbe:
      httpGet: { path: /health, port: 8000 }
      periodSeconds: 10
    readinessProbe:
      httpGet: { path: /ready, port: 8000 }
      periodSeconds: 10
      timeoutSeconds: 3
volumes:
  - name: config
    configMap: { name: aas-repo-mcp-config }
  - name: specs
    persistentVolumeClaim: { claimName: aas-specs }
```

## Supported Components

- `aas-repo` - Asset Administration Shell Repository
- `submodel-repo` - Submodel Repository  
- `aas-registry` - AAS Registry
- `submodel-registry` - Submodel Registry
- `concept-description-repo` - Concept Description Repository
- `aas-discovery` - AAS Discovery Service

## Testing

Run tests:
```bash
# Unit tests only
tests/run_tests.sh

# With integration tests (requires backend on port 8081)
tests/run_tests.sh --integration
```

## Support, Feedback, Contributing

This project is open to feature requests/suggestions, bug reports etc. via [GitHub issues](https://github.com/SAP/aas-mcp-server/issues). Contribution and feedback are encouraged and always welcome. For more information about how to contribute, the project structure, as well as additional contribution information, see our [Contribution Guidelines](CONTRIBUTING.md).

## Security / Disclosure

- **Read-only by default** - Write operations disabled unless `--enable-writes`
- **Allowlist-based** - Only explicitly allowed operations exposed
- **Wildcard patterns** - `[get, "*"]`, `["*", /path]`, `["*", "*"]`
- **Pagination limits** - Max 100 items per request

If you find any bug that may be a security problem, please follow our instructions at [in our security policy](https://github.com/SAP/aas-mcp-server/security/policy) on how to report it. Please do not create GitHub issues for security-related doubts or problems.

## How It Works

When the server starts, it processes the OpenAPI specification through a pipeline before handing it to FastMCP:

1. **Load** — reads the spec file and applies any overlay (rename, add descriptions, etc.)
2. **Flatten** — resolves `$ref` inheritance chains and merges `allOf` compositions into flat schemas. This is necessary because the official IDTA AAS spec uses multi-level `allOf` + `$ref` inheritance (e.g. `AssetAdministrationShell` → `Identifiable` → `Referable`). Without flattening, FastMCP only sees the properties defined directly on the schema and misses all inherited fields like `id`, `modelType`, and `assetInformation`. Circular references are handled by keeping a `$ref` pointer at the cycle point instead of recursing infinitely.
3. **Curate** — applies the allowlist to filter paths, enforces read-only mode, applies operation ID aliases, and caps pagination limits.
4. **Prune** — removes `components/schemas` entries that are no longer reachable from any remaining path. This prevents FastMCP's schema validator from processing circular schemas that belonged to paths filtered out in the previous step, which would otherwise cause it to hang.
5. **Generate** — FastMCP generates MCP tools from the processed spec and wires them to the HTTP client.

> **Note on `allOf` merging:** When multiple `allOf` elements define the same non-property keyword (e.g. `description`, `additionalProperties`), the first value is kept. This is safe for the standard IDTA AAS spec but may produce weaker validation constraints on specs with conflicting allOf-level keywords.

## Troubleshooting

### "Configuration file not found"

**Provide config via**:
- `--config /path/to/config.yaml`
- `CONFIG_PATH` environment variable
- Default: `/app/config/config.yaml`

### "official_spec file not found"

**Check**:
- Paths in config.yaml are correct
- Specs are mounted next to the config (Docker): `-v $(pwd)/specs:/app/config/specs`; relative paths are resolved from the config file's directory

### "External or non-local reference not supported"

The spec still references schemas outside the file (SwaggerHub URLs or
`../Part2-API-Schemas/openapi.yaml`). Bundle it first, see
[Setup](#setup), step 1.

### OAuth / HTTP Transport

#### "Got new credentials, but server rejected them on reconnect"

Token validation is failing inside the container. Check the container logs:

```bash
docker logs <container-id> 2>&1 | grep -E "OIDCProxy|401|ERROR"
```

**Common causes:**

**1. Missing OAUTH_CLIENT_ID or OAUTH_CLIENT_SECRET**

The server now uses OIDCProxy, which requires a client registered at your upstream IdP. Both `OAUTH_CLIENT_ID` and `OAUTH_CLIENT_SECRET` must be set:

```bash
-e OAUTH_CLIENT_ID=your-client-id \
-e OAUTH_CLIENT_SECRET=your-client-secret \
```

**2. Hostname not resolvable inside the Docker container**

Your IdP hostname (e.g. `keycloak.example.localhost`) may resolve on your host
machine but not inside the Docker container. Verify:

```bash
docker exec <container-id> python3 -c \
  "import socket; print(socket.gethostbyname('your-idp-hostname'))"
```

If it fails, add the hostname with `--add-host`:

```bash
# Find the IP your IdP resolves to on the host
python3 -c "import socket; print(socket.gethostbyname('your-idp-hostname'))"

# Add it to the container
docker run --add-host your-idp-hostname:<ip> ...
```

If your setup uses an nginx reverse proxy container, use the **proxy** container's
IP — not the IdP container's IP directly. The proxy listens on port 80 and routes
by hostname; the IdP container typically only listens on a high port (e.g. 8080)
and does not accept plain-hostname requests on port 80.

```bash
# Find all container names and IPs on your network
docker network inspect your-network | python3 -c "
import sys, json
data = json.load(sys.stdin)
for c in data[0].get('Containers', {}).values():
    print(c['Name'], c.get('IPv4Address'))
"
# Use the proxy container's IP (e.g. nginx-proxy), not the IdP container's IP

docker run --add-host your-idp-hostname:<proxy-ip> ...
```

To verify the hostname resolves AND reaches the IdP from inside the container:

```bash
docker exec <container-id> python3 -c "
import urllib.request
resp = urllib.request.urlopen('https://your-idp-hostname/.well-known/openid-configuration', timeout=5)
print('OIDC discovery status:', resp.status)
"
```

**3. `resource` URL mismatch (`0.0.0.0` vs `localhost`)**

When `MCP_HOST=0.0.0.0`, the server's protected resource metadata advertises
`http://0.0.0.0:8000/mcp` as its URL, which doesn't match `http://localhost:8000/mcp`
that the MCP client registered. Set `OAUTH_SERVER_BASE_URL` to the public-facing URL:

```bash
-e OAUTH_SERVER_BASE_URL=http://localhost:8000
```

Verify the metadata is correct before registering with your MCP client:

```bash
curl -s http://localhost:8000/.well-known/oauth-protected-resource/mcp \
  | python3 -m json.tool
# "resource" must exactly match the URL you pass to your MCP client
```

**4. Wrong Docker network**

The container must be on the same network as your AAS backend and IdP:

```bash
# List container networks
docker ps --format "{{.Names}}\t{{.Networks}}"

# Use the correct network
docker run --network correct-network-name ...
```

#### "Not Found" when browser opens for authentication

The MCP client constructed the authorization URL using the wrong endpoint. This
happens when the server's `/.well-known/oauth-authorization-server` returns 404
(expected — this server is a pure resource server) and the client falls back
incorrectly. Ensure `--client-id` is passed when registering the server
(example using Claude CLI):

```bash
claude mcp add aas-repo \
  --transport http \
  --scope user \
  --client-id your-oauth-client-id \
  http://localhost:8000/mcp
```

#### MCP tool succeeds but AAS backend returns 401

The MCP server accepted the token but the backend rejected it. This is a
different failure from the MCP server itself returning 401.

**Symptom:** An MCP tool call returns something like:
```
Error calling tool 'list_shells': HTTP error 401:
```

**Check the MCP server logs for the outbound request:**

```bash
docker logs <container-id> 2>&1 | grep -A3 "send_request_headers\|aas-env\|GET /shells"
```

Look at the `headers` line. If `authorization` is absent, token forwarding
is not working.

**Common causes:**

**a. FastMCP version changed `get_http_headers()` behaviour**

FastMCP ≥3.3 explicitly excludes `authorization` from `get_http_headers()`.
The server uses `BearerTokenAuth` (a custom `httpx2.Auth` class) to work around
this. If you see the header missing, verify you are running the current image:

```bash
docker exec <container-id> python3 -c "
from aas_mcp_server.http_client import BearerTokenAuth
print('BearerTokenAuth present — token forwarding is correct')
"
```

**b. Spring Security `issuer-uri` mismatch**

Spring Security validates the `iss` claim in the token with exact string
matching. If the MCP server was configured with
`OAUTH_ISSUER_URL=http://keycloak.localhost/realms/aas` but the AAS
backend has `issuer-uri: http://keycloak:8080/realms/aas`, Spring rejects
the token even though it is from the same Keycloak.

Decode the token to check the `iss` claim:

```bash
TOKEN=<your-token>
python3 -c "
import base64, json
payload = '$TOKEN'.split('.')[1]
payload += '=' * (4 - len(payload) % 4)
print('iss:', json.loads(base64.urlsafe_b64decode(payload)).get('iss'))
"
```

The `iss` value must exactly match the `issuer-uri` in the AAS backend's
Spring Security config. Set `OAUTH_ISSUER_URL` to whichever value the AAS
backend expects.

#### Manually testing the full token chain

To reproduce and isolate failures before involving an MCP client:

```bash
# 1. Get a token (replace with your provider's token endpoint)
TOKEN=$(curl -s -X POST \
  "https://your-idp/realms/your-realm/protocol/openid-connect/token" \
  -d "grant_type=password&client_id=your-client&username=user&password=pass&scope=openid" \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])")

# 2. Decode the token claims
python3 -c "
import base64, json
payload = '$TOKEN'.split('.')[1]
payload += '=' * (4 - len(payload) % 4)
c = json.loads(base64.urlsafe_b64decode(payload))
print('iss:', c.get('iss'))
print('aud:', c.get('aud'))
print('scope:', c.get('scope'))
"

# 3. Call the MCP server — should return 200
curl -s -o /dev/null -w "%{http_code}" \
  -X POST http://localhost:8000/mcp \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"test","version":"1"}},"id":1}'
```

## Code of Conduct

We as members, contributors, and leaders pledge to make participation in our community a harassment-free experience for everyone. By participating in this project, you agree to abide by its [Code of Conduct](https://github.com/SAP/.github/blob/main/CODE_OF_CONDUCT.md) at all times.

## Licensing

Copyright 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors. Please see our [LICENSE](LICENSE) for copyright and license information. Detailed information including third-party components and their licensing/copyright information is available [via the REUSE tool](https://api.reuse.software/info/github.com/SAP/aas-mcp-server).
