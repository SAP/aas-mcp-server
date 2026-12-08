# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0


class NoneStrategy:
    """Never add an Authorization header (public or mTLS-protected backends)."""

    async def get_token(self) -> str | None:
        return None
