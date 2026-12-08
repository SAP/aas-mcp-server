# Backend Authentication Configuration

This document explains how the AAS MCP Server authenticates to the AAS backend, the available strategies, and how to configure them.

---

## Overview

Every outbound request from the MCP server to the AAS backend carries an `Authorization: Bearer <token>` header (or none, depending on the strategy). The server resolves which token to use at request time via a pluggable **backend auth strategy**.

```
MCP Client → AAS MCP Server → AAS Backend (REST API)
                    ↑
             backend auth strategy
             decides what token
             goes here
```

The strategy is controlled exclusively by `BACKEND_AUTH_STRATEGY`. When any backend authentication parameter is configured (`BACKEND_AUTH_CLIENT_ID`, `BACKEND_AUTH_CLIENT_SECRET`, `BACKEND_AUTH_AUDIENCE`, `BACKEND_AUTH_TOKEN_ENDPOINT`, or `BACKEND_AUTH_SCOPE`), `BACKEND_AUTH_STRATEGY` must be set explicitly — the server refuses to start without it. When none of these parameters are configured, the default strategy is `forward`. Inbound OAuth configuration (`OAUTH_CLIENT_ID`, `OAUTH_CLIENT_SECRET`, `OAUTH_ISSUER_URL`) does not affect backend strategy selection.

---

## Strategy selection: how it works

The server resolves the strategy at startup using this rule chain:

```
1. BACKEND_AUTH_STRATEGY set explicitly?  → use it, no further resolution
2. Any backend-specific parameter configured without an explicit strategy?
   (BACKEND_AUTH_CLIENT_ID, BACKEND_AUTH_CLIENT_SECRET, BACKEND_AUTH_AUDIENCE,
    BACKEND_AUTH_TOKEN_ENDPOINT, BACKEND_AUTH_SCOPE)  → startup fails with ValueError
3. No backend-specific parameters set?  → forward (default)
```

`none` is never auto-selected — it must always be set explicitly.

> **Breaking change — explicit strategy required when any backend auth parameter is configured:**
> If any of `BACKEND_AUTH_CLIENT_ID`, `BACKEND_AUTH_CLIENT_SECRET`, `BACKEND_AUTH_AUDIENCE`,
> `BACKEND_AUTH_TOKEN_ENDPOINT`, or `BACKEND_AUTH_SCOPE` is set but `BACKEND_AUTH_STRATEGY` is not,
> the server **refuses to start** with a `ValueError` and an actionable error message. This prevents
> silent misconfiguration: when any backend auth parameter is present, the operator must name the
> intended strategy explicitly.
>
> Inbound OAuth configuration (`OAUTH_CLIENT_ID`, `OAUTH_CLIENT_SECRET`, `OAUTH_ISSUER_URL`)
> is **not** considered here — those are MCP server credentials for inbound client authentication
> and must never trigger backend auth errors.
>
> **Migration:** Set `BACKEND_AUTH_STRATEGY` explicitly:
> - For token exchange (user identity preserved): `BACKEND_AUTH_STRATEGY=token_exchange`
> - For machine-to-machine (service account): `BACKEND_AUTH_STRATEGY=client_credentials`
>
> If you previously relied on `BACKEND_AUTH_AUDIENCE` auto-selecting `token_exchange`, you must now
> set `BACKEND_AUTH_STRATEGY=token_exchange` as well. `BACKEND_AUTH_AUDIENCE` is now also valid
> (optional) for `client_credentials`, so its presence is no longer a reliable discriminator.

The server logs the resolved strategy at startup:

```
DEBUG Backend auth: BACKEND_AUTH_STRATEGY='token_exchange' set explicitly
INFO  Backend auth: token_exchange (RFC 8693) — endpoint=https://idp.example.com/token audience=aas-backend scope=<not set>
```

Or for the default:

```
INFO  Backend auth: forward (default — no backend auth configuration). To use a token-issuing strategy, set BACKEND_AUTH_STRATEGY and the required credentials.
```

---

## Strategies

### `forward` (default)

Forwards the inbound MCP client token to the AAS backend unchanged.

**When to use:** MCP clients and the AAS backend share the same identity provider — the same JWT is accepted by both.

**What to set:** Nothing. This is the default when no credentials are configured.

```bash
# No variables needed — forward is the default
AAS_BASE_URL=https://aas.example.com
```

**How it works:**
- FastMCP validates the inbound Bearer token against the upstream IdP
- The validated token is forwarded as-is to every AAS request
- No token exchange or new token is fetched

---

