# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

"""
Strategy selection and factory for backend auth.

The strategy is selected exclusively based on the ``BACKEND_AUTH_STRATEGY``
environment variable:

- ``BACKEND_AUTH_STRATEGY`` set explicitly → use it, no further resolution.
- ``BACKEND_AUTH_STRATEGY`` not set, no backend-specific configuration →
  ``forward`` (shared-IdP default).
- ``BACKEND_AUTH_STRATEGY`` not set, any backend-specific parameter configured
  (``BACKEND_AUTH_CLIENT_ID``, ``BACKEND_AUTH_CLIENT_SECRET``,
  ``BACKEND_AUTH_AUDIENCE``, ``BACKEND_AUTH_TOKEN_ENDPOINT``,
  ``BACKEND_AUTH_SCOPE``) → **require explicit strategy**
  (raise ValueError with an actionable message directing the operator to
  set ``BACKEND_AUTH_STRATEGY``).

``none`` is never auto-selected — disabling auth must always be explicit.

Inbound OAuth configuration (``OAUTH_CLIENT_ID``, ``OAUTH_CLIENT_SECRET``,
``OAUTH_ISSUER_URL``) is not considered here — those vars are for the MCP
server's own inbound OAuth proxy and must never trigger backend auth errors.

The previous auto-detection based on the presence of ``BACKEND_AUTH_AUDIENCE``
has been removed. ``BACKEND_AUTH_AUDIENCE`` is optional for
``client_credentials`` (supported by Auth0, SAP IAS, and others), so its
presence is no longer a reliable discriminator between strategies.

**Migration:** If you previously relied on ``BACKEND_AUTH_AUDIENCE`` alone
to auto-select ``token_exchange``, you must now set
``BACKEND_AUTH_STRATEGY=token_exchange`` explicitly.
"""

import logging
import os

from aas_mcp_server.constants import (
    BACKEND_STRATEGY_CLIENT_CREDENTIALS,
    BACKEND_STRATEGY_FORWARD,
    BACKEND_STRATEGY_NONE,
    ENV_BACKEND_AUTH_AUDIENCE,
    ENV_BACKEND_AUTH_CLIENT_ID,
    ENV_BACKEND_AUTH_CLIENT_SECRET,
    ENV_BACKEND_AUTH_SCOPE,
    ENV_BACKEND_AUTH_STRATEGY,
    ENV_BACKEND_AUTH_TOKEN_ENDPOINT,
    VALID_BACKEND_STRATEGIES,
)

from ._config import (
    ClientCredentialsConfig,
    ForwardStrategyConfig,
    NoneStrategyConfig,
    TokenExchangeConfig,
)
from ._endpoint import _sanitize_endpoint_for_logging
from .strategies import (
    BackendTokenProvider,
    ClientCredentialsStrategy,
    ForwardStrategy,
    NoneStrategy,
    TokenExchangeStrategy,
)

logger = logging.getLogger(__name__)

# Backend-specific env vars that indicate intent to configure a strategy.
# OAUTH_* vars are intentionally excluded: those are inbound MCP auth vars
# and must never trigger backend auth validation.
_BACKEND_SPECIFIC_VARS = (
    ENV_BACKEND_AUTH_CLIENT_ID,
    ENV_BACKEND_AUTH_CLIENT_SECRET,
    ENV_BACKEND_AUTH_AUDIENCE,
    ENV_BACKEND_AUTH_TOKEN_ENDPOINT,
    ENV_BACKEND_AUTH_SCOPE,
)


