# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

"""
MCP server builder for AAS components.

This module orchestrates the complete MCP server construction pipeline:
1. Process OpenAPI specification (derive from config + apply overlay)
2. Curate the spec for safe tool generation (allowlist, read-only by default)
3. Build HTTP client (no static auth — OAuth token is forwarded per-request)
4. Build OIDCProxy auth provider if OAuth is configured
5. Generate FastMCP server from curated OpenAPI spec

## Auth provider (OIDCProxy)

When OAUTH_ISSUER_URL and OAUTH_CLIENT_ID are both set, the server acts as an
OAuth 2.1 Authorization Server via FastMCP's OIDCProxy. It exposes:

  /.well-known/oauth-authorization-server  (RFC 8414 — required by MCP clients)
  /authorize                               (proxied to upstream IdP)
  /token                                   (issues FastMCP-signed JWTs)
  /register                                (DCR for MCP clients)
  /auth/callback                           (upstream IdP redirect target)

This pattern works with any OIDC-compliant IdP regardless of whether that IdP
supports Dynamic Client Registration (SAP IAS, Keycloak, Azure AD, Okta, etc.).

OAUTH_SERVER_BASE_URL must be set when binding to a wildcard address (0.0.0.0)
so the server can advertise the correct public callback URL to the upstream IdP.
"""

import logging
import math
import os
from contextlib import asynccontextmanager
from functools import partial
from typing import Any, AsyncIterator

from fastmcp import FastMCP
from fastmcp.server.auth import OIDCProxy
from fastmcp.server.auth.jwt_issuer import derive_jwt_key
from fastmcp.server.middleware import Middleware
from fastmcp.server.middleware.rate_limiting import RateLimitingMiddleware
from key_value.aio.protocols.key_value import AsyncKeyValueProtocol
from key_value.aio.stores.memory import MemoryStore
from key_value.aio.wrappers.encryption import FernetEncryptionWrapper
from cryptography.fernet import Fernet

from .config import ComponentConfig
from .spec_processor import process_component_spec
from .schema_flattener import flatten_spec_schemas
from .backend_auth import BackendTokenProvider, build_backend_token_provider
from .http_client import build_async_client, build_probe_client
from .tool_curation import curate_openapi_spec, prune_unused_schemas
from .logging import configure_logging, suppress_probe_logs
from .health import (
    BackendReadinessCheck,
    register_health_routes,
    validate_ready_check_path,
)
from .audit import AuditMiddleware, ToolOperationIndex
from .metrics import MetricsMiddleware, configure_metrics
from .tracing import configure_tracing
from .constants import (
    DEFAULT_AUDIT_LOG_ENABLED,
    DEFAULT_LOG_LEVEL,
    DEFAULT_MCP_HOST,
    DEFAULT_MCP_PORT,
    DEFAULT_RATE_LIMIT_PER_MINUTE,
    DEFAULT_READY_CHECK_PATH,
    DEFAULT_READY_CHECK_TIMEOUT,
    DEFAULT_VALIDATE_OUTPUT,
    LOCALHOST_ADDRESSES,
    SECONDS_PER_MINUTE,
    SERVER_NAME_FORMAT,
    WILDCARD_BIND_ADDRESSES,
    ENV_OAUTH_ISSUER_URL,
    ENV_OAUTH_CLIENT_ID,
    ENV_OAUTH_CLIENT_SECRET,
    ENV_OAUTH_JWT_SIGNING_KEY,
    ENV_OAUTH_AUDIENCE,
    ENV_OAUTH_REQUIRED_SCOPES,
    ENV_OAUTH_SERVER_BASE_URL,
    ENV_OAUTH_SESSION_STORE_URL,
    ENV_MCP_RATE_LIMIT_PER_MINUTE,
    ENV_AAS_VALIDATE_OUTPUT,
    ENV_AUDIT_LOG_ENABLED,
    ENV_AAS_READY_CHECK_PATH,
    ENV_AAS_READY_CHECK_TIMEOUT,
    OAUTH_SCOPE_OPENID,
)

