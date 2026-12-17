# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import asyncio
import email.utils
import logging
import math
import random
import time

import httpx2

logger = logging.getLogger(__name__)

RETRY_STATUS_CODES = frozenset({502, 503, 504})
RETRY_EXCEPTIONS = (httpx2.ConnectError, httpx2.RemoteProtocolError)
SAFE_METHODS = frozenset({"GET", "HEAD"})
_RETRY_AFTER_MAX_WAIT = 60.0
_BASE_DELAY = 0.5


class RetryTransport(httpx2.AsyncBaseTransport):
    """Wraps a transport with bounded exponential-backoff retries for GET/HEAD.

    Retries ConnectError, RemoteProtocolError, and HTTP 502/503/504.
    Respects Retry-After on 503. Non-safe methods (POST/PUT/PATCH/DELETE) are
    never retried.

    Budget semantics: ``budget`` is a wall-clock deadline, set once before the
    first attempt.  A retry is started only if the calculated backoff delay fits
    entirely within the remaining time (i.e. ``delay <= deadline - now``).
    In-flight requests are not cancelled when the deadline passes; only the
    *start* of a new retry is gated.  A budget of 0 prevents any retry from
    starting (the first attempt's response is always returned as-is).

    Retry-After semantics: if the server's Retry-After value exceeds
    ``_RETRY_AFTER_MAX_WAIT`` or the remaining budget the retry is skipped
    (the response is returned to the caller) rather than the delay being
    silently truncated.

    Connection pool semantics: before entering backoff sleep, the intermediate
    503/502/504 response body is fully read (``aread()``) so the underlying
    connection is returned to the pool immediately.  This prevents PoolTimeout
    when other coroutines need the same connection during backoff.  After
    ``aread()``, the response's transport stream is replaced with an in-memory
    ``ByteStream``; the response remains fully usable (status, headers, and body
    are all accessible).  If the deadline expires after the body is buffered
    (either during buffering or during sleep), the buffered intermediate response
    is returned to the caller — no additional network request is made.  The final
    response returned to the caller is never read or closed here; the caller is
    responsible for reading or closing it.

    Configuration (via build_async_client / AAS_HTTP_MAX_RETRIES env var):
        max_retries: Maximum number of retry attempts after the first failure.
                     Set to 0 to disable retries entirely. Default: 2.
        budget:      Seconds from the first attempt before no new retry may
                     start.  Default: 30.0.
    """

    def __init__(
        self,
        transport: httpx2.AsyncBaseTransport,
        max_retries: int = 2,
        budget: float = 30.0,
    ) -> None:
        if max_retries < 0:
            raise ValueError(f"max_retries must be >= 0, got {max_retries!r}")
        if not math.isfinite(budget) or budget < 0:
            raise ValueError(
                f"budget must be a finite non-negative number, got {budget!r}"
            )
        self._transport = transport
        self._max_retries = max_retries
        self._budget = budget

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if request.method.upper() not in SAFE_METHODS or self._max_retries == 0:
            return await self._transport.handle_async_request(request)

        # Monotonic deadline: accounts for both request execution time and backoff.
        deadline = time.monotonic() + self._budget
        for attempt in range(self._max_retries + 1):
            try:
                response = await self._transport.handle_async_request(request)
            except RETRY_EXCEPTIONS as exc:
                if attempt == self._max_retries:
                    raise
                delay = self._delay(attempt, deadline)
                if delay < 0:
                    raise
                logger.debug(
                    "Retrying %s after %s (attempt %d/%d)",
                    request.method,
                    type(exc).__name__,
                    attempt + 1,
                    self._max_retries,
                )
                await asyncio.sleep(delay)
                # Re-check after sleep: deadline may have expired during the wait.
                if time.monotonic() >= deadline:
                    raise
                continue

            if (
                response.status_code not in RETRY_STATUS_CODES
                or attempt == self._max_retries
            ):
                return response

            delay = self._retry_after_delay(response, attempt, deadline)
            if delay < 0:
                # Budget exhausted or Retry-After too large — return the last
                # response to the caller without closing it.
                return response
            logger.debug(
                "Retrying %s after HTTP %d (attempt %d/%d)",
                request.method,
                response.status_code,
                attempt + 1,
                self._max_retries,
            )
            # Read the response body into memory so the underlying transport
            # connection is released back to the pool BEFORE sleeping.  This
            # prevents PoolTimeout when other coroutines need the same connection
            # during the backoff window.  After aread(), response.stream is an
            # in-memory ByteStream — status, headers, and body remain accessible.
            # Buffering risk: aread() allocates memory for the error body.  For
            # 502/503/504 error responses this is bounded in practice (a few KB of
            # JSON).  If aread() is cancelled mid-stream, httpx2's aiter_raw()
            # finally-block calls aclose() on the underlying stream, releasing the
            # connection cleanly regardless of the cancellation.
            await response.aread()
            # Recheck deadline: buffering the body may itself have taken time, and
            # we must not start a new retry after the deadline.  Return the buffered
            # intermediate response — it still carries status, headers, and body.
            if time.monotonic() >= deadline:
                return response
            await asyncio.sleep(delay)
            # Re-check after sleep: deadline may have expired during the wait.
            if time.monotonic() >= deadline:
                return response
        return response  # pragma: no cover

    def _delay(self, attempt: int, deadline: float) -> float:
        """Backoff delay if the full delay fits within the remaining budget.

        Returns the calculated delay if ``delay <= deadline - now``, otherwise
        returns a negative value so the caller stops retrying.  The delay is
        never shortened to fit the budget — if it doesn't fit, the retry is
        skipped entirely.
        """
        raw = _BASE_DELAY * (2**attempt) + random.uniform(0, 0.1)
        budget_remaining = deadline - time.monotonic()
        if raw > budget_remaining:
            return -1.0
        return raw

    def _retry_after_delay(
        self, response: httpx2.Response, attempt: int, deadline: float
    ) -> float:
        """Delay from Retry-After header, or exponential backoff.

        Returns the delay to sleep, or a negative value meaning skip this retry.
        A Retry-After delay that exceeds ``_RETRY_AFTER_MAX_WAIT`` or the
        remaining budget causes the retry to be skipped (response returned to
        caller) rather than the delay being silently truncated.
        A delay of 0.0 means retry immediately (past Retry-After date).
        """
        header = response.headers.get("retry-after")
        if header:
            parsed = _parse_retry_after(header)
            if parsed is not None:
                budget_remaining = deadline - time.monotonic()
                if parsed > _RETRY_AFTER_MAX_WAIT or parsed > budget_remaining:
                    # Server asked us to wait longer than we allow — skip retry.
                    return -1.0
                return parsed
        return self._delay(attempt, deadline)

    async def aclose(self) -> None:
        await self._transport.aclose()


