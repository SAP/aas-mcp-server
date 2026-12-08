# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

import logging
import os
from dataclasses import dataclass

import httpx2

from aas_mcp_server.constants import (
    ENV_BACKEND_AUTH_CLIENT_ID,
    ENV_BACKEND_AUTH_CLIENT_SECRET,
    ENV_BACKEND_AUTH_TOKEN_ENDPOINT,
    ENV_OAUTH_CLIENT_ID,
    ENV_OAUTH_CLIENT_SECRET,
    ENV_OAUTH_ISSUER_URL,
)

from ._endpoint import _sanitize_endpoint_for_logging

logger = logging.getLogger(__name__)


def _discover_token_endpoint(issuer_url: str) -> str:
    """Discover the token endpoint from the OIDC provider's metadata document.

    Fetches <issuer>/.well-known/openid-configuration and returns the
    ``token_endpoint`` field, which is mandatory per RFC 8414 / OIDC Discovery.

    Raises ValueError with an actionable message if discovery fails or the
    field is absent — directing the operator to set BACKEND_AUTH_TOKEN_ENDPOINT.
    """
    base = issuer_url.rstrip("/")
    _well_known = "/.well-known/openid-configuration"
    if base.endswith(_well_known):
        base = base[: -len(_well_known)]
    elif base.endswith("/openid-configuration"):
        base = base[: -len("/openid-configuration")]
    discovery_url = f"{base}/.well-known/openid-configuration"

    _safe_discovery_url = _sanitize_endpoint_for_logging(discovery_url)
    try:
        response = httpx2.get(discovery_url, timeout=5.0)
        response.raise_for_status()
    except httpx2.HTTPStatusError as exc:
        raise ValueError(
            f"OIDC discovery at {_safe_discovery_url} returned HTTP {exc.response.status_code}. "
            f"Set BACKEND_AUTH_TOKEN_ENDPOINT explicitly to skip discovery."
        ) from None
    except httpx2.RequestError as exc:
        raise ValueError(
            f"OIDC discovery request to {_safe_discovery_url} failed "
            f"({type(exc).__name__}). "
            f"Check that OAUTH_ISSUER_URL is reachable, or set BACKEND_AUTH_TOKEN_ENDPOINT explicitly."
        ) from None

    try:
        metadata = response.json()
    except Exception as exc:
        raise ValueError(
            f"OIDC discovery at {_safe_discovery_url} returned a non-JSON response. "
            f"Set BACKEND_AUTH_TOKEN_ENDPOINT explicitly to skip discovery."
        ) from exc

    if not isinstance(metadata, dict):
        raise ValueError(
            f"OIDC discovery at {_safe_discovery_url} returned a non-object JSON response "
            f"(got {type(metadata).__name__}). "
            f"Set BACKEND_AUTH_TOKEN_ENDPOINT explicitly to skip discovery."
        )

    token_endpoint = metadata.get("token_endpoint")
    if not isinstance(token_endpoint, str) or not token_endpoint:
        raise ValueError(
            f"OIDC discovery document at {_safe_discovery_url} does not contain a valid "
            f"'token_endpoint' string field. "
            f"Set BACKEND_AUTH_TOKEN_ENDPOINT explicitly."
        )
    try:
        _sanitize_endpoint_for_logging(token_endpoint)
    except ValueError:
        raise ValueError(
            f"OIDC discovery document at {_safe_discovery_url} returned a 'token_endpoint' "
            f"that is not a valid HTTP or HTTPS URL. "
            f"Set BACKEND_AUTH_TOKEN_ENDPOINT explicitly."
        )

    logger.debug(
        "OIDC discovery: token_endpoint=%s (from %s)",
        _sanitize_endpoint_for_logging(token_endpoint),
        _safe_discovery_url,
    )
    return token_endpoint


