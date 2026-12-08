# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

"""
Shared OAuth 2.0 token response parser for backend auth strategies.

Both TokenExchangeStrategy and ClientCredentialsStrategy receive identically
structured token responses (RFC 6749 §5.1 / RFC 8693 §2.2).  Centralising
validation here ensures the two strategies never diverge on:

- JSON object type check
- access_token presence, type, and whitespace guard
- expires_in conversion, boolean rejection, large-value cap, and fallback
"""

from ._cache import DEFAULT_TOKEN_LIFETIME_SECONDS

# Hard upper bound on token lifetime returned by the IdP.
# OAuth tokens are rarely valid beyond 24 hours; accepting an arbitrarily
# large value would cause a cached token to never refresh (effectively
# permanent), masking token revocation or rotation at the IdP.  Values
# above this ceiling are treated the same as an absent or invalid
# expires_in and fall back to DEFAULT_TOKEN_LIFETIME_SECONDS.
MAX_TOKEN_LIFETIME_SECONDS = 86_400  # 24 hours


def _parse_token_response(
    payload: object,
    safe_endpoint: str,
    strategy_label: str,
) -> tuple[str, int]:
    """Validate an OAuth 2.0 token response payload and extract the token.

    Args:
        payload: The decoded JSON value from the IdP response.
        safe_endpoint: Sanitised endpoint string for use in error messages.
        strategy_label: Human-readable strategy name for error messages,
            e.g. ``"client_credentials"`` or ``"token exchange"``.

    Returns:
        ``(access_token, expires_in)`` where ``expires_in`` is a positive
        integer in seconds.  When the IdP omits ``expires_in`` or returns an
        invalid value the caller receives ``DEFAULT_TOKEN_LIFETIME_SECONDS``.

    Raises:
        RuntimeError: when the payload is not a JSON object, the
            ``access_token`` field is absent, non-string, empty, or
            whitespace-only.

    ``expires_in`` normalisation rules (applied in order):

    1. Absent (``None``): use ``DEFAULT_TOKEN_LIFETIME_SECONDS``.
    2. Boolean (``True``/``False``): treat as invalid; use default.
       ``bool`` is a subclass of ``int`` in Python, so without an explicit
       check ``True`` would silently produce a 1-second lifetime.
    3. Non-numeric type or string that cannot be parsed as an integer:
       ``TypeError`` or ``ValueError`` → use default.
    4. Non-finite float (``inf``, ``-inf``, ``nan``): ``OverflowError`` or
       ``ValueError`` from ``int()`` → use default.
    5. Zero or negative: use default.  **Intentional compatibility choice:**
       RFC 6749 §5.1 does not assign meaning to zero/negative values, so
       they are treated the same as a missing ``expires_in`` rather than
       signalling an already-expired token.  This avoids a hard failure
       against IdPs that use ``0`` as a "no expiry info" sentinel.
    6. Exceeds ``MAX_TOKEN_LIFETIME_SECONDS`` (86 400 s / 24 h): cap to
       default.  An unbounded value would cause a cached token to never
       refresh, masking IdP-side revocation or rotation.
    7. Valid positive integer ≤ 86 400: use as-is.
    """
    if not isinstance(payload, dict):
        raise RuntimeError(
            f"Backend {strategy_label} token request at {safe_endpoint} returned "
            f"a non-object JSON response (got {type(payload).__name__}). "
            f"Expected an OAuth 2.0 token response object with 'access_token'."
        )

    if (
        not isinstance(payload.get("access_token"), str)
        or not payload["access_token"].strip()
    ):
        raise RuntimeError(
            f"Backend {strategy_label} token request at {safe_endpoint} succeeded "
            f"(HTTP 200) but the response is missing a valid 'access_token' string "
            f"field. Check that the IdP is returning a valid OAuth 2.0 token response."
        )

    access_token: str = payload["access_token"]
    expires_in_raw = payload.get("expires_in")

    expires_in = _parse_expires_in(expires_in_raw)

    return access_token, expires_in


def _parse_expires_in(raw: object) -> int:
    """Convert a raw ``expires_in`` value to a usable positive integer.

    See :func:`_parse_token_response` for the full normalisation rules.
    """
    if raw is None:
        return DEFAULT_TOKEN_LIFETIME_SECONDS

    # bool is a subclass of int in Python; True → 1 s and False → 0 s are not
    # meaningful token lifetimes and are almost certainly an IdP bug or test
    # fixture artefact.  Reject explicitly before the int() cast.
    if isinstance(raw, bool):
        return DEFAULT_TOKEN_LIFETIME_SECONDS

    try:
        expires_in = int(raw)  # type: ignore[call-overload]
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_TOKEN_LIFETIME_SECONDS

    if expires_in <= 0:
        # Treat as missing rather than "already expired": RFC 6749 §5.1 assigns
        # no meaning to zero/negative values, and some IdPs use 0 as a sentinel
        # for "no expiry information".  Raising here would break those integrations.
        return DEFAULT_TOKEN_LIFETIME_SECONDS

    if expires_in > MAX_TOKEN_LIFETIME_SECONDS:
        return DEFAULT_TOKEN_LIFETIME_SECONDS

    return expires_in
