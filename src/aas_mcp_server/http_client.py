# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

"""
HTTP client configuration for AAS MCP Server.

Authentication uses a custom httpx2.Auth subclass (BearerTokenAuth) that
delegates to a BackendTokenProvider to obtain the token for every outbound
request. This supports multiple strategies:

- ForwardStrategy (default): reads the validated OAuth access token from
  FastMCP's request context via get_access_token() on every outbound request.
- TokenExchangeStrategy: performs RFC 8693 token exchange to obtain a
  backend-scoped token that preserves user identity.
- NoneStrategy: adds no Authorization header (public or mTLS backends).

For stdio transport (or when OAuth is not configured), ForwardStrategy returns
None and no Authorization header is added.
"""

import ipaddress
import json
import logging
import math
import os
import re
from typing import AsyncGenerator
from urllib.parse import urlparse

import httpx2
from fastmcp.server.dependencies import get_http_headers

from .backend_auth import BackendTokenProvider, ForwardStrategy
from .constants import (
    DEFAULT_HTTP_MAX_RETRIES,
    DEFAULT_HTTP_RETRY_BUDGET_SECONDS,
    DEFAULT_HTTP_TIMEOUT,
    ENV_AAS_FORWARD_HEADERS,
    ENV_AAS_HTTP_HEADERS,
    ENV_AAS_HTTP_MAX_RETRIES,
    ENV_AAS_HTTP_RETRY_BUDGET_SECONDS,
    ENV_AAS_HTTP_TIMEOUT,
    FASTMCP_EXCLUDED_HEADERS,
    FORWARDED_HEADER_DENYLIST,
    FORWARDED_HEADER_PROXY_PREFIX,
    MAX_HTTP_MAX_RETRIES,
)
from .retry_transport import RetryTransport
from .tracing import TracedAsyncClient

logger = logging.getLogger(__name__)

# HTTP headers
HEADER_ACCEPT = "Accept"
HEADER_AUTHORIZATION = "Authorization"
CONTENT_TYPE_JSON = "application/json"

# Authorization format
AUTH_BEARER_FORMAT = "Bearer {token}"

# Allowed URL schemes for AAS backend
_ALLOWED_SCHEMES = frozenset({"http", "https"})
_RESERVED_CONFIGURED_HEADERS = frozenset(
    {HEADER_ACCEPT.lower(), HEADER_AUTHORIZATION.lower()}
)

# RFC 7230 §3.2 token and field-value syntax.
# Header *names* are tokens: visible ASCII minus delimiters.
# Header *values*: httpx2 (the HTTP client used here) encodes header values as
# ASCII, so only \x21-\x7f are usable in practice even though RFC 7230 also
# permits obs-text (\x80-\xff).  Using \s to exclude bad chars is insufficient
# because Python's \s only matches ASCII whitespace, leaving SOH (\x01), ESC
# (\x1b), and other C0 controls unchecked.  The pattern below uses an explicit
# allowlist of visible ASCII + interior SP/HTAB — matching exactly what httpx2
# will accept without raising UnicodeEncodeError.
# Derived from h11's field_name/field_value regexes — the de-facto RFC 7230
# reference in Python's HTTP stack (h11 is a transitive dep via httpcore).
_HEADER_NAME_RE = re.compile(r"[-!#$%&'*+.^_`|~0-9a-zA-Z]+")
_HEADER_VALUE_RE = re.compile(r"([\x21-\x7f]+([ \t]+[\x21-\x7f]+)*)?")

# Link-local ranges used by cloud metadata services.
# These are the only IPs that pose a genuine SSRF risk when present as a
# literal IP in AAS_BASE_URL — an operator would never intentionally target
# 169.254.169.254. All other private/RFC-1918 ranges (10/8, 172.16/12,
# 192.168/16) are legitimate Docker / on-premises backend addresses and are
# NOT blocked here. Network-level controls are the right enforcement layer
# for restricting what backends the server is allowed to reach in production.
_CLOUD_METADATA_NETWORKS = [
    ipaddress.ip_network("169.254.0.0/16"),  # AWS/GCP/Azure/DO metadata
    ipaddress.ip_network("fe80::/10"),  # IPv6 link-local
]