logger = logging.getLogger(__name__)

HTTP_TRANSPORTS = frozenset({"http", "sse", "streamable-http"})


@asynccontextmanager
async def _server_lifespan(
    server: FastMCP,  # noqa: ARG001 — required by FastMCP lifespan protocol
    provider: BackendTokenProvider,
    readiness: BackendReadinessCheck | None = None,
) -> AsyncIterator[None]:
    """Lifespan context manager that closes long-lived clients on shutdown.

    Only providers that implement ``aclose()`` (currently TokenExchangeStrategy)
    need cleanup; all others are no-ops. The readiness check (HTTP transports
    only) holds its own backend client.
    """
    try:
        yield
    finally:
        try:
            aclose = getattr(provider, "aclose", None)
            if callable(aclose):
                await aclose()
        finally:
            if readiness is not None:
                await readiness.aclose()


def _parse_bool(env_var: str, default: bool) -> bool:
    """Read an environment variable as a strict boolean."""
    raw = os.getenv(env_var)
    if raw is None:
        return default

    normalized = raw.strip().lower()
    if normalized in {"true", "1", "yes", "on"}:
        return True
    if normalized in {"false", "0", "no", "off"}:
        return False

    raise ValueError(
        f"Invalid value for {env_var}: {raw!r} is not a boolean. "
        "Use one of: true, false, 1, 0, yes, no, on, off."
    )


def _parse_positive_int(env_var: str, default: int) -> int:
    """
    Read an environment variable as a positive integer.

    Raises ValueError with an actionable message if the value is not a
    valid integer or is less than 1.
    """
    raw = os.getenv(env_var, str(default))
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(
            f"Invalid value for {env_var}: {raw!r} is not an integer. "
            f"Provide a positive integer (default: {default})."
        )
    if value < 1:
        raise ValueError(
            f"Invalid value for {env_var}: {value} is not allowed. "
            f"Value must be >= 1 (default: {default})."
        )
    return value


def _parse_positive_float(env_var: str, default: float) -> float:
    """
    Read an environment variable as a positive finite float.

    Raises ValueError with an actionable message if the value is not a
    valid finite float or is not greater than 0. Explicitly rejects nan
    and inf which float() accepts but which produce undefined behaviour.
    """
    raw = os.getenv(env_var, str(default))
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(
            f"Invalid value for {env_var}: {raw!r} is not a number. "
            f"Provide a positive finite number (default: {default})."
        )
    if not math.isfinite(value) or value <= 0:
        raise ValueError(
            f"Invalid value for {env_var}: {value!r} is not allowed. "
            f"Value must be a positive finite number (default: {default})."
        )
    return value


OIDC_CONFIG_SUFFIX = "/.well-known/openid-configuration"


def _build_session_store(url: str, encryption_key: bytes) -> AsyncKeyValueProtocol:
    """Build an encrypted OAuth session store from a URL.

    Supported schemes:
    - redis:// / rediss://     → RedisStore  (requires aas-mcp-server[redis])
    - postgresql:// / postgres:// → PostgreSQLStore  (requires aas-mcp-server[postgresql])

    The store is wrapped with FernetEncryptionWrapper using the same key FastMCP
    would use for its default file store, so tokens are encrypted at rest regardless
    of backend. Raises ValueError for unrecognised schemes.
    """
    from urllib.parse import urlparse

    scheme = urlparse(url).scheme.lower()
    raw_store: AsyncKeyValueProtocol
    if scheme in ("redis", "rediss"):
        from key_value.aio.stores.redis import RedisStore  # type: ignore[import]

        # Pass ssl=True explicitly for rediss:// — key_value's URL parser omits it
        if scheme == "rediss":
            from redis.asyncio import Redis as _Redis  # type: ignore[import]

            parsed = urlparse(url)
            client = _Redis(
                host=parsed.hostname or "localhost",
                port=parsed.port or 6380,
                db=int(parsed.path.lstrip("/"))
                if parsed.path and parsed.path != "/"
                else 0,
                username=parsed.username,
                password=parsed.password,
                ssl=True,
                decode_responses=True,
            )
            raw_store = RedisStore(client=client)
        else:
            raw_store = RedisStore(url=url)
    elif scheme in ("postgresql", "postgres"):
        from key_value.aio.stores.postgresql import PostgreSQLStore  # type: ignore[import]

        raw_store = PostgreSQLStore(url=url)
    else:
        raise ValueError(
            f"OAUTH_SESSION_STORE_URL scheme {scheme!r} is not supported. "
            f"Use one of: redis://, rediss://, postgresql://. "
            f"Leave unset to use the default in-memory store."
        )

    return FernetEncryptionWrapper(
        key_value=raw_store,
        fernet=Fernet(key=encryption_key),
        raise_on_decryption_error=False,
    )


