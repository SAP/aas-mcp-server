# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

"""
Strategy selection and factory for backend auth.

The strategy is selected exclusively based on the ``BACKEND_AUTH_STRATEGY``
environment variable:

- ``BACKEND_AUTH_STRATEGY`` set explicitly → use it, no probing.
- ``BACKEND_AUTH_STRATEGY`` not set, ``BACKEND_AUTH_CLIENT_ID`` +
  ``BACKEND_AUTH_CLIENT_SECRET`` set → **require explicit strategy**
  (raise ValueError with an actionable message directing the operator to
  set ``BACKEND_AUTH_STRATEGY=client_credentials`` or ``token_exchange``).
- Nothing configured → ``forward`` (shared-IdP default).

``none`` is never auto-selected — disabling auth must always be explicit.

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
    BACKEND_STRATEGY_TOKEN_EXCHANGE,
    ENV_BACKEND_AUTH_CLIENT_ID,
    ENV_BACKEND_AUTH_CLIENT_SECRET,
    ENV_BACKEND_AUTH_STRATEGY,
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


def _probe_strategy() -> str:
    """Resolve the backend auth strategy from environment variables.

    Resolution order:
      1. ``BACKEND_AUTH_STRATEGY`` set explicitly → use it.
      2. ``BACKEND_AUTH_CLIENT_ID`` + ``BACKEND_AUTH_CLIENT_SECRET`` set, no
         explicit strategy → raise ValueError directing the operator to set
         ``BACKEND_AUTH_STRATEGY`` explicitly.
      3. No credentials configured → ``forward`` (shared-IdP default).

    ``none`` is never auto-selected — it must always be set explicitly.

    Raises ValueError for ambiguous configurations (CLIENT_ID+SECRET without
    explicit strategy) so operators are guided to configure explicitly rather
    than receiving a silently wrong strategy.
    """
    explicit = os.getenv(ENV_BACKEND_AUTH_STRATEGY, "").strip() or None
    if explicit:
        logger.debug(
            "Backend auth: BACKEND_AUTH_STRATEGY=%r set explicitly",
            explicit,
        )
        return explicit

    has_client_id = bool(os.getenv(ENV_BACKEND_AUTH_CLIENT_ID, "").strip())
    has_client_secret = bool(os.getenv(ENV_BACKEND_AUTH_CLIENT_SECRET, "").strip())

    if has_client_id and has_client_secret:
        raise ValueError(
            "BACKEND_AUTH_STRATEGY is not set but BACKEND_AUTH_CLIENT_ID and "
            "BACKEND_AUTH_CLIENT_SECRET are configured. "
            "Set BACKEND_AUTH_STRATEGY explicitly to one of: "
            f"{', '.join(sorted(VALID_BACKEND_STRATEGIES))}. "
            "Example: BACKEND_AUTH_STRATEGY=client_credentials or "
            "BACKEND_AUTH_STRATEGY=token_exchange."
        )

    if has_client_id or has_client_secret:
        missing = "BACKEND_AUTH_CLIENT_SECRET" if has_client_id else "BACKEND_AUTH_CLIENT_ID"
        present = "BACKEND_AUTH_CLIENT_ID" if has_client_id else "BACKEND_AUTH_CLIENT_SECRET"
        logger.warning(
            "Backend auth: %s is set but %s is missing — falling back to forward. "
            "Set both and also set BACKEND_AUTH_STRATEGY to configure a token-issuing strategy.",
            present,
            missing,
        )

    logger.info(
        "Backend auth: forward (default — no credentials configured). "
        "To use a token-issuing strategy, set BACKEND_AUTH_STRATEGY and the required credentials."
    )
    return BACKEND_STRATEGY_FORWARD


def build_backend_token_provider() -> BackendTokenProvider:
    """Build a backend token provider from environment variables.

    Strategy is resolved via ``_probe_strategy()``:
      - Set ``BACKEND_AUTH_STRATEGY`` explicitly for any non-default strategy.
      - When ``BACKEND_AUTH_CLIENT_ID`` + ``BACKEND_AUTH_CLIENT_SECRET`` are set
        without an explicit strategy, a ``ValueError`` is raised at startup
        directing the operator to set ``BACKEND_AUTH_STRATEGY``.

    Raises ValueError at startup (not at request time) with an actionable
    message when the resolved strategy is misconfigured.
    """
    strategy_name = _probe_strategy()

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
        "Backend auth: token_exchange (RFC 8693) — "
        "endpoint=%s audience=%s scope=%s",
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