def _configured_headers() -> dict[str, str]:
    """Return validated static headers configured for outbound AAS requests."""
    raw_headers = os.getenv(ENV_AAS_HTTP_HEADERS, "").strip()
    if not raw_headers:
        return {}

    try:
        headers = json.loads(raw_headers)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Invalid value for {ENV_AAS_HTTP_HEADERS}: expected a JSON object of string header names and values."
        ) from exc

    if not isinstance(headers, dict):
        raise ValueError(
            f"Invalid value for {ENV_AAS_HTTP_HEADERS}: expected a JSON object of string header names and values."
        )

    for name, value in headers.items():
        if not isinstance(value, str):
            raise ValueError(
                f"Invalid value for {ENV_AAS_HTTP_HEADERS}: header values must be strings."
            )
        if not _HEADER_NAME_RE.fullmatch(name):
            raise ValueError(
                f"Invalid value for {ENV_AAS_HTTP_HEADERS}: {name!r} is not a valid HTTP header name "
                f"(RFC 7230 token characters only — no spaces, control characters, or delimiters)."
            )
        if not _HEADER_VALUE_RE.fullmatch(value):
            raise ValueError(
                f"Invalid value for {ENV_AAS_HTTP_HEADERS}: value for {name!r} contains illegal characters "
                f"(only visible ASCII, obs-text \\x80-\\xff, and interior SP/HTAB are permitted "
                f"in HTTP header values — C0 controls, DEL, CR, LF, and NUL are not)."
            )
        if name.lower() in _RESERVED_CONFIGURED_HEADERS:
            raise ValueError(
                f"Invalid value for {ENV_AAS_HTTP_HEADERS}: {name!r} is a reserved header managed by the server."
            )

    return headers


def _configured_forward_headers() -> frozenset[str]:
    """Return the validated, case-normalized inbound-header allowlist."""
    raw_headers = os.getenv(ENV_AAS_FORWARD_HEADERS, "").strip()
    if not raw_headers:
        return frozenset()

    try:
        headers = json.loads(raw_headers)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Invalid value for {ENV_AAS_FORWARD_HEADERS}: expected a JSON array of non-empty header names."
        ) from exc

    if not isinstance(headers, list):
        raise ValueError(
            f"Invalid value for {ENV_AAS_FORWARD_HEADERS}: expected a JSON array of non-empty header names."
        )

    normalized_headers: set[str] = set()
    for name in headers:
        if not isinstance(name, str) or not (normalized_name := name.strip()):
            raise ValueError(
                f"Invalid value for {ENV_AAS_FORWARD_HEADERS}: header names must be non-empty strings."
            )
        normalized_name = normalized_name.lower()
        if (
            normalized_name in FASTMCP_EXCLUDED_HEADERS
            or normalized_name in FORWARDED_HEADER_DENYLIST
            or normalized_name.startswith(FORWARDED_HEADER_PROXY_PREFIX)
        ):
            raise ValueError(
                f"Invalid value for {ENV_AAS_FORWARD_HEADERS}: {name!r} is a reserved header."
            )
        normalized_headers.add(normalized_name)

    return frozenset(normalized_headers)


def _is_cloud_metadata_ip(ip_str: str) -> bool:
    """Return True if the IP is a cloud metadata / link-local address."""
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    # Unwrap IPv4-mapped IPv6 (::ffff:169.254.169.254)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        return _is_cloud_metadata_ip(str(addr.ipv4_mapped))
    return any(addr in net for net in _CLOUD_METADATA_NETWORKS)


def validate_backend_url(url: str) -> None:
    """
    Validate that AAS_BASE_URL is a safe HTTP/HTTPS URL.

    Scope of this check
    -------------------
    AAS_BASE_URL is operator-controlled configuration, not user input.
    The SSRF risk profile is therefore narrow:

    - Wrong scheme (file://, ftp://, ldap://) — operator error or env-var
      injection. Blocked: only http:// and https:// are permitted.
    - Cloud metadata literal IPs (169.254.0.0/16, fe80::/10) — an operator
      would never intentionally point AAS_BASE_URL at a metadata endpoint;
      its presence strongly indicates misconfiguration or injection. Blocked.

    What is NOT blocked
    -------------------
    - RFC 1918 private addresses (10/8, 172.16/12, 192.168/16): these are
      the standard Docker network ranges and are the most common backend
      addresses in containerised deployments. Blocking them would make the
      server unusable in any Docker/Compose/Kubernetes environment.
    - Hostnames that resolve to private IPs (e.g. Docker service names like
      'aas-env-rbac'): same reason. Docker service discovery relies on
      internal DNS that resolves to RFC 1918 addresses by design.

    Network-level egress controls (firewalls, Kubernetes NetworkPolicy,
    egress proxies) are the appropriate enforcement layer for restricting
    which backends the server is permitted to reach in production.

    Raises ValueError with an actionable message on any violation.
    """
    try:
        parsed = urlparse(url)
    except Exception as exc:
        raise ValueError(f"AAS_BASE_URL is not a valid URL: {url!r}") from exc

    if parsed.scheme not in _ALLOWED_SCHEMES:
        raise ValueError(
            f"AAS_BASE_URL uses scheme {parsed.scheme!r}, which is not allowed. "
            f"Only 'http' and 'https' are permitted. "
            f"If you intended to point at your AAS backend, check the URL — "
            f"it should start with 'http://' or 'https://'."
        )

    hostname = parsed.hostname
    if not hostname:
        raise ValueError(
            f"AAS_BASE_URL has no hostname: {url!r}. "
            f"Provide a full URL such as 'http://aas-backend:8081'."
        )

    # Only block literal cloud metadata IPs — not general private ranges.
    # Docker service hostnames and RFC 1918 IPs are legitimate backend targets.
    try:
        ip = ipaddress.ip_address(hostname)
        if _is_cloud_metadata_ip(str(ip)):
            raise ValueError(
                f"AAS_BASE_URL points to a cloud metadata IP address ({hostname}). "
                f"This address is reserved for cloud instance metadata services "
                f"(AWS/GCP/Azure/DigitalOcean) and cannot be an AAS backend. "
                f"If this was unintentional, check the AAS_BASE_URL value. "
                f"Expected format: 'http://your-aas-backend:8081'."
            )
    except ValueError as exc:
        if "AAS_BASE_URL" in str(exc):
            raise  # re-raise our own errors, not ipaddress parse errors