def _parse_retry_after(value: str) -> float | None:
    """Parse Retry-After as integer seconds or HTTP-date. Returns None on failure.

    Uses ``stripped.isascii() and stripped.isdecimal()`` rather than
    ``str.isdigit()`` or ``str.isdecimal()`` alone.  ``str.isdecimal()``
    accepts non-ASCII decimal characters such as Arabic-Indic digits
    (e.g. ``'٥'.isdecimal() is True``), which ``float()`` may convert to a
    numeric value that is not what the HTTP header author intended in the
    context of RFC 7231.  Requiring ASCII ensures only base-10 ASCII digit
    strings (U+0030–U+0039) are treated as integer seconds.

    Oversized values whose ASCII decimal representation overflows
    ``float()`` to infinity are returned as ``math.inf`` so the caller can
    apply its ``_RETRY_AFTER_MAX_WAIT`` / budget guard and *skip* the retry
    rather than falling back to exponential backoff.  Returning ``None``
    (malformed) would incorrectly use backoff instead of honouring the
    server's intent to defer the client for a very long time.
    """
    stripped = value.strip()
    if stripped.isascii() and stripped.isdecimal():
        try:
            seconds = float(stripped)
        except (ValueError, OverflowError):
            # Should not happen for ASCII decimal strings, but guard anyway.
            return None
        if math.isnan(seconds):
            return None
        # Return math.inf for overflows — caller will skip the retry via the
        # _RETRY_AFTER_MAX_WAIT / budget check, not fall back to backoff.
        return seconds
    try:
        dt = email.utils.parsedate_to_datetime(stripped)
        delay = dt.timestamp() - time.time()
        return max(0.0, delay)
    except (ValueError, OSError, OverflowError):
        return None
