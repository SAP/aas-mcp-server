# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

from urllib.parse import urlparse, urlunparse


def _sanitize_endpoint_for_logging(url: str) -> str:
    """Return the form of a token endpoint URL that may appear in logs and errors.

    Keeps scheme, host, port and path. Drops userinfo, query and fragment: the
    endpoint comes from operator-set configuration and may carry a credential or
    a session parameter in those parts, and a log line lives much longer than
    the request that produced it.

    IPv6 hosts are re-wrapped in brackets. ``urlparse().hostname`` strips them,
    so reassembling the URL from ``hostname`` alone yields ``https://::1:8080/``.

    Raises ValueError when the URL has no scheme or host, or a port that is not
    an integer — the same conditions build_backend_token_provider() rejects.
    Error messages never include the raw URL to avoid exposing embedded credentials.
    """
    try:
        parsed = urlparse(url)
        host = parsed.hostname
        port = parsed.port  # raises ValueError when the port is not an integer
    except ValueError:
        raise ValueError(
            "Token endpoint URL has an invalid port. "
            "Expected a full URL with scheme and host, "
            "e.g. https://idp.example.com/oauth2/token."
        ) from None
    if not parsed.scheme or not host:
        raise ValueError(
            "Token endpoint URL is missing scheme or host. "
            "Expected a full URL, e.g. https://idp.example.com/oauth2/token."
        ) from None
    if parsed.scheme not in ("http", "https"):
        raise ValueError(
            f"Token endpoint URL uses unsupported scheme {parsed.scheme!r}. "
            "Only 'https' (and 'http' for local development) are supported."
        ) from None
    if ":" in host:
        host = f"[{host}]"
    netloc = f"{host}:{port}" if port else host
    return urlunparse(parsed._replace(netloc=netloc, query="", fragment=""))
