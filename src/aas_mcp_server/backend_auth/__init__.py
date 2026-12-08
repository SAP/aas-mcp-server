# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

"""
Pluggable backend token strategies for AAS MCP Server.

When the MCP server calls the AAS backend API, it must present a token that
the backend accepts. Four strategies are available:

- ForwardStrategy (default): forwards the upstream IdP token from FastMCP's
  request context. Works when the backend accepts the same token the MCP
  client received (same IdP, same audience).

- TokenExchangeStrategy: performs RFC 8693 token exchange — trades the
  upstream user token for a backend-scoped token. Works when the backend
  expects a token with a specific audience (its own client ID) and the IdP
  supports token exchange. User identity (sub) is preserved. Exchanged
  tokens are cached in-memory per subject so the IdP is not hit on every
  backend request.

- ClientCredentialsStrategy: performs an OAuth 2.0 client credentials grant
  (RFC 6749 §4.4) — the MCP server authenticates as itself and obtains a
  backend token independent of any user session. Suitable for system-to-system
  deployments (e.g. stdio transport, batch jobs) or backends that trust the
  MCP server's own service identity. Caches the token until near expiry.
  Optionally accepts ``audience`` for IdPs that require it (e.g. Auth0, SAP IAS).

- NoneStrategy: adds no Authorization header. For public backends or backends
  that use other auth mechanisms (e.g. mTLS).

The strategy is selected by ``build_backend_token_provider()`` based exclusively
on ``BACKEND_AUTH_STRATEGY``. When any backend authentication parameter is
configured without an explicit strategy, startup fails with an actionable error
directing the operator to set ``BACKEND_AUTH_STRATEGY`` explicitly.
"""

# Public API — all names that external modules import from this package.
# Maintained for backward compatibility as this was previously a module.

from ._cache import (
    DEFAULT_TOKEN_CACHE_MAX_ENTRIES,
    DEFAULT_TOKEN_LIFETIME_SECONDS,
    EXPIRY_BUFFER_SECONDS,
    _CacheEntry,
    _KeyedTokenCache,
)
from ._config import (
    ClientCredentialsConfig,
    ForwardStrategyConfig,
    NoneStrategyConfig,
    TokenExchangeConfig,
    _discover_token_endpoint,
    _resolve_client_credentials,
    _resolve_token_endpoint,
)
from ._endpoint import _sanitize_endpoint_for_logging
from ._factory import _resolve_strategy, build_backend_token_provider
from ._token_response import MAX_TOKEN_LIFETIME_SECONDS, _parse_expires_in
from .strategies import (
    BackendTokenProvider,
    ClientCredentialsStrategy,
    ForwardStrategy,
    NoneStrategy,
    TokenExchangeStrategy,
)

__all__ = [
    # Protocol
    "BackendTokenProvider",
    # Strategies
    "ClientCredentialsStrategy",
    "ForwardStrategy",
    "NoneStrategy",
    "TokenExchangeStrategy",
    # Config dataclasses
    "ClientCredentialsConfig",
    "ForwardStrategyConfig",
    "NoneStrategyConfig",
    "TokenExchangeConfig",
    # Factory
    "build_backend_token_provider",
    # Semi-private (used by tests)
    "_CacheEntry",
    "_KeyedTokenCache",
    "_discover_token_endpoint",
    "_resolve_strategy",
    "_resolve_client_credentials",
    "_resolve_token_endpoint",
    "_sanitize_endpoint_for_logging",
    "_parse_expires_in",
    # "_parse_token_response" intentionally not re-exported: it is an internal
    # implementation detail used only by the strategy modules via direct imports.
    # Cache constants (used by tests)
    "DEFAULT_TOKEN_CACHE_MAX_ENTRIES",
    "DEFAULT_TOKEN_LIFETIME_SECONDS",
    "EXPIRY_BUFFER_SECONDS",
    "MAX_TOKEN_LIFETIME_SECONDS",
]