def _resolve_token_endpoint(strategy_name: str) -> str:
    """Resolve the token endpoint URL from env vars, falling back to OIDC discovery."""
    token_endpoint = os.getenv(ENV_BACKEND_AUTH_TOKEN_ENDPOINT, "").strip() or None
    if token_endpoint:
        try:
            _sanitize_endpoint_for_logging(token_endpoint)
        except ValueError as exc:
            raise ValueError(
                "BACKEND_AUTH_TOKEN_ENDPOINT is not a valid URL. "
                "Expected a full URL with scheme and host, e.g. https://idp.example.com/oauth2/token. "
                f"Reason: {exc}"
            ) from None
        return token_endpoint
    issuer_url = os.getenv(ENV_OAUTH_ISSUER_URL, "").strip() or None
    if not issuer_url:
        raise ValueError(
            "BACKEND_AUTH_TOKEN_ENDPOINT is not set and OAUTH_ISSUER_URL is also not set. "
            "Either set BACKEND_AUTH_TOKEN_ENDPOINT explicitly, or set OAUTH_ISSUER_URL "
            "so the token endpoint can be discovered from the OIDC metadata document."
        )
    endpoint = _discover_token_endpoint(issuer_url)
    logger.debug(
        "BACKEND_AUTH_TOKEN_ENDPOINT not set — discovered via OIDC metadata: %s",
        _sanitize_endpoint_for_logging(endpoint),
    )
    return endpoint


def _resolve_client_credentials(strategy_label: str) -> tuple[str, str]:
    """Resolve client_id and client_secret from env vars.

    Resolution rules:
    - If either BACKEND_AUTH_CLIENT_ID or BACKEND_AUTH_CLIENT_SECRET is set,
      both must be set. Partial backend credential pairs are rejected — mixing
      a backend ID with an inbound OAuth secret (or vice versa) is never allowed.
    - If neither backend credential is set, fall back to the complete
      OAUTH_CLIENT_ID + OAUTH_CLIENT_SECRET pair.
    - If neither pair is complete, raise ValueError with an actionable message.

    Credentials from different sources are never mixed.
    """
    backend_id = os.getenv(ENV_BACKEND_AUTH_CLIENT_ID, "").strip() or None
    backend_secret = os.getenv(ENV_BACKEND_AUTH_CLIENT_SECRET, "").strip() or None

    if backend_id or backend_secret:
        # Backend credentials are (partially) configured — require both explicitly.
        if not backend_id:
            raise ValueError(
                f"{strategy_label} requires a client ID. "
                "BACKEND_AUTH_CLIENT_SECRET is set but BACKEND_AUTH_CLIENT_ID is missing. "
                "Set both BACKEND_AUTH_CLIENT_ID and BACKEND_AUTH_CLIENT_SECRET, "
                "or remove BACKEND_AUTH_CLIENT_SECRET to fall back to OAUTH_CLIENT_ID/SECRET."
            )
        if not backend_secret:
            raise ValueError(
                f"{strategy_label} requires a client secret. "
                "BACKEND_AUTH_CLIENT_ID is set but BACKEND_AUTH_CLIENT_SECRET is missing. "
                "Set both BACKEND_AUTH_CLIENT_ID and BACKEND_AUTH_CLIENT_SECRET, "
                "or remove BACKEND_AUTH_CLIENT_ID to fall back to OAUTH_CLIENT_ID/SECRET."
            )
        return backend_id, backend_secret

    # No backend credentials configured — fall back to the inbound OAuth pair.
    oauth_id = os.getenv(ENV_OAUTH_CLIENT_ID, "").strip() or None
    oauth_secret = os.getenv(ENV_OAUTH_CLIENT_SECRET, "").strip() or None

    if not oauth_id:
        raise ValueError(
            f"{strategy_label} requires a client ID. "
            "Set BACKEND_AUTH_CLIENT_ID and BACKEND_AUTH_CLIENT_SECRET, "
            "or set OAUTH_CLIENT_ID and OAUTH_CLIENT_SECRET as a fallback pair."
        )
    if not oauth_secret:
        raise ValueError(
            f"{strategy_label} requires a client secret. "
            "OAUTH_CLIENT_ID is set but OAUTH_CLIENT_SECRET is missing. "
            "Set BACKEND_AUTH_CLIENT_ID and BACKEND_AUTH_CLIENT_SECRET, "
            "or complete the fallback pair by also setting OAUTH_CLIENT_SECRET."
        )
    return oauth_id, oauth_secret


@dataclass
class ForwardStrategyConfig:
    """Configuration for ForwardStrategy (no env vars required)."""

    @classmethod
    def from_env(cls) -> "ForwardStrategyConfig":
        return cls()


@dataclass
class NoneStrategyConfig:
    """Configuration for NoneStrategy (no env vars required)."""

    @classmethod
    def from_env(cls) -> "NoneStrategyConfig":
        return cls()