class BearerTokenAuth(httpx2.Auth):
    """
    httpx2.Auth implementation that obtains a bearer token via a
    BackendTokenProvider and injects it into every outbound AAS backend call.

    The provider is called at request time so each tool invocation uses the
    token appropriate for that specific MCP session / strategy.

    Overrides async_auth_flow (used by httpx2.AsyncClient) to avoid bridging
    async/sync contexts — the server runs inside an asyncio event loop and
    calling run_until_complete() from within a running loop raises RuntimeError.

    Args:
        provider: Backend token provider. Defaults to ForwardStrategy (current
                  behaviour: forward upstream token from FastMCP context).
    """

    def __init__(
        self,
        provider: BackendTokenProvider | None = None,
        forward_headers: frozenset[str] = frozenset(),
    ) -> None:
        self._provider: BackendTokenProvider = (
            provider if provider is not None else ForwardStrategy()
        )
        self._forward_headers = forward_headers

    async def async_auth_flow(
        self, request: httpx2.Request
    ) -> AsyncGenerator[httpx2.Request, httpx2.Response]:
        if self._forward_headers:
            for name, value in get_http_headers().items():
                if name.lower() in self._forward_headers:
                    request.headers[name] = value

        token_str = await self._provider.get_token()
        if token_str is not None:
            logger.debug(
                "Backend token obtained via %s: length=%d",
                type(self._provider).__name__,
                len(token_str),
            )
            request.headers[HEADER_AUTHORIZATION] = AUTH_BEARER_FORMAT.format(
                token=token_str
            )
        else:
            logger.debug(
                "No backend token from %s — no Authorization header added",
                type(self._provider).__name__,
            )
        yield request