### `token_exchange`

Exchanges the inbound user token for a new token scoped to the AAS backend audience, via RFC 8693.

**When to use:** MCP clients and the AAS backend use the same IdP but different OAuth audiences. The user authenticates to the MCP server, and the server exchanges that token for one the AAS backend accepts.

**What to set:**

| Variable | Required | Description |
|---|---|---|
| `BACKEND_AUTH_STRATEGY` | Yes | Must be set to `token_exchange` |
| `BACKEND_AUTH_CLIENT_ID` | Yes | Client ID of the MCP server application at the IdP |
| `BACKEND_AUTH_CLIENT_SECRET` | Yes | Client secret of the MCP server application |
| `BACKEND_AUTH_AUDIENCE` | Yes | OAuth client ID of the AAS backend application |
| `BACKEND_AUTH_TOKEN_ENDPOINT` | Yes* | Token endpoint URL of the IdP |
| `BACKEND_AUTH_SCOPE` | No | Space-separated scopes to request in the exchanged token |

*`BACKEND_AUTH_TOKEN_ENDPOINT` can be omitted if `OAUTH_ISSUER_URL` is set — the endpoint is then discovered automatically from the IdP's OIDC metadata document.

**Example:**

```bash
BACKEND_AUTH_STRATEGY=token_exchange
BACKEND_AUTH_CLIENT_ID=mcp-server
BACKEND_AUTH_CLIENT_SECRET=mcp-secret
BACKEND_AUTH_AUDIENCE=aas-backend-client-id
BACKEND_AUTH_TOKEN_ENDPOINT=https://idp.example.com/realms/my-realm/protocol/openid-connect/token
```

**How it works:**
1. MCP client authenticates to the IdP, receives a user JWT
2. User JWT arrives at the MCP server as an inbound Bearer token
3. For each AAS request, the server calls the IdP token endpoint with the user JWT as `subject_token`
4. IdP returns a new token scoped to `BACKEND_AUTH_AUDIENCE`
5. New token is used as the AAS request Authorization header
6. Exchanged tokens are cached per user and refreshed before expiry

---

### `client_credentials`

Fetches a machine-to-machine token from the IdP using a client ID and secret. No user context is involved.

**When to use:** The MCP server authenticates as itself (a service account) to the AAS backend. User identity is not propagated.

**What to set:**

| Variable | Required | Description |
|---|---|---|
| `BACKEND_AUTH_STRATEGY` | Yes | Must be set to `client_credentials` |
| `BACKEND_AUTH_CLIENT_ID` | Yes | Service account client ID |
| `BACKEND_AUTH_CLIENT_SECRET` | Yes | Service account client secret |
| `BACKEND_AUTH_TOKEN_ENDPOINT` | Yes* | Token endpoint URL of the IdP |
| `BACKEND_AUTH_SCOPE` | No | Space-separated scopes to request |
| `BACKEND_AUTH_AUDIENCE` | No | Audience claim to include in the token request (optional; required by some IdPs such as Auth0, SAP IAS) |

*Can be omitted if `OAUTH_ISSUER_URL` is set.

**Example:**

```bash
BACKEND_AUTH_STRATEGY=client_credentials
BACKEND_AUTH_CLIENT_ID=aas-mcp-service
BACKEND_AUTH_CLIENT_SECRET=service-secret
BACKEND_AUTH_TOKEN_ENDPOINT=https://idp.example.com/realms/my-realm/protocol/openid-connect/token
BACKEND_AUTH_SCOPE=aas:read
# BACKEND_AUTH_AUDIENCE is optional — set it only if your IdP requires it
# BACKEND_AUTH_AUDIENCE=aas-backend-client-id
```

**How it works:**
1. At startup the server fetches a token using the OAuth 2.0 client credentials grant (RFC 6749 §4.4)
2. Token is cached and refreshed before expiry
3. Every AAS request uses this single service-account token regardless of which MCP user made the request

---

### `none`

No `Authorization` header is sent to the AAS backend.

**When to use:** The AAS backend has no authentication, uses mTLS at the network layer, or handles auth via a sidecar proxy.

**What to set:**

```bash
BACKEND_AUTH_STRATEGY=none
```

This strategy must be set explicitly — it is never auto-selected.

---

## Token caching and lifetime

Both `token_exchange` and `client_credentials` cache the backend token in memory and reuse it across requests.  The cache avoids hitting the IdP on every backend call.

### How the lifetime is determined

The IdP returns `expires_in` (seconds) in the token response.  The server processes this value as follows:

| Condition | Result |
|---|---|
| `expires_in` absent (field not in response) | Use default lifetime: **300 s** |
| `expires_in` is `true` or `false` (JSON boolean) | Use default lifetime: **300 s** |
| `expires_in` is zero or negative | Use default lifetime: **300 s** (treated as missing metadata, not as an already-expired token; RFC 6749 §5.1 assigns no meaning to these values) |
| `expires_in` exceeds **86 400 s** (24 h) | Use default lifetime: **300 s** (falls back rather than clamping — a value this large is likely a misconfigured IdP and should not produce a near-permanent cache entry) |
| `expires_in` is a valid positive integer ≤ 86 400 | Use the IdP-provided value |

### Expiration buffer

The server refreshes the token **30 seconds before** the stored expiry time (`EXPIRY_BUFFER_SECONDS = 30`).  This avoids handing an about-to-expire token to the AAS backend.

### Summary of constants

| Constant | Value | Description |
|---|---|---|
| Default lifetime | **300 s** (5 min) | Used when `expires_in` is absent, invalid, zero, negative, or above the maximum |
| Maximum accepted lifetime | **86 400 s** (24 h) | Values above this fall back to the default |
| Expiration buffer | **30 s** | Token is refreshed this many seconds before its stored expiry |

---

## All environment variables