def build_auth_provider(
    host: str,
    port: int,
) -> OIDCProxy | None:
    """
    Build a FastMCP OIDCProxy from environment variables, or return None.

    Returns None when OAUTH_ISSUER_URL is not set (auth disabled).

    Raises ValueError with an actionable message when OAUTH_ISSUER_URL is set
    but OAUTH_CLIENT_ID is missing (required for OIDCProxy).

    OAUTH_ISSUER_URL accepts either the OIDC issuer base URL (e.g.
    https://tenant.accounts.ondemand.com) or the full OIDC configuration URL
    (e.g. https://tenant.accounts.ondemand.com/.well-known/openid-configuration).
    When the base URL form is provided, the suffix is appended automatically.
    """
    issuer_url = os.getenv(ENV_OAUTH_ISSUER_URL)
    if not issuer_url:
        return None

    client_id = (os.getenv(ENV_OAUTH_CLIENT_ID) or "").strip() or None
    if not client_id:
        raise ValueError(
            "OAUTH_ISSUER_URL is set but OAUTH_CLIENT_ID is not. "
            "OIDCProxy requires a client ID registered at the upstream IdP. "
            "Set OAUTH_CLIENT_ID to the client ID from your IdP application registration."
        )

    # Normalise to full OIDC configuration URL
    _issuer_normalized = issuer_url.strip().rstrip("/")
    config_url = (
        _issuer_normalized
        if _issuer_normalized.endswith(OIDC_CONFIG_SUFFIX.lstrip("/"))
        or _issuer_normalized.endswith("openid-configuration")
        else _issuer_normalized + OIDC_CONFIG_SUFFIX
    )

    client_secret = os.getenv(ENV_OAUTH_CLIENT_SECRET)
    jwt_signing_key = os.getenv(ENV_OAUTH_JWT_SIGNING_KEY)
    audience = os.getenv(ENV_OAUTH_AUDIENCE)

    scopes_raw = os.getenv(ENV_OAUTH_REQUIRED_SCOPES)
    required_scopes: list[str] | None = None
    if scopes_raw:
        required_scopes = [s.strip() for s in scopes_raw.split(",") if s.strip()]

    # Derive the public base URL (used for /auth/callback redirect URI and RFC 8414 metadata)
    explicit_base = os.getenv(ENV_OAUTH_SERVER_BASE_URL)

    if not explicit_base and host in WILDCARD_BIND_ADDRESSES:
        raise ValueError(
            f"OAuth is enabled and MCP_HOST is a wildcard address ({host}) but "
            "OAUTH_SERVER_BASE_URL is not set. OIDCProxy needs a reachable public URL "
            "to register the /auth/callback redirect URI with the upstream IdP. "
            "Set OAUTH_SERVER_BASE_URL to the public-facing URL of this server, "
            "e.g. OAUTH_SERVER_BASE_URL=http://localhost:8000"
        )

    if explicit_base:
        server_base_url = explicit_base
    elif host in LOCALHOST_ADDRESSES:
        formatted_host = f"[{host}]" if ":" in host else host
        server_base_url = f"http://{formatted_host}:{port}"
    else:
        formatted_host = f"[{host}]" if ":" in host else host
        server_base_url = f"https://{formatted_host}:{port}"

    # Session store: use external store if URL provided, else default to MemoryStore.
    # Both paths use the same encryption key FastMCP would derive for its default file
    # store, so tokens are always encrypted at rest regardless of backend.
    # For multi-replica deployments use OAUTH_SESSION_STORE_URL=redis://... or
    # postgresql://... (with sticky sessions as fallback).
    #
    # We derive the encryption key here — before OIDCProxy — using the same logic
    # FastMCP would apply internally, so key rotation causes cache-misses (re-auth)
    # rather than decryption errors.
    _jwt_key_material = jwt_signing_key or client_secret
    if _jwt_key_material:
        _storage_encryption_key = derive_jwt_key(
            high_entropy_material=_jwt_key_material
            if isinstance(_jwt_key_material, str)
            else _jwt_key_material.decode(),
            salt="fastmcp-storage-encryption-key",
        )
    else:
        # No key material available yet — OIDCProxy will derive it internally.
        # Fall back to None so OIDCProxy manages the store with its own key.
        _storage_encryption_key = None

    store_url = os.getenv(ENV_OAUTH_SESSION_STORE_URL)
    if store_url:
        if _storage_encryption_key is None:
            raise ValueError(
                "OAUTH_SESSION_STORE_URL requires either OAUTH_CLIENT_SECRET or "
                "OAUTH_JWT_SIGNING_KEY to be set so the store can encrypt tokens at rest."
            )
        client_storage: AsyncKeyValueProtocol = _build_session_store(
            store_url, _storage_encryption_key
        )
        _store_label = (
            f"{type(client_storage).__name__}({store_url.split('://')[0]}://...)"
        )
    else:
        client_storage = MemoryStore()
        _store_label = "MemoryStore"

    logger.info(
        "OAuth 2.1 OIDCProxy enabled: config_url=%s, client_id=%s, "
        "audience=%s, scopes=%s, server_base_url=%s, session_store=%s",
        config_url,
        client_id,
        audience or "<not set>",
        required_scopes or "<not set>",
        server_base_url,
        _store_label,
    )

    # Always send "openid" so the IdP returns an id_token / OIDC identity claims.
    # Append any operator-configured scopes after it, deduplicated.
    extra_authorize_params: dict[str, str] = {
        "scope": " ".join(dict.fromkeys([OAUTH_SCOPE_OPENID, *(required_scopes or [])]))
    }

    proxy = OIDCProxy(
        config_url=config_url,
        client_id=client_id,
        client_secret=client_secret,
        audience=audience,
        required_scopes=None,  # Don't enforce scopes on FastMCP tokens — MCP clients
        # register via DCR with no scopes.
        base_url=server_base_url,
        jwt_signing_key=jwt_signing_key,
        forward_resource=False,  # Disable RFC 8707 resource param — rejected by SAP IAS
        # and unnecessary for non-resource-indicator IdPs.
        require_authorization_consent="external",  # Consent handled by upstream IdP
        client_storage=client_storage,
        extra_authorize_params=extra_authorize_params,
    )

    # Register "openid" (and any operator-configured scopes) as valid scopes on the
    # proxy's local DCR layer. The MCP SDK's RegisteredClient.validate_scope() rejects
    # any scope not present on the stored client — including DCR-registered clients
    # and the synthesized client we return when a request uses the upstream client_id
    # directly. Without this, MCP clients calling /authorize?scope=openid get an
    # "invalid_scope: Client was not registered with scope openid" error from the
    # proxy itself (before the request ever reaches the upstream IdP).
    _advertised_scopes = list(
        dict.fromkeys([OAUTH_SCOPE_OPENID, *(required_scopes or [])])
    )
    proxy.update_default_scopes(_advertised_scopes)

    return proxy


