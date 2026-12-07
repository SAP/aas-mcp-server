# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

from fastmcp.server.dependencies import get_access_token


class ForwardStrategy:
    """Forward the upstream user token from FastMCP's request context as-is."""

    async def get_token(self) -> str | None:
        access_token = get_access_token()
        if access_token is None:
            return None
        return access_token.token