| Variable | Description |
|---|---|
| `BACKEND_AUTH_STRATEGY` | **Required when any backend auth parameter is configured.** Explicit strategy selection: `forward`, `token_exchange`, `client_credentials`, `none`. When any of `BACKEND_AUTH_CLIENT_ID`, `BACKEND_AUTH_CLIENT_SECRET`, `BACKEND_AUTH_AUDIENCE`, `BACKEND_AUTH_TOKEN_ENDPOINT`, or `BACKEND_AUTH_SCOPE` are set without this variable, the server refuses to start with an actionable error. |
| `BACKEND_AUTH_CLIENT_ID` | Client ID for token exchange or client credentials. Takes precedence over `OAUTH_CLIENT_ID`. |
| `BACKEND_AUTH_CLIENT_SECRET` | Client secret for token exchange or client credentials. Takes precedence over `OAUTH_CLIENT_SECRET`. |
| `BACKEND_AUTH_AUDIENCE` | Required by application policy for `token_exchange` (the AAS backend's OAuth client ID; RFC 8693 §2.1 defines `audience` as optional at the protocol level but this application enforces it). Optional for `client_credentials` (some IdPs such as Auth0 and SAP IAS require it; others do not). |
| `BACKEND_AUTH_TOKEN_ENDPOINT` | Token endpoint URL. When not set, discovered from `OAUTH_ISSUER_URL` via OIDC metadata. |
| `BACKEND_AUTH_SCOPE` | Space-separated scopes to include in the token request. Optional for both `token_exchange` and `client_credentials`. |

> **Production recommendation:** Use HTTPS (`https://`) for all token endpoint URLs to protect client
> credentials and tokens in transit. HTTP (`http://`) is accepted for local development only.

---

## Decision table: what do I set?

| My setup | Variables to set |
|---|---|
| MCP and AAS share the same IdP, same JWT works for both | Nothing — `forward` is the default |
| MCP and AAS share the same IdP, but AAS needs a specific audience | `BACKEND_AUTH_STRATEGY=token_exchange` + `BACKEND_AUTH_CLIENT_ID` + `BACKEND_AUTH_CLIENT_SECRET` + `BACKEND_AUTH_AUDIENCE` + `BACKEND_AUTH_TOKEN_ENDPOINT` |
| MCP server authenticates as a service account (no user context) | `BACKEND_AUTH_STRATEGY=client_credentials` + `BACKEND_AUTH_CLIENT_ID` + `BACKEND_AUTH_CLIENT_SECRET` + `BACKEND_AUTH_TOKEN_ENDPOINT` |
| Same as above, but IdP requires an audience claim | Same as above + `BACKEND_AUTH_AUDIENCE` |
| AAS backend has no authentication | `BACKEND_AUTH_STRATEGY=none` |

---

## Token endpoint discovery

For strategies that require a token endpoint (`token_exchange`, `client_credentials`), the endpoint can be resolved two ways:

**Explicit:**
```bash
BACKEND_AUTH_TOKEN_ENDPOINT=https://idp.example.com/realms/my-realm/protocol/openid-connect/token
```

**Auto-discovered from OIDC metadata** (when `BACKEND_AUTH_TOKEN_ENDPOINT` is not set):
```bash
OAUTH_ISSUER_URL=https://idp.example.com/realms/my-realm
# Server fetches https://idp.example.com/realms/my-realm/.well-known/openid-configuration
# and reads token_endpoint from the response
```

Explicit takes precedence over discovery.

---

## Kubernetes example

**Shared IdP (`forward`, default):**
```yaml
# No BACKEND_AUTH_* vars needed
env:
  - name: AAS_BASE_URL
    value: "https://aas-backend.internal"
  - name: OAUTH_ISSUER_URL
    value: "https://idp.example.com/realms/my-realm"
  - name: OAUTH_CLIENT_ID
    value: "aas-mcp-server"
```

**Token exchange:**
```yaml
env:
  - name: AAS_BASE_URL
    value: "https://aas-backend.internal"
  - name: OAUTH_ISSUER_URL
    value: "https://idp.example.com/realms/my-realm"
  - name: OAUTH_CLIENT_ID
    value: "aas-mcp-server"
  - name: BACKEND_AUTH_STRATEGY
    value: "token_exchange"
  - name: BACKEND_AUTH_CLIENT_ID
    valueFrom:
      secretKeyRef:
        name: aas-mcp-backend-auth
        key: client-id
  - name: BACKEND_AUTH_CLIENT_SECRET
    valueFrom:
      secretKeyRef:
        name: aas-mcp-backend-auth
        key: client-secret
  - name: BACKEND_AUTH_AUDIENCE
    value: "aas-backend-client-id"
  # BACKEND_AUTH_TOKEN_ENDPOINT not set — discovered from OAUTH_ISSUER_URL
```

**Client credentials:**
```yaml
env:
  - name: AAS_BASE_URL
    value: "https://aas-backend.internal"
  - name: BACKEND_AUTH_STRATEGY
    value: "client_credentials"
  - name: BACKEND_AUTH_CLIENT_ID
    valueFrom:
      secretKeyRef:
        name: aas-mcp-backend-auth
        key: client-id
  - name: BACKEND_AUTH_CLIENT_SECRET
    valueFrom:
      secretKeyRef:
        name: aas-mcp-backend-auth
        key: client-secret
  - name: BACKEND_AUTH_TOKEN_ENDPOINT
    value: "https://idp.example.com/realms/my-realm/protocol/openid-connect/token"
  # BACKEND_AUTH_AUDIENCE is optional — add it only if your IdP requires it
```

---

## Troubleshooting

### Server starts but AAS requests return 401

Check the startup log for which strategy was selected:
```
INFO  Backend auth: forward — inbound MCP token forwarded as-is to AAS
```

If `forward` was selected but you expected `token_exchange` or `client_credentials`, verify that `BACKEND_AUTH_STRATEGY` is set. With credentials present but no explicit strategy, the server now refuses to start rather than silently picking the wrong one.

### Server refuses to start with a ValueError — backend params without strategy

One or more backend authentication parameters (`BACKEND_AUTH_CLIENT_ID`,
`BACKEND_AUTH_CLIENT_SECRET`, `BACKEND_AUTH_AUDIENCE`, `BACKEND_AUTH_TOKEN_ENDPOINT`,
or `BACKEND_AUTH_SCOPE`) are set but `BACKEND_AUTH_STRATEGY` is not:
```
ValueError: BACKEND_AUTH_STRATEGY is not set but backend authentication parameters are configured:
BACKEND_AUTH_CLIENT_ID, BACKEND_AUTH_CLIENT_SECRET. Set BACKEND_AUTH_STRATEGY explicitly
to one of: client_credentials, forward, none, token_exchange.
```
Fix: set `BACKEND_AUTH_STRATEGY=token_exchange` or `BACKEND_AUTH_STRATEGY=client_credentials`.

### Server refuses to start with a ValueError — misconfigured strategy

The selected strategy is missing a required variable:
```
ValueError: BACKEND_AUTH_AUDIENCE is required when BACKEND_AUTH_STRATEGY=token_exchange.
Set it to the OAuth client ID of the AAS backend application.
```

### Wrong strategy selected

Set `BACKEND_AUTH_STRATEGY` explicitly:
```bash
BACKEND_AUTH_STRATEGY=client_credentials
```

### Token endpoint discovery fails at startup

Set `BACKEND_AUTH_TOKEN_ENDPOINT` explicitly instead of relying on OIDC discovery:
```bash
BACKEND_AUTH_TOKEN_ENDPOINT=https://idp.example.com/realms/my-realm/protocol/openid-connect/token
```