def build_async_client(
    base_url: str,
    backend_token_provider: BackendTokenProvider | None = None,
    traced: bool = False,
) -> httpx2.AsyncClient:
    """
    Build an async HTTP client configured with the given backend token strategy.

    Validates base_url to prevent SSRF attacks before creating the client.

    Args:
        base_url: Base URL for the AAS backend.
        backend_token_provider: Token provider for backend auth. Defaults to
                                 ForwardStrategy (forward upstream token as-is).
        traced: Instrument each backend request: an OpenTelemetry CLIENT span
                with W3C trace context propagation, and the
                http.client.request.duration metric (only when tracing or
                metrics are enabled).

    Returns:
        Configured httpx2.AsyncClient instance

    Raises:
        ValueError: If base_url, AAS_HTTP_TIMEOUT, AAS_HTTP_HEADERS,
            AAS_FORWARD_HEADERS, AAS_HTTP_MAX_RETRIES, or
            AAS_HTTP_RETRY_BUDGET_SECONDS is invalid.

    Configuration:
        AAS_HTTP_RETRY_BUDGET_SECONDS: Maximum wall-clock seconds from the first
            attempt before no new retry may start.  Defaults to
            DEFAULT_HTTP_RETRY_BUDGET_SECONDS (30 s).  Set to 0 to prevent any
            retry from starting (the first attempt's response is always returned).
    """
    validate_backend_url(base_url)

    _raw_timeout = os.getenv(ENV_AAS_HTTP_TIMEOUT, str(DEFAULT_HTTP_TIMEOUT))
    try:
        timeout = float(_raw_timeout)
    except ValueError:
        raise ValueError(
            f"Invalid value for AAS_HTTP_TIMEOUT: {_raw_timeout!r} is not a number. "
            f"Provide a positive finite number in seconds (default: {DEFAULT_HTTP_TIMEOUT})."
        )
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError(
            f"Invalid value for AAS_HTTP_TIMEOUT: {timeout!r} is not allowed. "
            f"Value must be a positive finite number in seconds (default: {DEFAULT_HTTP_TIMEOUT})."
        )

    headers = {**_configured_headers(), HEADER_ACCEPT: CONTENT_TYPE_JSON}
    forward_headers = _configured_forward_headers()

    _raw_retries = os.getenv(ENV_AAS_HTTP_MAX_RETRIES, str(DEFAULT_HTTP_MAX_RETRIES))
    try:
        max_retries = int(_raw_retries)
    except ValueError:
        raise ValueError(
            f"Invalid value for AAS_HTTP_MAX_RETRIES: {_raw_retries!r} is not an integer. "
            f"Use 0 to disable retries (default: {DEFAULT_HTTP_MAX_RETRIES})."
        )
    if max_retries < 0:
        raise ValueError(
            f"Invalid value for AAS_HTTP_MAX_RETRIES: {max_retries!r} must be >= 0."
        )
    if max_retries > MAX_HTTP_MAX_RETRIES:
        raise ValueError(
            f"Invalid value for AAS_HTTP_MAX_RETRIES: {max_retries!r} exceeds the maximum of {MAX_HTTP_MAX_RETRIES}."
        )

    _raw_budget = os.getenv(
        ENV_AAS_HTTP_RETRY_BUDGET_SECONDS, str(DEFAULT_HTTP_RETRY_BUDGET_SECONDS)
    )
    try:
        retry_budget = float(_raw_budget)
    except ValueError:
        raise ValueError(
            f"Invalid value for AAS_HTTP_RETRY_BUDGET_SECONDS: {_raw_budget!r} is not a number. "
            f"Provide a finite non-negative number in seconds "
            f"(default: {DEFAULT_HTTP_RETRY_BUDGET_SECONDS})."
        )
    if not math.isfinite(retry_budget) or retry_budget < 0:
        raise ValueError(
            f"Invalid value for AAS_HTTP_RETRY_BUDGET_SECONDS: {retry_budget!r} is not allowed. "
            f"Value must be a finite non-negative number in seconds "
            f"(default: {DEFAULT_HTTP_RETRY_BUDGET_SECONDS})."
        )

    client_class = TracedAsyncClient if traced else httpx2.AsyncClient
    # Build the client with trust_env=True (default) so httpx2 resolves
    # HTTP_PROXY / HTTPS_PROXY / ALL_PROXY / NO_PROXY from the environment.
    # After construction, every transport in _transport and _mounts is wrapped in
    # RetryTransport so retry behavior applies consistently to direct requests,
    # proxied requests, and NO_PROXY requests alike.
    # - Direct requests: use _transport (wrapped).
    # - Proxied requests (HTTP_PROXY / HTTPS_PROXY): use the matching proxy mount (wrapped).
    # - NO_PROXY requests: httpx2 stores a None entry in _mounts; _transport_for_url
    #   returns _transport for those — which is already wrapped.
    # Using transport= instead of this post-wrap approach would set
    # allow_env_proxies=False and silently ignore proxy env vars.
    client = client_class(
        base_url=base_url,
        headers=headers,
        auth=BearerTokenAuth(
            provider=backend_token_provider, forward_headers=forward_headers
        ),
        timeout=timeout,
        follow_redirects=False,  # Never follow redirects to prevent open-redirect SSRF
    )
    # Wrap every underlying transport in RetryTransport.
    client._transport = RetryTransport(
        client._transport,
        max_retries=max_retries,
        budget=retry_budget,
    )
    client._mounts = {
        pattern: RetryTransport(transport, max_retries=max_retries, budget=retry_budget)
        if transport is not None
        else None
        for pattern, transport in client._mounts.items()
    }
    return client


def build_probe_client(
    base_url: str,
    timeout: float,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> httpx2.AsyncClient:
    """
    Build the client the readiness check uses to reach the AAS backend.

    Unlike :func:`build_async_client` it sends no Authorization header (a
    probe has no user token to forward or exchange, and must not fetch one
    from the IdP every few seconds) and is never instrumented, so probes
    create no spans and no HTTP client metrics. The static AAS_HTTP_HEADERS
    are kept, since a gateway in front of the backend may need them.

    Args:
        base_url: Base URL for the AAS backend (validated like the main client).
        timeout: Request timeout in seconds.
        transport: Optional transport, for tests.
    """
    validate_backend_url(base_url)
    return httpx2.AsyncClient(
        base_url=base_url,
        headers={**_configured_headers(), HEADER_ACCEPT: CONTENT_TYPE_JSON},
        timeout=timeout,
        follow_redirects=False,
        transport=transport,
    )
