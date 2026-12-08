# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

import hashlib
import logging

import httpx2
from fastmcp.server.dependencies import get_access_token

from aas_mcp_server.constants import (
    BACKEND_AUTH_HTTP_TIMEOUT,
    BACKEND_STRATEGY_TOKEN_EXCHANGE,
    OAUTH_GRANT_TOKEN_EXCHANGE,
    OAUTH_TOKEN_TYPE_ACCESS_TOKEN,
)

from .._cache import DEFAULT_TOKEN_LIFETIME_SECONDS, _KeyedTokenCache
from .._endpoint import _sanitize_endpoint_for_logging

logger = logging.getLogger(__name__)


class TokenExchangeStrategy:
    """
    RFC 8693 Token Exchange — exchange the upstream user token for a
    backend-scoped token at the IdP's token endpoint.

    User identity is preserved in the issued token's ``sub`` claim.
    The issued token has ``aud`` matching the backend's client ID so the
    backend accepts it.

    Exchanged tokens are cached in-memory per subject, keyed by a SHA-256
    hex digest of the upstream access token. Two requests carrying the same
    upstream token share one cached exchange; two requests carrying different
    upstream tokens NEVER share a cache entry. The IdP is not hit on every
    backend request; refreshes happen once a cached entry falls inside the
    ``EXPIRY_BUFFER_SECONDS`` window. Concurrent requests for the same
    subject coalesce into a single exchange.

    A single ``httpx2.AsyncClient`` is created at construction time and reused
    across all calls to avoid connection-churn overhead under load.

    Args:
        token_endpoint: Full URL of the IdP's token endpoint.
        client_id: Client ID for authenticating the exchange request (MCP server's ID).
        client_secret: Client secret for authenticating the exchange request.
        audience: The target audience — the backend's client ID.
        scope: Optional space-separated scopes to request from the backend token.
    """

    def __init__(
        self,
        token_endpoint: str,
        client_id: str,
        client_secret: str,
        audience: str,
        scope: str | None,
    ) -> None:
        self.token_endpoint = token_endpoint
        self._safe_endpoint = _sanitize_endpoint_for_logging(token_endpoint)
        self.client_id = client_id
        self.client_secret = client_secret
        self.audience = audience
        self.scope = scope
        self._http_client = httpx2.AsyncClient(timeout=BACKEND_AUTH_HTTP_TIMEOUT)
        self._cache = _KeyedTokenCache(strategy=BACKEND_STRATEGY_TOKEN_EXCHANGE)

    async def get_token(self) -> str | None:
        access_token = get_access_token()
        if access_token is None:
            logger.debug("TokenExchangeStrategy: no upstream token — skipping exchange")
            return None

        upstream_token = access_token.token
        cache_key = hashlib.sha256(upstream_token.encode("utf-8")).hexdigest()

        return await self._cache.get_or_fetch(
            cache_key,
            lambda: self._exchange(upstream_token),
            label="TokenExchangeStrategy",
        )

    async def _exchange(self, upstream_token: str) -> tuple[str, int]:
        """Perform one RFC 8693 exchange and return (token, expires_in)."""
        data: dict[str, str] = {
            "grant_type": OAUTH_GRANT_TOKEN_EXCHANGE,
            "subject_token": upstream_token,
            "subject_token_type": OAUTH_TOKEN_TYPE_ACCESS_TOKEN,
            "audience": self.audience,
        }
        if self.scope:
            data["scope"] = self.scope

        logger.debug(
            "TokenExchangeStrategy: exchanging token at %s for audience=%s scope=%s",
            self._safe_endpoint,
            self.audience,
            self.scope or "<not set>",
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
                f"Backend token exchange failed at {self._safe_endpoint}: "
                f"HTTP {exc.response.status_code}. "
                f"Check BACKEND_AUTH_AUDIENCE, BACKEND_AUTH_CLIENT_ID, and that "
                f"the IdP is configured to allow token exchange for this client."
            ) from None
        except httpx2.RequestError as exc:
            raise RuntimeError(
                f"Backend token exchange request failed "
                f"({type(exc).__name__}). "
                f"Check BACKEND_AUTH_TOKEN_ENDPOINT ({self._safe_endpoint}) is reachable."
            ) from None

        try:
            payload = response.json()
        except Exception as exc:
            raise RuntimeError(
                f"Backend token exchange at {self._safe_endpoint} returned a non-JSON response "
                f"(content-type: {response.headers.get('content-type', '<unknown>')}). "
                f"Expected an OAuth 2.0 token response with 'access_token'."
            ) from exc

        if not isinstance(payload, dict):
            raise RuntimeError(
                f"Backend token exchange at {self._safe_endpoint} returned a non-object JSON response "
                f"(got {type(payload).__name__}). "
                f"Expected an OAuth 2.0 token response object with 'access_token'."
            )

        if (
            not isinstance(payload.get("access_token"), str)
            or not payload["access_token"].strip()
        ):
            raise RuntimeError(
                f"Backend token exchange at {self._safe_endpoint} succeeded (HTTP 200) but "
                f"the response is missing a valid 'access_token' string field. "
                f"Check that the IdP is returning a valid OAuth 2.0 token response."
            )

        exchanged_token: str = payload["access_token"]
        expires_in_raw = payload.get("expires_in")
        try:
            expires_in = (
                int(expires_in_raw)
                if expires_in_raw is not None
                else DEFAULT_TOKEN_LIFETIME_SECONDS
            )
        except (TypeError, ValueError, OverflowError):
            expires_in = DEFAULT_TOKEN_LIFETIME_SECONDS
        if expires_in <= 0:
            expires_in = DEFAULT_TOKEN_LIFETIME_SECONDS

        logger.debug(
            "TokenExchangeStrategy: exchange succeeded, token length=%d expires_in=%ds",
            len(exchanged_token),
            expires_in,
        )
        return exchanged_token, expires_in

    async def aclose(self) -> None:
        """Close the shared httpx2.AsyncClient and release the connection pool."""
        await self._http_client.aclose()

    async def __aenter__(self) -> "TokenExchangeStrategy":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()
