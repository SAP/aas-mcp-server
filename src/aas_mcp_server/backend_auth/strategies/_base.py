# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

from typing import Protocol, runtime_checkable


@runtime_checkable
class BackendTokenProvider(Protocol):
    """Protocol for backend token strategies.

    Implementations return the token string to use in the Authorization header,
    or None to omit the header entirely.
    """

    async def get_token(self) -> str | None:
        """Return the bearer token for the backend request, or None."""
        ...