def build_mcp_server(
    component_config: ComponentConfig,
    base_url: str,
    enable_writes: bool,
    log_level: str = DEFAULT_LOG_LEVEL,
    transport: str = "stdio",
    host: str = DEFAULT_MCP_HOST,
    port: int = DEFAULT_MCP_PORT,
) -> FastMCP:
    """
    Build and configure an MCP server for AAS components.

    Args:
        component_config: Component configuration from config.yaml
        base_url: Base URL of the AAS backend server
        enable_writes: Whether to enable write operations (POST/PUT/PATCH/DELETE)
        log_level: Logging level (default: INFO)
        transport: MCP transport type ('stdio', 'http', 'sse', etc.)
        host: Host the server will bind to (used for TLS warning and base URL)
        port: Port the server will bind to (used for base URL construction)

    Returns:
        Configured FastMCP server instance
    """
    configure_logging(log_level, transport=transport)

    # Warn when OAuth is active over plain HTTP on a non-localhost bind address
    if os.getenv(ENV_OAUTH_ISSUER_URL) and transport in HTTP_TRANSPORTS:
        if host not in LOCALHOST_ADDRESSES:
            logger.warning(
                "OAuth is enabled but TLS termination cannot be verified. "
                "All authorization endpoints MUST be served over HTTPS in "
                "production. Ensure a TLS-terminating reverse proxy is in place."
            )

    # When OAUTH_REQUIRED_SCOPES is set, inform operators that scope enforcement is
    # delegated to the upstream IdP's /authorize step — not applied per-request on
    # FastMCP-issued tokens. This is intentional: DCR clients register without scopes
    # so FastMCP tokens carry an empty scope list; enforcing required_scopes on the
    # JWTVerifier would reject every MCP client request. The IdP only issues an
    # authorization code to users who hold the requested scopes, which is the correct
    # enforcement point for this architecture.
    scopes_raw = os.getenv(ENV_OAUTH_REQUIRED_SCOPES)
    if scopes_raw and scopes_raw.strip():
        logger.warning(
            "OAUTH_REQUIRED_SCOPES is set (%s). "
            "Scope enforcement is per-authorization-flow only, not per-request: "
            "these scopes are requested from the upstream IdP during the PKCE "
            "authorization flow and the IdP will only issue an authorization code "
            "to users who hold them. FastMCP-issued tokens are NOT re-validated "
            "for scopes on every request because MCP clients register via DCR "
            "without declaring scopes, so FastMCP tokens carry an empty scope list. "
            "Operators upgrading from a JWTVerifier-based setup should note that "
            "per-request scope validation no longer occurs at the MCP boundary.",
            scopes_raw.strip(),
        )

    # Process spec according to config (derive + apply overlay)
    spec = process_component_spec(component_config)

    # Resolve $refs and flatten allOf so FastMCP sees plain schemas
    spec = flatten_spec_schemas(spec)

    # Curate tool surface area (rename, filter, readonly-by-default)
    curated = curate_openapi_spec(
        spec, enable_writes=enable_writes, curation_settings=component_config.curation
    )

    # Remove schemas no longer reachable from the curated paths
    curated = prune_unused_schemas(curated)

    # Build backend token provider (selects forward/token_exchange/none from env vars)
    backend_token_provider = build_backend_token_provider()

    # OpenTelemetry tracing (opt-in, issue #133): installs an OTLP exporter only
    # when OTEL_EXPORTER_OTLP_(TRACES_)ENDPOINT is set. FastMCP's own tools/call
    # spans then become real, and backend requests get child CLIENT spans.
    tracer_provider = configure_tracing()

    # OpenTelemetry metrics (opt-in, issue #134): same OTEL_* rules, with
    # OTEL_EXPORTER_OTLP_METRICS_ENDPOINT / OTEL_METRICS_EXPORTER.
    meter_provider = configure_metrics()
    instrumented = tracer_provider is not None or meter_provider is not None

    # Build HTTP client with the selected backend token strategy
    client = build_async_client(
        base_url=base_url,
        backend_token_provider=backend_token_provider,
        **({"traced": True} if instrumented else {}),
    )

    # Readiness check for /ready (HTTP transports only, issue #150). Built
    # before the server so a bad AAS_READY_CHECK_* value fails at startup.
    readiness: BackendReadinessCheck | None = None
    if transport in HTTP_TRANSPORTS:
        ready_timeout = _parse_positive_float(
            ENV_AAS_READY_CHECK_TIMEOUT, DEFAULT_READY_CHECK_TIMEOUT
        )
        readiness = BackendReadinessCheck(
            client=build_probe_client(base_url, timeout=ready_timeout),
            path=validate_ready_check_path(
                os.getenv(ENV_AAS_READY_CHECK_PATH, DEFAULT_READY_CHECK_PATH)
            ),
            timeout=ready_timeout,
        )

    # Build auth provider (None when OAuth not configured)
    auth_provider = build_auth_provider(host=host, port=port)

    # Configure rate limiting (convert per-minute to per-second for token bucket)
    rate_limit = _parse_positive_int(
        ENV_MCP_RATE_LIMIT_PER_MINUTE, DEFAULT_RATE_LIMIT_PER_MINUTE
    )
    rate_limiter = RateLimitingMiddleware(
        max_requests_per_second=rate_limit / SECONDS_PER_MINUTE,
        burst_capacity=rate_limit,
    )

    middleware: list[Middleware] = [rate_limiter]
    operation_index: ToolOperationIndex | None = None

    # Audit logging (opt-in, issue #132). It is placed first so that requests
    # rejected by the rate limiter are recorded as "denied" too.
    if _parse_bool(ENV_AUDIT_LOG_ENABLED, DEFAULT_AUDIT_LOG_ENABLED):
        operation_index = ToolOperationIndex()
        middleware.insert(
            0,
            AuditMiddleware(
                component_name=component_config.component_name,
                operation_index=operation_index,
                transport=transport,
            ),
        )
        logger.info(
            "Audit logging enabled for component %s; tool-call audit events go to %s",
            component_config.component_name,
            "stderr" if transport == "stdio" else "stdout",
        )

    # Metrics go first (outermost) so rate-limited requests are measured too.
    if meter_provider is not None:
        middleware.insert(0, MetricsMiddleware())

    # The audit index learns each generated tool's backend operation through
    # FastMCP's component hook; only passed when auditing is on.
    component_fn_kwargs: dict[str, Any] = (
        {"mcp_component_fn": operation_index.record} if operation_index else {}
    )

    # Generate MCP server from OpenAPI.
    # A detailed output schema lets FastMCP validate every backend response, but
    # deeply nested AAS models can make that schema costly for MCP clients to
    # process. Keep validation enabled unless an operator explicitly opts out.
    validate_output = _parse_bool(ENV_AAS_VALIDATE_OUTPUT, DEFAULT_VALIDATE_OUTPUT)

    # mask_error_details=True prevents internal backend error messages (stack
    # traces, AAS backend URLs, internal hostnames) from leaking to MCP clients.
    #
    # lifespan: closes the backend token provider's connection pool on shutdown.
    # TokenExchangeStrategy and ClientCredentialsStrategy each hold a long-lived
    # httpx2.AsyncClient that needs explicit cleanup (aclose); ForwardStrategy
    # and NoneStrategy are stateless. The readiness check's client is closed too.
    mcp = FastMCP.from_openapi(
        openapi_spec=curated,
        client=client,
        name=SERVER_NAME_FORMAT.format(component_name=component_config.component_name),
        auth=auth_provider,
        middleware=middleware,
        mask_error_details=True,
        validate_output=validate_output,
        lifespan=partial(
            _server_lifespan, provider=backend_token_provider, readiness=readiness
        ),
        **component_fn_kwargs,
    )

    # /health and /ready for Docker and Kubernetes probes (issue #150). They
    # are registered after the tools, and the port opens later still, so a
    # probe can never see a half-built server.
    if readiness is not None:
        register_health_routes(mcp, readiness)
        suppress_probe_logs(log_level)

    return mcp