def _resolve_strategy() -> str:
    """Resolve the backend auth strategy from environment variables.

    Resolution order:
      1. ``BACKEND_AUTH_STRATEGY`` set explicitly → use it.
      2. No backend-specific configuration → ``forward`` (shared-IdP default).
      3. Any backend-specific parameter set without an explicit strategy →
         raise ValueError directing the operator to set ``BACKEND_AUTH_STRATEGY``.

    ``none`` is never auto-selected — it must always be set explicitly.

    Raises ValueError for any partially or ambiguously configured state so
    operators receive a clear startup error rather than silent misconfiguration.
    """
    explicit = os.getenv(ENV_BACKEND_AUTH_STRATEGY, "").strip() or None
    if explicit:
        logger.debug(
            "Backend auth: BACKEND_AUTH_STRATEGY=%r set explicitly",
            explicit,
        )
        return explicit

    configured = [v for v in _BACKEND_SPECIFIC_VARS if os.getenv(v, "").strip()]
    if not configured:
        logger.info(
            "Backend auth: forward (default — no backend auth configuration). "
            "To use a token-issuing strategy, set BACKEND_AUTH_STRATEGY and the required credentials."
        )
        return BACKEND_STRATEGY_FORWARD

    raise ValueError(
        "BACKEND_AUTH_STRATEGY is not set but backend authentication parameters are configured: "
        f"{', '.join(configured)}. "
        "Set BACKEND_AUTH_STRATEGY explicitly to one of: "
        f"{', '.join(sorted(VALID_BACKEND_STRATEGIES))}. "
        "Example: BACKEND_AUTH_STRATEGY=client_credentials or "
        "BACKEND_AUTH_STRATEGY=token_exchange."
    )


def build_backend_token_provider() -> BackendTokenProvider:
    """Build a backend token provider from environment variables.

    Strategy is resolved via ``_resolve_strategy()``:
      - Set ``BACKEND_AUTH_STRATEGY`` explicitly for any non-default strategy.
      - Any backend-specific configuration without an explicit strategy raises
        ValueError at startup, preventing silent misconfiguration.

    Raises ValueError at startup (not at request time) with an actionable
    message when the resolved strategy is misconfigured or unknown.
    """
    strategy_name = _resolve_strategy()

    if strategy_name not in VALID_BACKEND_STRATEGIES:
        raise ValueError(
            f"BACKEND_AUTH_STRATEGY={strategy_name!r} is not valid. "
            f"Choose one of: {', '.join(sorted(VALID_BACKEND_STRATEGIES))}."
        )

    if strategy_name == BACKEND_STRATEGY_NONE:
        NoneStrategyConfig.from_env()
        logger.info("Backend auth: none — no Authorization header will be sent to AAS")
        return NoneStrategy()

    if strategy_name == BACKEND_STRATEGY_FORWARD:
        ForwardStrategyConfig.from_env()
        logger.info("Backend auth: forward — inbound MCP token forwarded as-is to AAS")
        return ForwardStrategy()

    if strategy_name == BACKEND_STRATEGY_CLIENT_CREDENTIALS:
        cfg = ClientCredentialsConfig.from_env()
        logger.info(
            "Backend auth: client_credentials (RFC 6749 §4.4) — "
            "endpoint=%s scope=%s audience=%s",
            _sanitize_endpoint_for_logging(cfg.token_endpoint),
            cfg.scope or "<not set>",
            cfg.audience or "<not set>",
        )
        return ClientCredentialsStrategy(
            token_endpoint=cfg.token_endpoint,
            client_id=cfg.client_id,
            client_secret=cfg.client_secret,
            scope=cfg.scope,
            audience=cfg.audience,
        )

    # token_exchange
    cfg_te = TokenExchangeConfig.from_env()
    logger.info(
        "Backend auth: token_exchange (RFC 8693) — endpoint=%s audience=%s scope=%s",
        _sanitize_endpoint_for_logging(cfg_te.token_endpoint),
        cfg_te.audience,
        cfg_te.scope or "<not set>",
    )
    return TokenExchangeStrategy(
        token_endpoint=cfg_te.token_endpoint,
        client_id=cfg_te.client_id,
        client_secret=cfg_te.client_secret,
        audience=cfg_te.audience,
        scope=cfg_te.scope,
    )
