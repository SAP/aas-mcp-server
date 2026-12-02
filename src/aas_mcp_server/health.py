# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

"""
Health endpoints for the HTTP transports (issue #150).

``GET /health`` (liveness) answers 200 whenever the server is up. The port
only opens after the spec is loaded and the tools are registered, so a 200
also means the server is ready to serve MCP requests.

``GET /ready`` (readiness) additionally checks that the AAS backend answers
as an AAS service and answers 503 if it doesn't. It stays separate from liveness so a
backend outage takes the server out of rotation without getting it restarted.

Both are plain HTTP routes, outside the MCP layer: no MCP session, and the
audit, metrics and rate-limiting middleware never see them. FastMCP only puts
its auth guard on the MCP endpoint, so they need no token when OAuth is on.
They answer with a status only, nothing about the configuration or the backend.
"""

import asyncio
import logging
import time
from typing import Callable

import httpx2
from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from .constants import (
    DEFAULT_READY_CHECK_TIMEOUT,
    HEALTH_PATH,
    READY_CHECK_CACHE_SECONDS,
    READY_PATH,
)
from .logging import readiness_probe_context

logger = logging.getLogger(__name__)

STATUS_OK = "ok"
STATUS_UNAVAILABLE = "unavailable"
_NO_STORE = {"Cache-Control": "no-store"}
# Every AAS API service defines a 200 answer for GET /description (Part 2);
# 401 and 403 come from a backend that wants a token, since the probe sends
# none. Anything else is not ready: a 404 (wrong AAS_BASE_URL, or a backend
# without the check path), a redirect, another 4xx or a 5xx.
_READY_STATUSES = frozenset({200, 401, 403})


def validate_ready_check_path(path: str) -> str:
    """Return the backend path for the readiness check, or raise ValueError.

    It must be a path relative to AAS_BASE_URL, so the probe can never be
    pointed at another host.
    """
    path = path.strip()
    if not path.startswith("/") or path.startswith("//") or "://" in path:
        raise ValueError(
            f"Invalid value for AAS_READY_CHECK_PATH: {path!r}. "
            "Use a path on the AAS backend that starts with '/', "
            "e.g. '/description' (the default)."
        )
    return path


class BackendReadinessCheck:
    """Tells whether the AAS backend is ready, caching the answer.

    One request at most per ``cache_seconds``; probes that arrive while a
    request is running wait for its result. A request takes at most
    ``timeout`` seconds in all, so they never wait longer than that. Only a
    change between ready and not ready is logged above DEBUG, so a long
    outage logs one warning.
    """

    def __init__(
        self,
        client: httpx2.AsyncClient,
        path: str,
        timeout: float = DEFAULT_READY_CHECK_TIMEOUT,
        cache_seconds: float = READY_CHECK_CACHE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._path = path
        self._timeout = timeout
        self._cache_seconds = cache_seconds
        self._clock = clock
        self._lock = asyncio.Lock()
        self._ready: bool | None = None  # None: not checked yet
        self._checked_at = 0.0

    async def is_ready(self) -> bool:
        async with self._lock:
            if (
                self._ready is not None
                and self._clock() - self._checked_at < self._cache_seconds
            ):
                return self._ready
            ready, reason = await self._probe()
            self._log_result(ready, reason)
            self._ready = ready
            self._checked_at = self._clock()
            return ready

    async def _probe(self) -> tuple[bool, str]:
        # Only the status counts: stream() returns once the headers are in
        # and never reads the body. The client's timeout applies to each
        # network operation, so a backend trickling bytes would never hit it;
        # asyncio.timeout() bounds the whole request, and with it how long
        # is_ready() holds the lock.
        try:
            with readiness_probe_context():
                async with asyncio.timeout(self._timeout):
                    async with self._client.stream("GET", self._path) as response:
                        status = response.status_code
        except TimeoutError:
            return False, "TimeoutError"
        except httpx2.HTTPError as exc:
            return False, type(exc).__name__
        return status in _READY_STATUSES, f"HTTP {status}"

    def _log_result(self, ready: bool, reason: str) -> None:
        if ready and self._ready is False:
            logger.info("AAS backend is ready again (%s %s)", self._path, reason)
        elif not ready and self._ready is not False:
            logger.warning(
                "AAS backend is not ready, /ready answers 503 (%s: %s)",
                self._path,
                reason,
            )
        else:
            logger.debug("Readiness check %s: %s", self._path, reason)

    async def aclose(self) -> None:
        await self._client.aclose()


def _status_response(ok: bool) -> Response:
    return JSONResponse(
        {"status": STATUS_OK if ok else STATUS_UNAVAILABLE},
        status_code=200 if ok else 503,
        headers=_NO_STORE,
    )


def register_health_routes(mcp: FastMCP, readiness: BackendReadinessCheck) -> None:
    """Add ``/health`` and ``/ready`` to the server's HTTP app.

    Starlette answers HEAD on GET routes as well.
    """

    @mcp.custom_route(HEALTH_PATH, methods=["GET"], include_in_schema=False)
    async def health(_: Request) -> Response:
        return _status_response(True)

    @mcp.custom_route(READY_PATH, methods=["GET"], include_in_schema=False)
    async def ready(_: Request) -> Response:
        return _status_response(await readiness.is_ready())
