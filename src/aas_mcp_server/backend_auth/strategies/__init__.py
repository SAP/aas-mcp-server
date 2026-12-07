# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

"""Authentication strategy implementations for AAS MCP Server backend auth."""

from .client_credentials import ClientCredentialsStrategy
from .forward import ForwardStrategy
from .none import NoneStrategy
from .token_exchange import TokenExchangeStrategy
from ._base import BackendTokenProvider

__all__ = [
    "BackendTokenProvider",
    "ClientCredentialsStrategy",
    "ForwardStrategy",
    "NoneStrategy",
    "TokenExchangeStrategy",
]