@dataclass
class TokenExchangeConfig:
    """Configuration for TokenExchangeStrategy, resolved from environment variables."""

    audience: str
    client_id: str
    client_secret: str
    token_endpoint: str
    scope: str | None

    def __repr__(self) -> str:
        return (
            f"TokenExchangeConfig("
            f"audience={self.audience!r}, "
            f"client_id={self.client_id!r}, "
            f"client_secret='[REDACTED]', "
            f"token_endpoint={_sanitize_endpoint_for_logging(self.token_endpoint)!r}, "
            f"scope={self.scope!r}"
            f")"
        )

    @classmethod
    def from_env(cls) -> "TokenExchangeConfig":
        """Resolve TokenExchangeStrategy configuration from environment variables.

        ``BACKEND_AUTH_AUDIENCE`` is **required** by this application's token exchange
        configuration: the ``audience`` parameter identifies the target backend the
        exchanged token is intended for, and without it the IdP cannot scope the token
        correctly.  Note: RFC 8693 §2.1 defines ``audience`` as optional at the protocol
        level; this application enforces it as mandatory.

        ``BACKEND_AUTH_TOKEN_ENDPOINT`` is optional; when absent the token endpoint
        is discovered from ``OAUTH_ISSUER_URL`` via OIDC Discovery (RFC 8414).
        """
        from aas_mcp_server.constants import (
            ENV_BACKEND_AUTH_AUDIENCE,
            ENV_BACKEND_AUTH_SCOPE,
        )

        audience = os.getenv(ENV_BACKEND_AUTH_AUDIENCE, "").strip() or None
        if not audience:
            raise ValueError(
                "BACKEND_AUTH_AUDIENCE is required when BACKEND_AUTH_STRATEGY=token_exchange. "
                "Set it to the OAuth client ID of the AAS backend application."
            )
        token_endpoint = _resolve_token_endpoint("token_exchange")
        client_id, client_secret = _resolve_client_credentials("Token exchange")
        scope = os.getenv(ENV_BACKEND_AUTH_SCOPE, "").strip() or None
        return cls(
            audience=audience,
            client_id=client_id,
            client_secret=client_secret,
            token_endpoint=token_endpoint,
            scope=scope,
        )


@dataclass
class ClientCredentialsConfig:
    """Configuration for ClientCredentialsStrategy, resolved from environment variables."""

    client_id: str
    client_secret: str
    token_endpoint: str
    scope: str | None
    audience: str | None

    def __repr__(self) -> str:
        return (
            f"ClientCredentialsConfig("
            f"client_id={self.client_id!r}, "
            f"client_secret='[REDACTED]', "
            f"token_endpoint={_sanitize_endpoint_for_logging(self.token_endpoint)!r}, "
            f"scope={self.scope!r}, "
            f"audience={self.audience!r}"
            f")"
        )

    @classmethod
    def from_env(cls) -> "ClientCredentialsConfig":
        """Resolve ClientCredentialsStrategy configuration from environment variables.

        ``BACKEND_AUTH_AUDIENCE`` is **optional** for client credentials: some IdPs
        (e.g. Auth0, SAP IAS) require it to restrict the issued token to a specific
        resource server, but RFC 6749 §4.4-compliant IdPs do not need it.  Contrast
        with ``TokenExchangeConfig`` where ``audience`` is mandatory by application
        policy (RFC 8693 §2.1 defines it as optional at the protocol level).

        ``BACKEND_AUTH_TOKEN_ENDPOINT`` is optional; when absent the token endpoint
        is discovered from ``OAUTH_ISSUER_URL`` via OIDC Discovery (RFC 8414).
        """
        from aas_mcp_server.constants import (
            ENV_BACKEND_AUTH_AUDIENCE,
            ENV_BACKEND_AUTH_SCOPE,
        )

        token_endpoint = _resolve_token_endpoint("client_credentials")
        client_id, client_secret = _resolve_client_credentials(
            "Client credentials strategy"
        )
        scope = os.getenv(ENV_BACKEND_AUTH_SCOPE, "").strip() or None
        audience = os.getenv(ENV_BACKEND_AUTH_AUDIENCE, "").strip() or None
        return cls(
            client_id=client_id,
            client_secret=client_secret,
            token_endpoint=token_endpoint,
            scope=scope,
            audience=audience,
        )
