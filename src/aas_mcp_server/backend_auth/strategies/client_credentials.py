# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

import logging

import httpx2

from aas_mcp_server.constants import (
    BACKEND_AUTH_HTTP_TIMEOUT,
    BACKEND_STRATEGY_CLIENT_CREDENTIALS,
    OAUTH_GRANT_CLIENT_CREDENTIALS,
)

from .._cache import _KeyedTokenCache
from .._endpoint import _sanitize_endpoint_for_logging
from .._token_response import _parse_token_response

logger = logging.getLogger(__name__)


class ClientCredentialsStrategy:
    """
    OAuth 2.0 Client Credentials Grant (RFC 6749 §4.4).

    The MCP server authenticates as itself at the IdP's token endpoint and
    receives a backend-scoped access token that carries no user identity.
    Suitable for system-to-system flows where user context is absent or
    irrelevant, e.g. stdio transport, batch jobs, or backends that trust
    the MCP server's own service identity.

    The issued token is cached in-memory (via the shared ``_KeyedTokenCache``
    under a single fixed key) and reused across calls until it is about to
    expire (``EXPIRY_BUFFER_SECONDS`` before the stated ``expires_in``), so
    the IdP is not hit on every backend request. The cache coalesces
    concurrent refreshes into a single fetch.

    A single ``httpx2.AsyncClient`` is created at construction time and reused.

    Args:
        token_endpoint: Full URL of the IdP's token endpoint.
        client_id: Client ID authenticating this MCP server to the IdP.
        client_secret: Client secret for the same.
        scope: Optional space-separated scopes to request.
        audience: Optional audience (some IdPs — Auth0, SAP IAS — require it;
            spec-compliant IdPs treat it as unnecessary).
    """

    _CACHE_KEY = "__client_credentials__"

    def __init__(
        self,
        token_endpoint: str,
        client_id: str,
        client_secret: str,
        scope: str | None,
        audience: str | None,
    ) -> None:
        self.token_endpoint = token_endpoint
        self._safe_endpoint = _sanitize_endpoint_for_logging(token_endpoint)
        self.client_id = client_id
        self.client_secret = client_secret
        self.scope = scope
        self.audience = audience
        self._http_client = httpx2.AsyncClient(timeout=BACKEND_AUTH_HTTP_TIMEOUT)
        self._cache = _KeyedTokenCache(strategy=BACKEND_STRATEGY_CLIENT_CREDENTIALS)

    async def get_token(self) -> str | None:
        return await self._cache.get_or_fetch(
            self._CACHE_KEY,
            self._fetch_token,
            label="ClientCredentialsStrategy",
        )

    async def _fetch_token(self) -> tuple[str, int]:
        """Perform the client-credentials token request and return (token, expires_in)."""
        data: dict[str, str] = {"grant_type": OAUTH_GRANT_CLIENT_CREDENTIALS}
        if self.scope:
            data["scope"] = self.scope
        if self.audience:
            data["audience"] = self.audience

        logger.debug(
            "ClientCredentialsStrategy: fetching new token at %s scope=%s audience=%s",
            self._safe_endpoint,
            self.scope or "<not set>",
            self.audience or "<not set>",
        )

        try:
            response = await self._http_client.post(
                self.token_endpoint,
                data=data,
                auth=(self.client_id, self.client_secret),
            )
            response.raise_for_status()
        except httpx2.HTTPStatusError as exc:
            raise RuntimeError(
                f"Backend client_credentials token request failed at {self._safe_endpoint}: "
                f"HTTP {exc.response.status_code}. "
                f"Check BACKEND_AUTH_CLIENT_ID, BACKEND_AUTH_CLIENT_SECRET, and that the IdP "
                f"is configured to allow the client_credentials grant for this client."
            ) from None
        except httpx2.RequestError as exc:
            raise RuntimeError(
                f"Backend client_credentials token request failed "
                f"({type(exc).__name__}). "
                f"Check BACKEND_AUTH_TOKEN_ENDPOINT ({self._safe_endpoint}) is reachable."
            ) from None

        try:
            payload = response.json()
        except Exception as exc:
            raise RuntimeError(
                f"Backend client_credentials token request at {self._safe_endpoint} returned "
                f"a non-JSON response (content-type: "
                f"{response.headers.get('content-type', '<unknown>')}). "
                f"Expected an OAuth 2.0 token response with 'access_token'."
            ) from exc

        return _parse_token_response(payload, self._safe_endpoint, "client_credentials")

    async def aclose(self) -> None:
        """Close the shared httpx2.AsyncClient and release the connection pool."""
        await self._http_client.aclose()

    async def __aenter__(self) -> "ClientCredentialsStrategy":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()
